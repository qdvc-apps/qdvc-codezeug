"""A document: one file (or an untitled buffer) open in a workspace, shown
by one or more editor views (a split shows the same buffer twice).

Loading and saving go through GtkSourceView's FileLoader and FileSaver, so
the encoding, line endings and a trailing newline are detected and kept as
they were. A file monitor notices changes made outside the app: an
unmodified buffer is reloaded quietly (as VS Code does); a modified one
offers to reload or keep the edits.

Two GtkSourceView defaults are changed on purpose:

* ``implicit-trailing-newline`` is off. With it on (the default) the loader
  hides the file's final newline and the saver always writes one, so text
  typed at the very end joins the last line and files without a final
  newline silently gain one. Here the buffer holds the file as it is;
  Preferences › Editor › Insert Final Newline adds one on save if wanted.
* Changes on disk are detected by comparing the file's modification time
  with the one this document recorded at its last load or save, not with
  GtkSource.File.is_externally_modified(): gtk_source_file_set_location()
  forgets the recorded time, so after a rename that check never fires.
"""

from __future__ import annotations

import os

from gi.repository import Gio, GLib, GObject, GtkSource

from .. import textutil
from ..fsutil import is_probably_binary
from .gtk4_util import Debouncer

MAX_OPEN_BYTES = 64 * 1024 * 1024

NEWLINE_NAMES = {"lf": "LF", "crlf": "CRLF", "cr": "CR"}


def newline_key(nl) -> str:
    if nl == GtkSource.NewlineType.CR_LF:
        return "crlf"
    if nl == GtkSource.NewlineType.CR:
        return "cr"
    return "lf"


def newline_type(key: str):
    return {"crlf": GtkSource.NewlineType.CR_LF, "cr": GtkSource.NewlineType.CR}.get(key, GtkSource.NewlineType.LF)


class Document(GObject.Object):
    __gsignals__ = {
        # title, modified flag, path, language, indentation or disk state changed
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # loading finished (True if the text is in the buffer)
        "loaded": (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
    }

    _untitled = 0

    def __init__(self, workspace, path: str | None = None):
        super().__init__()
        self.ws = workspace
        self.path = os.path.abspath(path) if path else None
        self.buffer = GtkSource.Buffer()
        self.buffer.set_highlight_matching_brackets(True)
        self.buffer.set_implicit_trailing_newline(False)
        self.file = GtkSource.File()
        if self.path:
            self.file.set_location(Gio.File.new_for_path(self.path))
            self.untitled_n = 0
        else:
            Document._untitled += 1
            self.untitled_n = Document._untitled
        self.loading = False
        self.saving = False
        self._disk_mtime: int | None = None
        self.loaded_ok = self.path is None
        self.load_error: str | None = None
        self.binary = False
        self.invalid_chars = False
        self.externally_changed = False
        self.deleted = False
        self.newline = "lf"
        self.use_spaces = True
        self.indent_width = 4
        self.indent_overridden = False
        self.language_overridden = False
        self._monitor = None
        self._monitor_handler = 0
        self._check = Debouncer(250, self._check_disk)
        self._cancel = None
        self.closed = False
        self._force_next_save = False
        self.buffer.connect("modified-changed", lambda *_a: self.emit("state-changed"))
        self.apply_indent_defaults()

    # ------------------------------------------------------------------ properties

    @property
    def title(self) -> str:
        return os.path.basename(self.path) if self.path else f"Untitled-{self.untitled_n}"

    @property
    def modified(self) -> bool:
        return self.buffer.get_modified()

    @property
    def config(self):
        return self.ws.window.config

    def encoding_name(self) -> str:
        enc = self.file.get_encoding()
        return enc.get_charset() if enc is not None else "UTF-8"

    def language_name(self) -> str:
        lang = self.buffer.get_language()
        return lang.get_name() if lang is not None else "Plain Text"

    def text(self) -> str:
        b = self.buffer
        return b.get_text(b.get_start_iter(), b.get_end_iter(), True)

    # ------------------------------------------------------------------ indentation

    def apply_indent_defaults(self) -> None:
        if self.indent_overridden:
            return
        self.use_spaces = bool(self.config.get("insert_spaces"))
        self.indent_width = self.config.int_in("tab_width", 1, 16)

    def detect_indent(self) -> None:
        self.apply_indent_defaults()
        if self.indent_overridden or not self.config.get("detect_indentation"):
            return
        spaces, width = textutil.detect_indentation(self.text())
        if spaces is not None:
            self.use_spaces = spaces
        if width:
            self.indent_width = width

    def set_indent(self, use_spaces: bool | None = None, width: int | None = None) -> None:
        if use_spaces is not None:
            self.use_spaces = use_spaces
        if width is not None:
            self.indent_width = max(1, min(16, width))
        self.indent_overridden = True
        self.emit("state-changed")

    # ------------------------------------------------------------------ language

    def guess_language(self) -> None:
        if self.language_overridden:
            return
        lm = GtkSource.LanguageManager.get_default()
        if self.path:
            head = b""
            try:
                with open(self.path, "rb") as f:
                    head = f.read(4096)
            except OSError:
                pass
            ctype, _u = Gio.content_type_guess(self.path, head)
            lang = lm.guess_language(os.path.basename(self.path), ctype)
        else:
            lang = None
        self.buffer.set_language(lang)
        self.buffer.set_highlight_syntax(True)

    def set_language(self, lang) -> None:
        self.language_overridden = True
        self.buffer.set_language(lang)
        self.emit("state-changed")

    # ------------------------------------------------------------------ loading

    def load(self, force: bool = False) -> None:
        """Start loading the file into the buffer (asynchronous)."""
        if not self.path:
            return
        self.binary = False
        self.load_error = None
        try:
            size = os.path.getsize(self.path)
        except OSError as e:
            self._finish_load(False, e.strerror or str(e))
            return
        if not force:
            if size > MAX_OPEN_BYTES:
                self._finish_load(False, f"The file is too large to open ({size // (1024 * 1024)} MB).")
                return
            if is_probably_binary(self.path):
                self.binary = True
                self._finish_load(False, None)
                return
        self.loading = True
        self._cancel = Gio.Cancellable()
        loader = GtkSource.FileLoader.new(self.buffer, self.file)
        loader.load_async(GLib.PRIORITY_DEFAULT, self._cancel, None, None, self._on_loaded, None)

    def _on_loaded(self, loader, result, _data=None):
        if self.closed:
            self.loading = False
            return
        err = None
        self.invalid_chars = False
        try:
            loader.load_finish(result)
        except GLib.Error as e:
            if e.matches(GtkSource.file_loader_error_quark(), GtkSource.FileLoaderError.CONVERSION_FALLBACK):
                self.invalid_chars = True       # loaded, with invalid bytes shown escaped
            else:
                err = e.message
        if err is None:
            self._disk_mtime = self._stat_mtime()
            self.newline = newline_key(self.file.get_newline_type())
            self.buffer.set_modified(False)
            self.buffer.place_cursor(self.buffer.get_start_iter())
            self.guess_language()
            self.detect_indent()
        self.loading = False          # only now: the buffer's changes so far were the loader's
        self._finish_load(err is None, err)

    def _finish_load(self, ok: bool, error: str | None) -> None:
        self.loaded_ok = ok
        self.load_error = error
        self.externally_changed = False
        self.deleted = False
        if ok:
            self.start_monitor()
        self.emit("loaded", ok)
        self.emit("state-changed")

    def reload(self) -> None:
        """Reload from disk, keeping the cursor's line and column."""
        ins = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        line, col = ins.get_line(), ins.get_line_offset()

        def restore(_doc, ok):
            self.disconnect(hid)
            if ok:
                self.place_cursor(line, col)
        hid = self.connect("loaded", restore)
        self.load(force=True)

    def place_cursor(self, line: int, col: int = 0) -> None:
        b = self.buffer
        line = max(0, min(line, b.get_line_count() - 1))
        ok, it = b.get_iter_at_line(line)
        if not ok:
            it = b.get_end_iter()
        end_of_line = it.copy()
        if not end_of_line.ends_line():
            end_of_line.forward_to_line_end()
        it.set_line_offset(min(col, end_of_line.get_line_offset()))
        b.place_cursor(it)

    # ------------------------------------------------------------------ saving

    def save(self, on_done=None, target_path: str | None = None, force: bool = False) -> None:
        """Save (asynchronously). ``on_done(ok)`` is called afterwards.
        A file changed on disk since it was loaded asks before overwriting."""
        target = target_path or self.path
        if not target:
            if on_done:
                on_done(False)
            return
        if self.config.get("trim_trailing_whitespace"):
            self.trim_trailing_whitespace()
        if self.config.get("insert_final_newline"):
            end = self.buffer.get_end_iter()
            if end.get_offset() > 0 and not end.starts_line():
                self.buffer.begin_user_action()
                self.buffer.insert(end, "\n")
                self.buffer.end_user_action()
        gtarget = Gio.File.new_for_path(target)
        if target_path and target_path != self.path:
            saver = GtkSource.FileSaver.new_with_target(self.buffer, self.file, gtarget)
        else:
            saver = GtkSource.FileSaver.new(self.buffer, self.file)
        flags = GtkSource.FileSaverFlags.NONE
        if force or self._force_next_save:
            flags |= GtkSource.FileSaverFlags.IGNORE_MODIFICATION_TIME
        saver.set_flags(flags)
        saver.set_newline_type(newline_type(self.newline))
        self.saving = True
        saver.save_async(GLib.PRIORITY_DEFAULT, None, None, None, self._on_saved, (on_done, target))

    def _on_saved(self, saver, result, data):
        on_done, target = data
        self.saving = False
        try:
            saver.save_finish(result)
        except GLib.Error as e:
            if e.matches(GtkSource.file_saver_error_quark(), GtkSource.FileSaverError.EXTERNALLY_MODIFIED):
                def answer(overwrite):
                    if overwrite:
                        self.save(on_done, target, force=True)
                    elif on_done:
                        on_done(False)
                self.ws.window.ask_overwrite(self, answer)
                return
            self.ws.window.toast(f"Couldn't save {os.path.basename(target)}: {e.message}")
            if on_done:
                on_done(False)
            return
        renamed = target != self.path
        self._force_next_save = False
        self.path = os.path.abspath(target)
        self._disk_mtime = self._stat_mtime()
        self.buffer.set_modified(False)
        self.externally_changed = False
        self.deleted = False
        self.loaded_ok = True
        self.ws.document_saved(self)
        if renamed:
            self.language_overridden = False
            self.guess_language()
            self.start_monitor()
            self.ws.document_renamed(self)
        self.emit("state-changed")
        if on_done:
            on_done(True)

    def trim_trailing_whitespace(self) -> None:
        b = self.buffer
        spans = textutil.trailing_whitespace_spans(self.text())
        if not spans:
            return
        # Keep whitespace the cursor is in the middle of typing.
        cur = b.get_iter_at_mark(b.get_insert()).get_offset()
        b.begin_user_action()
        for start, end in reversed(spans):
            if start < cur <= end:
                continue
            b.delete(b.get_iter_at_offset(start), b.get_iter_at_offset(end))
        b.end_user_action()

    def set_newline(self, key: str) -> None:
        if key != self.newline:
            self.newline = key
            self.buffer.set_modified(True)
            self.emit("state-changed")

    # ------------------------------------------------------------------ disk changes

    def start_monitor(self) -> None:
        self.stop_monitor()
        if not self.path:
            return
        try:
            self._monitor = Gio.File.new_for_path(self.path).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        except GLib.Error:
            self._monitor = None
            return
        self._monitor_handler = self._monitor.connect("changed", lambda *_a: self._check())

    def stop_monitor(self) -> None:
        if self._monitor is not None:
            if self._monitor_handler:
                self._monitor.disconnect(self._monitor_handler)
            self._monitor.cancel()
        self._monitor = None
        self._monitor_handler = 0
        self._check.cancel()

    def _stat_mtime(self) -> int | None:
        try:
            return os.stat(self.path).st_mtime_ns if self.path else None
        except OSError:
            return None

    def _check_disk(self) -> None:
        if self.closed or self.loading or self.saving or not self.path:
            return
        mtime = self._stat_mtime()
        if mtime is None:
            if not self.deleted:
                self.deleted = True
                self.emit("state-changed")
            return
        if self.deleted:
            self.deleted = False
            self.emit("state-changed")
        if self._disk_mtime is not None and mtime != self._disk_mtime:
            if not self.buffer.get_modified():
                self.reload()
            elif not self.externally_changed:
                self.externally_changed = True
                self.emit("state-changed")

    def keep_mine(self) -> None:
        """Dismiss the "changed on disk" notice; the next save overwrites."""
        self.externally_changed = False
        self._force_next_save = True
        self._disk_mtime = self._stat_mtime()      # notice later changes again
        self.emit("state-changed")

    def close(self) -> None:
        self.closed = True
        self.stop_monitor()
        if self._cancel is not None:
            self._cancel.cancel()
