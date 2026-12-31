"""One open folder (a workspace): its side bar (Explorer, Search), editor
groups and terminal panel, and the documents open in it. The window keeps
one WorkspaceView per open folder and shows one at a time, switched with
the workspace tabs in the header bar."""

from __future__ import annotations

import os
import threading

from gi.repository import Gio, GLib, Gtk

from ..fileindex import walk_files
from ..ignore import IgnoreRules
from ..naming import tab_labels
from ..session import FileState, GroupState, WorkspaceState
from .gtk4_document import Document
from .gtk4_editor import EditorArea, EditorGroup, EditorView
from .gtk4_explorer import Explorer
from .gtk4_git import GitRepo
from .gtk4_rightbar import RightBar
from .gtk4_scm import ScmPanel
from .gtk4_search import SearchPanel
from .gtk4_terminal import TerminalPanel
from .gtk4_util import idle_once


class WorkspaceView(Gtk.Box):
    def __init__(self, window, root: str | None):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self.window = window
        self.root = os.path.abspath(root) if root else None
        self.name = os.path.basename(self.root.rstrip(os.sep)) or self.root if self.root else "No Folder"
        self.docs: dict[str, Document] = {}
        self.untitled: list[Document] = []
        self.closed_files: list[tuple[str, int, int]] = []
        self._recent: list[str] = []
        self._labels: dict[str, str] = {}
        self._revealed: str | None = None     # the file the explorer last selected for the active tab

        # Quick Open's file list, built on a worker thread when first needed
        # and rebuilt after the explorer sees changes.
        self.file_index: list[str] | None = None
        self.index_truncated = False
        self.indexing = False
        self._index_stale = True
        self._index_waiters: list = []

        cfg = window.config
        self.git = GitRepo(self)
        self.explorer = Explorer(self)
        self.search = SearchPanel(self)
        self.scm = ScmPanel(self)
        self.sidebar = Gtk.Stack(transition_type=Gtk.StackTransitionType.NONE)
        self.sidebar.add_css_class("cz-sidebar")
        self.sidebar.add_named(self.explorer, "explorer")
        self.sidebar.add_named(self.search, "search")
        self.sidebar.add_named(self.scm, "scm")
        self.sidebar.set_size_request(170, -1)

        self.area = EditorArea(self)
        self.panel = TerminalPanel(self)
        self.panel.set_visible(False)
        self.vpaned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, start_child=self.area, end_child=self.panel)
        self.vpaned.set_resize_start_child(True)
        self.vpaned.set_resize_end_child(False)
        self.vpaned.set_shrink_end_child(False)
        self.vpaned.set_shrink_start_child(False)
        self.rightbar = RightBar(self)
        self.rpaned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, start_child=self.vpaned,
                                end_child=self.rightbar)
        self.rpaned.set_resize_start_child(True)
        self.rpaned.set_resize_end_child(False)
        self.rpaned.set_shrink_start_child(False)
        self.rpaned.set_shrink_end_child(False)
        self.rightbar.set_visible(bool(cfg.get("rightbar_shown")))
        self.rpaned.connect("notify::position", lambda p, _s: self._remember_rightbar_width(p))
        self.connect("map", lambda *_a: idle_once(self._place_rightbar))
        self.hpaned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, start_child=self.sidebar,
                                end_child=self.rpaned)
        self.hpaned.set_resize_start_child(False)
        self.hpaned.set_shrink_start_child(False)
        self.hpaned.set_shrink_end_child(False)
        self.hpaned.set_position(cfg.int_in("sidebar_width", 150, 900))
        self.hpaned.set_hexpand(True)
        self.hpaned.connect("notify::position", lambda p, _s: self._remember_sidebar_width(p))
        self.vpaned.connect("notify::position", lambda p, _s: self._remember_panel_height(p))
        self.append(self.hpaned)
        self.sidebar.set_visible(bool(cfg.get("sidebar_shown")))

    # ------------------------------------------------------------------ layout

    def _remember_sidebar_width(self, p) -> None:
        if self.sidebar.get_visible() and self.get_mapped():
            self.window.config_later("sidebar_width", p.get_position())

    def _remember_panel_height(self, p) -> None:
        h = p.get_height()
        if self.panel.get_visible() and self.get_mapped() and h > 0:
            self.window.config_later("panel_height", max(80, h - p.get_position()))

    def _remember_rightbar_width(self, p) -> None:
        w = p.get_width()
        if self.rightbar.get_visible() and self.get_mapped() and w > 0 and getattr(self, "_rightbar_placed", False):
            self.window.config_later("rightbar_width", max(140, w - p.get_position()))

    def _place_rightbar(self) -> None:
        w = self.rpaned.get_width()
        if w <= 0:
            return
        want = self.window.config.int_in("rightbar_width", 140, 900)
        self.rpaned.set_position(max(200, w - want))
        self._rightbar_placed = True
        idle_once(self.rightbar.place_divider)

    def set_rightbar_visible(self, on: bool) -> None:
        was = self.rightbar.get_visible()
        self.rightbar.set_visible(on)
        if on and not was:
            idle_once(self._place_rightbar)

    def show_rightbar(self, history: bool = False) -> None:
        self.set_rightbar_visible(True)
        self.window.config.set("rightbar_shown", True)

    def active_changed(self) -> None:
        """The active tab changed: the right side bar, the explorer's
        selection and any preview to the side follow it."""
        view = self.area.active_view()
        self.rightbar.set_view(view)
        if view is not None and view.is_editor:
            self._follow_markdown(view)
        path = view.path if view is not None else None
        if path != self._revealed:
            self._revealed = path
            if path and self.root and path.startswith(self.root + os.sep):
                # Without switching the side bar or taking the focus: just the
                # selection, as VS Code's explorer.autoReveal does.
                idle_once(self.explorer.reveal, path)

    def _follow_markdown(self, view) -> None:
        """A preview that is the visible tab of another group shows the
        Markdown file whose editor just became active."""
        from ..markdown import is_markdown_path
        from .gtk4_mdpreview import MarkdownPreview
        lang = view.doc.buffer.get_language()
        if not (is_markdown_path(view.doc.path) or (lang is not None and lang.get_id() == "markdown")):
            return
        for g in self.area.groups:
            p = g.active
            if g is not view.group and isinstance(p, MarkdownPreview) and p.follows and p.doc is not view.doc:
                p.show_doc(view.doc)

    def show_scm(self) -> None:
        self.set_sidebar("scm")
        idle_once(self.scm.focus)

    def set_sidebar(self, name: str | None) -> None:
        """Show the named side bar view, or hide the side bar (None)."""
        if name is None:
            self.sidebar.set_visible(False)
        else:
            self.sidebar.set_visible(True)
            self.sidebar.set_visible_child_name(name)
        self.window.sync_activity_bar()

    def sidebar_view(self) -> str | None:
        return self.sidebar.get_visible_child_name() if self.sidebar.get_visible() else None

    def set_panel_visible(self, on: bool, focus: bool = True) -> None:
        was = self.panel.get_visible()
        self.panel.set_visible(on)
        if on and not was:
            def place():
                h = self.vpaned.get_height()
                if h > 0:
                    want = self.window.config.int_in("panel_height", 80, 2000)
                    self.vpaned.set_position(max(120, h - want))
            idle_once(place)
        if on:
            self.panel.ensure_terminal()
            if focus:
                idle_once(self.panel.focus)
        else:
            v = self.area.active_view()
            if v is not None and focus:
                idle_once(v.focus)
        self.window.sync_activity_bar()

    def show_search(self, replace: bool = False, include: str | None = None) -> None:
        self.set_sidebar("search")
        idle_once(self.search.focus, replace, include)

    def reveal_in_explorer(self, path: str | None) -> None:
        if not path:
            return
        self.set_sidebar("explorer")
        idle_once(self.explorer.reveal, path)

    # ------------------------------------------------------------------ documents

    def get_doc(self, path: str) -> Document:
        path = os.path.abspath(path)
        doc = self.docs.get(path)
        if doc is None:
            doc = Document(self, path)
            self.window.style_buffer(doc.buffer)
            self.docs[path] = doc
            doc.load()
        return doc

    def view_count(self, doc: Document) -> int:
        """Tabs showing ``doc`` in any way (editors and previews)."""
        return sum(1 for v in self.area.all_views() if v.doc is doc)

    def editor_count(self, doc: Document) -> int:
        """Text editors on ``doc``."""
        return sum(1 for v in self.area.all_views() if v.is_editor and v.doc is doc)

    def release_doc(self, doc: Document) -> None:
        if self.view_count(doc) > 0:
            return
        doc.close()
        if doc.path and self.docs.get(doc.path) is doc:
            del self.docs[doc.path]
        if doc in self.untitled:
            self.untitled.remove(doc)

    def open_file(self, path: str, line: int | None = None, col: int = 0, select_len: int = 0,
                  preview: bool = False, focus: bool = True, side: bool = False,
                  group: EditorGroup | None = None) -> EditorView | None:
        if os.path.isdir(path):
            self.window.open_folder(path)
            return None
        path = os.path.abspath(path)
        doc = self.get_doc(path)
        if side:
            g = self.area.active_group
            idx = self.area.groups.index(g) + 1 if g in self.area.groups else len(self.area.groups)
            group = self.area.groups[idx] if idx < len(self.area.groups) else self.area.add_group(idx)
        view = self.area.open_doc(doc, group, preview=preview, focus=focus)
        if path in self._recent:
            self._recent.remove(path)
        self._recent.insert(0, path)
        del self._recent[50:]
        if line is not None:
            view.go_to(line, col, select_len)
        return view

    def new_untitled(self, group: EditorGroup | None = None) -> EditorView:
        doc = Document(self, None)
        self.window.style_buffer(doc.buffer)
        self.untitled.append(doc)
        return self.area.open_doc(doc, group)

    def save_doc(self, doc: Document, on_done=None) -> None:
        if doc.path is None:
            self.window.save_as_dialog(doc, on_done)
        else:
            doc.save(on_done)

    def all_docs(self) -> list[Document]:
        return list(self.docs.values()) + list(self.untitled)

    def unsaved_docs(self) -> list[Document]:
        return [d for d in self.all_docs() if d.modified]

    def document_renamed(self, doc: Document) -> None:
        """A document got a new path (Save As)."""
        for k, d in list(self.docs.items()):
            if d is doc:
                del self.docs[k]
        if doc in self.untitled:
            self.untitled.remove(doc)
        self.docs[doc.path] = doc
        self.refresh_tab_labels()

    def path_renamed(self, old: str, new: str) -> None:
        """A file or folder was renamed in the explorer: follow open docs."""
        for path, doc in list(self.docs.items()):
            if path == old or path.startswith(old + os.sep):
                newpath = new + path[len(old):]
                del self.docs[path]
                doc.path = newpath
                doc.file.set_location(Gio.File.new_for_path(newpath))
                doc.deleted = False
                doc.start_monitor()
                self.docs[newpath] = doc
                doc.emit("state-changed")
        self.refresh_tab_labels()

    def path_deleted(self, path: str) -> None:
        for p, doc in list(self.docs.items()):
            if p == path or p.startswith(path + os.sep):
                doc.deleted = True
                doc.emit("state-changed")

    def remember_closed(self, path: str, line: int, col: int) -> None:
        self.closed_files.append((path, line, col))
        del self.closed_files[:-30]

    def reopen_closed(self) -> None:
        while self.closed_files:
            path, line, col = self.closed_files.pop()
            if os.path.isfile(path):
                self.open_file(path, line=line, col=col)
                return

    def recent_files(self) -> list[str]:
        return [p for p in self._recent if os.path.isfile(p)]

    def tab_description(self, doc: Document) -> str:
        return self._labels.get(doc.path, "") if doc.path else ""

    def refresh_tab_labels(self) -> None:
        paths = [v.doc.path for v in self.area.all_views() if v.is_editor and v.doc.path]
        self._labels = tab_labels(paths)
        self.area.refresh_tabs()

    # ------------------------------------------------------------------ file index

    def files_changed(self) -> None:
        self._index_stale = True
        self.git.refresh_soon()

    def document_saved(self, doc: Document) -> None:
        self.git.refresh_soon()

    def ensure_file_index(self, on_ready=None) -> None:
        if self.root is None:
            return
        if on_ready is not None:
            self._index_waiters.append(on_ready)
        if self.indexing:
            return
        if not self._index_stale and self.file_index is not None:
            self._call_waiters()
            return
        self.indexing = True
        self._index_stale = False
        cfg = self.window.config
        excludes = IgnoreRules(cfg.patterns("explorer_exclude") + cfg.patterns("search_exclude"))
        use_gi = bool(cfg.get("use_gitignore"))
        root = self.root

        def work():
            files, truncated = walk_files(root, excludes, use_gi, None)
            files.sort(key=str.lower)
            GLib.idle_add(done, files, truncated)

        def done(files, truncated):
            self.file_index = files
            self.index_truncated = truncated
            self.indexing = False
            self._call_waiters()
            return False

        threading.Thread(target=work, name="cz-index", daemon=True).start()

    def _call_waiters(self) -> None:
        waiters, self._index_waiters = self._index_waiters, []
        for fn in waiters:
            fn()

    # ------------------------------------------------------------------ prefs

    def apply_prefs(self) -> None:
        loc = self.window.config.get("git_location")
        if loc != getattr(self, "_git_location", loc):
            self.git.detect()                 # bundled ↔ host git
        self._git_location = loc
        for v in self.area.all_views():
            v.apply_prefs()
        for d in self.all_docs():
            if not d.indent_overridden:
                d.detect_indent() if d.loaded_ok and d.path else d.apply_indent_defaults()
            d.emit("state-changed")
        self.explorer.apply_prefs()
        self.panel.apply_prefs()
        self._index_stale = True

    # ------------------------------------------------------------------ session

    def state(self) -> WorkspaceState:
        groups = []
        active_group = 0
        for gi, g in enumerate(self.area.groups):
            files = []
            active = 0
            for v in g.views:
                if not v.is_editor or not v.doc.path:
                    continue
                if v is g.active:
                    active = len(files)
                line, col = v.cursor()
                files.append(FileState(v.doc.path, line, col))
            groups.append(GroupState(files, active))
            if g is self.area.active_group:
                active_group = gi
        return WorkspaceState(self.root, groups, active_group, self.sidebar.get_visible_child_name() or "explorer",
                              self.explorer.expanded_paths())

    def restore(self, st: WorkspaceState) -> None:
        self.explorer.restore_expanded(st.expanded)
        if st.sidebar in ("explorer", "search", "scm"):
            self.sidebar.set_visible_child_name(st.sidebar)
        groups = [g for g in st.groups if any(os.path.isfile(f.path) for f in g.files)]
        for gi, gs in enumerate(groups):
            group = self.area.groups[0] if gi == 0 else self.area.add_group()
            files = [f for f in gs.files if os.path.isfile(f.path)]
            for f in files:
                view = self.area.open_doc(self.get_doc(f.path), group, preview=False, focus=False)
                view.go_to(f.line, f.col)
                if f.path not in self._recent:
                    self._recent.append(f.path)
            if files:
                group.activate(group.views[min(gs.active, len(group.views) - 1)], focus=False)
        if groups:
            g = self.area.groups[min(st.active_group, len(self.area.groups) - 1)]
            self.area.set_active(g, g.active)

    def close(self) -> None:
        self.git.close()
        self.search.stop()
        self.explorer.close()
        self.panel.close()
        for d in self.all_docs():
            d.close()
        self.area.clear()
