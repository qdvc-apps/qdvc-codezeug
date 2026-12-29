"""Find in Files: the Search view in the side bar.

The search runs on a worker thread (pure Python, qdvc.search) and hands
each file's results to the main loop through a queue that a short timer
drains, so the window stays responsive on large folders. Results are a
tree (files, then matching lines); activating a line opens the file at the
match. Replace All changes open documents in their buffers (undoable, left
unsaved) and other files on disk.
"""

from __future__ import annotations

import os
import queue
import re
import threading

from gi.repository import Gdk, Gio, GLib, GObject, Gtk

from .. import search as S
from ..ignore import IgnoreRules
from .gtk4_util import Debouncer, esc, file_icon_name, hbox, icon_button, label, vbox

_HL = 'background="#e5a50a" bgalpha="38%"'
_DEL = 'background="#e01b24" bgalpha="28%"'
_INS = 'background="#2ec27e" bgalpha="32%"'


class ResultFile(GObject.Object):
    def __init__(self, fr: S.FileResult):
        super().__init__()
        self.fr = fr
        self.children = Gio.ListStore(item_type=ResultMatch)
        self.children.splice(0, 0, [ResultMatch(self, m) for m in fr.matches])

    @property
    def count(self) -> int:
        return sum(len(m.spans) for m in self.fr.matches)


class ResultMatch(GObject.Object):
    def __init__(self, parent: ResultFile, m: S.LineMatch):
        super().__init__()
        self.parent = parent
        self.m = m


def _toggle(text: str, tooltip: str) -> Gtk.ToggleButton:
    b = Gtk.ToggleButton()
    lab = Gtk.Label(label=text)
    lab.add_css_class("cz-toggle-label")
    b.set_child(lab)
    b.add_css_class("flat")
    b.set_tooltip_text(tooltip)
    b.set_focus_on_click(False)
    return b


class SearchPanel(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ws = ws
        self.window = ws.window
        self._cancel: threading.Event | None = None
        self._queue: queue.Queue = queue.Queue()
        self._timer = 0
        self._running = False
        self._limited = False
        self._generation = 0

        header = hbox(0, "cz-section-header")
        header.append(label("SEARCH", hexpand=True))
        header.append(icon_button("view-refresh-symbolic", "Refresh", on_click=self.run))
        header.append(icon_button("edit-clear-all-symbolic", "Clear Results", on_click=self.clear))
        header.append(icon_button("cz-collapse-all-symbolic", "Collapse All", on_click=self.collapse_all))
        self.append(header)

        form = vbox(3, "cz-search-form")
        top = hbox(2)
        self.replace_toggle = icon_button("pan-end-symbolic", "Toggle Replace", on_click=self.toggle_replace)
        self.replace_toggle.set_valign(Gtk.Align.START)
        top.append(self.replace_toggle)
        fields = vbox(3, hexpand=True)
        row = hbox(2)
        self.entry = Gtk.Entry(placeholder_text="Search", hexpand=True)
        row.append(self.entry)
        self.case = _toggle("Aa", "Match Case")
        self.word = _toggle("ab", "Match Whole Word")
        self.regex = _toggle(".*", "Use Regular Expression")
        for t in (self.case, self.word, self.regex):
            row.append(t)
            t.connect("toggled", lambda *_a: self.run_soon())
        fields.append(row)
        self.replace_row = hbox(2)
        self.replace_entry = Gtk.Entry(placeholder_text="Replace", hexpand=True)
        self.replace_entry.connect("changed", lambda *_a: self._redraw_rows())
        self.replace_row.append(self.replace_entry)
        rall = icon_button("edit-find-replace-symbolic", "Replace All (Ctrl+Alt+Enter)", on_click=self.replace_all)
        self.replace_row.append(rall)
        self.replace_row.set_visible(False)
        fields.append(self.replace_row)
        top.append(fields)
        form.append(top)

        more = hbox(2)
        self.details_toggle = Gtk.ToggleButton(label="…")
        self.details_toggle.add_css_class("flat")
        self.details_toggle.set_tooltip_text("Toggle Search Details")
        self.details_toggle.set_halign(Gtk.Align.END)
        more.append(Gtk.Box(hexpand=True))
        more.append(self.details_toggle)
        form.append(more)
        self.details = vbox(3)
        self.details.append(label("files to include", "dim-label"))
        self.include = Gtk.Entry(placeholder_text="e.g. *.py, src/**/include")
        self.details.append(self.include)
        self.details.append(label("files to exclude", "dim-label"))
        self.exclude = Gtk.Entry(placeholder_text="e.g. *.min.js, tests")
        self.details.append(self.exclude)
        self.details.set_visible(False)
        self.details_toggle.connect("toggled", lambda b: self.details.set_visible(b.get_active()))
        form.append(self.details)
        self.status = label("", "cz-search-status", wrap=True)
        self.status.set_margin_top(2)
        form.append(self.status)
        self.append(form)

        self.root_store = Gio.ListStore(item_type=ResultFile)
        self.tree = Gtk.TreeListModel.new(self.root_store, False, True,
                                          lambda it: it.children if isinstance(it, ResultFile) else None)
        self.selection = Gtk.SingleSelection(model=self.tree, autoselect=False, can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        factory.connect("unbind", lambda _f, item: item.get_child().set_list_row(None))
        self.list = Gtk.ListView(model=self.selection, factory=factory)
        self.list.add_css_class("cz-results")
        self.list.connect("activate", lambda _l, pos: self._activate(pos))
        self.append(Gtk.ScrolledWindow(child=self.list, vexpand=True))

        self._live = Debouncer(350, self.run)
        for e in (self.entry, self.include, self.exclude):
            e.connect("changed", lambda *_a: self.run_soon())
            e.connect("activate", lambda *_a: self.run())
        for e in (self.entry, self.replace_entry, self.include, self.exclude):
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self._on_key)
            e.add_controller(keys)

    # ------------------------------------------------------------------ form

    def focus(self, replace: bool = False, include: str | None = None) -> None:
        if include is not None:
            self.include.set_text(include)
            self.details_toggle.set_active(bool(include))
        if replace:
            self.set_replace(True)
        view = self.window.active_view()
        if view is not None and view.group.area.ws is self.ws:
            b = view.doc.buffer
            sel = b.get_selection_bounds()
            if sel:
                text = b.get_text(sel[0], sel[1], False)
                if text and "\n" not in text:
                    self.entry.set_text(text)
        target = self.replace_entry if replace and self.entry.get_text() else self.entry
        target.grab_focus()
        target.select_region(0, -1)

    def toggle_replace(self) -> None:
        self.set_replace(not self.replace_row.get_visible())

    def set_replace(self, on: bool) -> None:
        self.replace_row.set_visible(on)
        self.replace_toggle.set_icon_name("pan-down-symbolic" if on else "pan-end-symbolic")
        self._redraw_rows()

    def _on_key(self, _ctl, keyval, _code, state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK \
                and state & Gdk.ModifierType.ALT_MASK:
            self.replace_all()
            return True
        if keyval == Gdk.KEY_Escape:
            v = self.window.active_view()
            if v is not None:
                v.focus()
            return True
        return False

    def query(self) -> S.SearchQuery:
        return S.SearchQuery(self.entry.get_text(), self.regex.get_active(), self.case.get_active(),
                             self.word.get_active(), self.include.get_text(), self.exclude.get_text())

    # ------------------------------------------------------------------ running

    def run_soon(self) -> None:
        self._live()

    def run(self) -> None:
        self._live.cancel()
        self.stop()
        self.root_store.remove_all()
        q = self.query()
        if not q.text or self.ws.root is None:
            self.status.set_text("" if self.ws.root else "Open a folder to search in it.")
            return
        try:
            S.compile_query(q)
        except re.error as e:
            self.status.set_text(f"Invalid regular expression: {e}")
            return
        cfg = self.window.config
        excludes = IgnoreRules(cfg.patterns("explorer_exclude") + cfg.patterns("search_exclude"))
        use_gi = bool(cfg.get("use_gitignore"))
        self._generation += 1
        gen = self._generation
        self._cancel = cancel = threading.Event()
        self._queue = q_out = queue.Queue()
        self._running = True
        self._limited = False
        self.status.set_text("Searching…")
        root = self.ws.root

        def work():
            try:
                n, total, limited = S.search_workspace(root, q, excludes, use_gi, cancel, q_out.put)
                q_out.put(("done", n, total, limited))
            except Exception as e:  # report, never kill the thread silently
                q_out.put(("error", str(e)))

        threading.Thread(target=work, name="cz-search", daemon=True).start()
        self._timer = GLib.timeout_add(60, self._drain, gen)

    def _drain(self, gen: int) -> bool:
        """Move queued results into the tree. Returns True only while the
        search is still running (this timer is meant to repeat until then)."""
        if gen != self._generation:
            return False
        batch = []
        finished = None
        try:
            while True:
                item = self._queue.get_nowait()
                if isinstance(item, tuple):
                    finished = item
                    break
                batch.append(ResultFile(item))
        except queue.Empty:
            pass
        if batch:
            self.root_store.splice(self.root_store.get_n_items(), 0, batch)
            self._update_status(running=finished is None)
        if finished is not None:
            self._running = False
            self._timer = 0
            if finished[0] == "error":
                self.status.set_text(f"Search failed: {finished[1]}")
            else:
                self._limited = finished[3]
                self._update_status(running=False)
            return False
        return True

    def stop(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self._cancel = None
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        self._running = False

    def clear(self) -> None:
        self.stop()
        self.entry.set_text("")
        self.root_store.remove_all()
        self.status.set_text("")

    def _update_status(self, running: bool) -> None:
        files = self.root_store.get_n_items()
        total = sum(self.root_store.get_item(i).count for i in range(files))
        if files == 0:
            self.status.set_text("Searching…" if running else "No results found.")
            return
        r = "result" if total == 1 else "results"
        f = "file" if files == 1 else "files"
        text = f"{total} {r} in {files} {f}"
        if running:
            text += "…"
        elif self._limited:
            text += f" (stopped at {S.MAX_MATCHES})"
        self.status.set_text(text)

    def collapse_all(self) -> None:
        for i in reversed(range(self.tree.get_n_items())):
            row = self.tree.get_row(i)
            if row is not None and row.get_expanded():
                row.set_expanded(False)

    # ------------------------------------------------------------------ rows

    def _setup(self, _f, item: Gtk.ListItem) -> None:
        exp = Gtk.TreeExpander()
        box = hbox(5)
        icon = Gtk.Image(pixel_size=14)
        text = label("", ellipsize=True)
        text.set_hexpand(False)
        detail = label("", "cz-file-dir", ellipsize=True, hexpand=True)
        badge = label("", "cz-count-badge", xalign=0.5)
        for w in (icon, text, detail, badge):
            box.append(w)
        exp.set_child(box)
        exp._parts = (icon, text, detail, badge)
        item.set_child(exp)

    def _bind(self, _f, item: Gtk.ListItem) -> None:
        exp = item.get_child()
        row = item.get_item()
        exp.set_list_row(row)
        icon, text, detail, badge = exp._parts
        obj = row.get_item()
        if isinstance(obj, ResultFile):
            rel = obj.fr.rel
            icon.set_visible(True)
            icon.set_from_icon_name(file_icon_name(rel))
            text.remove_css_class("cz-match")
            text.set_text(os.path.basename(rel))
            d = os.path.dirname(rel)
            detail.set_text(d)
            detail.set_visible(bool(d))
            badge.set_text(str(obj.count))
            badge.set_visible(True)
            exp.set_tooltip_text(rel)
        else:
            icon.set_visible(False)
            detail.set_visible(False)
            badge.set_visible(False)
            text.add_css_class("cz-match")
            text.set_markup(self._match_markup(obj.m))
            exp.set_tooltip_text(f"Line {obj.m.line_no}")

    def _match_markup(self, m: S.LineMatch) -> str:
        line = m.text
        strip = len(line) - len(line.lstrip())
        repl = self.replace_entry.get_text() if self.replace_row.get_visible() else None
        out = []
        pos = strip
        for a, b in m.spans:
            if b <= pos:
                continue
            a = max(a, pos)
            out.append(esc(line[pos:a]))
            if repl is not None:
                out.append(f"<span {_DEL}><s>{esc(line[a:b])}</s></span>")
                if repl:
                    out.append(f"<span {_INS}>{esc(repl)}</span>")
            else:
                out.append(f"<span {_HL}>{esc(line[a:b])}</span>")
            pos = b
        out.append(esc(line[pos:]))
        return "".join(out)

    def _redraw_rows(self) -> None:
        # Rebinding every visible row is the simplest way to redraw them.
        n = self.root_store.get_n_items()
        if n:
            self.root_store.items_changed(0, n, n)

    def _activate(self, pos: int) -> None:
        row = self.tree.get_row(pos)
        if row is None:
            return
        obj = row.get_item()
        if isinstance(obj, ResultFile):
            row.set_expanded(not row.get_expanded())
            return
        m = obj.m
        a, b = m.spans[0]
        self.ws.open_file(obj.parent.fr.path, line=m.line_no - 1, col=m.col, select_len=b - a, preview=True)

    # ------------------------------------------------------------------ replace

    def replace_all(self) -> None:
        q = self.query()
        n_files = self.root_store.get_n_items()
        if not q.text or n_files == 0:
            return
        repl = self.replace_entry.get_text()
        total = sum(self.root_store.get_item(i).count for i in range(n_files))
        try:
            pattern = S.compile_query(q)
        except re.error:
            return
        files = [self.root_store.get_item(i).fr.path for i in range(n_files)]

        def do(ok: bool):
            if not ok:
                return
            changed = 0
            count = 0
            for path in files:
                doc = self.ws.docs.get(path)
                if doc is not None and doc.loaded_ok:
                    n = self._replace_in_buffer(doc, pattern, repl, q.regex)
                else:
                    n = S.replace_in_file(path, pattern, repl, q.regex)
                if n:
                    changed += 1
                    count += n
            self.window.toast(f"Replaced {count} occurrence{'s' if count != 1 else ''} in {changed} "
                              f"file{'s' if changed != 1 else ''}")
            self.run()

        shown = repl if len(repl) <= 40 else repl[:40] + "…"
        self.window.confirm(f"Replace {total} occurrence{'s' if total != 1 else ''} across {n_files} "
                            f"file{'s' if n_files != 1 else ''}?",
                            f"With “{shown}”. Files open in the editor are changed there and left unsaved; "
                            "the others are changed on disk.", "Replace All", do, destructive=True)

    def _replace_in_buffer(self, doc, pattern, repl: str, regex: bool) -> int:
        text = doc.text()
        new, n = S.replace_lines(text, pattern, repl, regex)
        if not n:
            return 0
        b = doc.buffer
        ins = b.get_iter_at_mark(b.get_insert())
        line, col = ins.get_line(), ins.get_line_offset()
        b.begin_user_action()
        b.delete(b.get_start_iter(), b.get_end_iter())
        b.insert(b.get_start_iter(), new)
        b.end_user_action()
        doc.place_cursor(line, col)
        return n
