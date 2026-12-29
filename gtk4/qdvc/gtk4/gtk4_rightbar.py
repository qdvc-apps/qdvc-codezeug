"""The secondary side bar on the right of a workspace: the Outline of the
active editor above, Git history below (of the active file, or of the whole
repository), in a Gtk.Paned. Toggled with Ctrl+Alt+B or the title-bar
button."""

from __future__ import annotations

import datetime
import os

from gi.repository import Gio, GObject, Gtk

from .. import outline as O
from ..gitcore import relative_time, short_time
from .gtk4_diffview import open_commit
from .gtk4_util import Debouncer, action_group, hbox, icon_button, label, menu, popup_menu, vbox


class SymbolItem(GObject.Object):
    def __init__(self, sym: O.Symbol):
        super().__init__()
        self.sym = sym
        self.children = Gio.ListStore(item_type=SymbolItem)
        if sym.children:
            self.children.splice(0, 0, [SymbolItem(c) for c in sym.children])


class CommitItem(GObject.Object):
    def __init__(self, commit):
        super().__init__()
        self.commit = commit


def _signature(syms) -> tuple:
    return tuple((s.name, s.kind, s.line, s.end, _signature(s.children)) for s in syms)


class OutlinePanel(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ws = ws
        self.view = None
        self._handlers = []
        self._sig = None
        self._symbols: list[O.Symbol] = []
        self._following = True

        header = hbox(0, "cz-section-header")
        header.append(label("OUTLINE", hexpand=True))
        self.follow = icon_button("find-location-symbolic", "Follow Cursor", toggle=True,
                                  on_click=self._toggle_follow)
        self.follow.set_active(True)
        header.append(self.follow)
        header.append(icon_button("cz-collapse-all-symbolic", "Collapse All", on_click=self.collapse_all))
        self.append(header)

        self.store = Gio.ListStore(item_type=SymbolItem)
        self.tree = Gtk.TreeListModel.new(self.store, False, True, lambda it: it.children
                                          if it.children.get_n_items() else None)
        self.selection = Gtk.SingleSelection(model=self.tree, autoselect=False, can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        factory.connect("unbind", lambda _f, item: item.get_child().set_list_row(None))
        self.list = Gtk.ListView(model=self.selection, factory=factory, single_click_activate=True)
        self.list.add_css_class("cz-tree")
        self.list.connect("activate", self._on_activate)
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(Gtk.ScrolledWindow(child=self.list, vexpand=True), "list")
        self.empty = label("", "dim-label", xalign=0.5, wrap=True)
        self.empty.set_margin_top(10)
        self.empty.set_margin_start(10)
        self.empty.set_margin_end(10)
        self.empty.set_valign(Gtk.Align.START)
        self.stack.add_named(self.empty, "empty")
        self.append(self.stack)
        self._rebuild = Debouncer(400, self.rebuild)
        self._follow = Debouncer(120, self.follow_cursor)
        self.set_view(None)

    def _toggle_follow(self) -> None:
        self._following = self.follow.get_active()
        if self._following:
            self.follow_cursor()

    # ------------------------------------------------------------------ source

    def set_view(self, view) -> None:
        """Follow ``view`` (an editor, a Markdown preview or anything else)."""
        doc = view.doc if view is not None and view.doc is not None else None
        if self.view is not None and doc is getattr(self.view, "doc", None) and view is self.view:
            return
        for obj, hid in self._handlers:
            try:
                obj.disconnect(hid)
            except TypeError:
                pass
        self._handlers = []
        self.view = view
        self._sig = None
        if doc is None:
            self._show_empty("The active editor has no outline." if view is not None else "No editor is open.")
            return
        self._handlers.append((doc.buffer, doc.buffer.connect("changed", lambda *_a: self._rebuild())))
        self._handlers.append((doc.buffer, doc.buffer.connect("notify::cursor-position",
                                                               lambda *_a: self._follow())))
        self._handlers.append((doc, doc.connect("loaded", lambda *_a: self.rebuild())))
        self.rebuild()

    def _show_empty(self, text: str) -> None:
        self.store.remove_all()
        self.empty.set_text(text)
        self.stack.set_visible_child_name("empty")

    def rebuild(self) -> None:
        v = self.view
        if v is None or v.doc is None:
            return
        doc = v.doc
        lang = doc.buffer.get_language()
        syms = O.outline(doc.text(), lang.get_id() if lang else None, os.path.basename(doc.path or ""))
        sig = _signature(syms)
        if sig == self._sig:
            return
        self._sig = sig
        self._symbols = syms
        if not syms:
            self._show_empty(f"No symbols found in “{doc.title}”.")
            return
        self.stack.set_visible_child_name("list")
        self.store.splice(0, self.store.get_n_items(), [SymbolItem(s) for s in syms])
        self.follow_cursor()

    def follow_cursor(self) -> None:
        v = self.view
        if not self._following or v is None or not v.is_editor or not self._symbols:
            return
        line, _col = v.cursor()
        chain = O.symbol_at(self._symbols, line)
        if not chain:
            self.selection.set_selected(Gtk.INVALID_LIST_POSITION)
            return
        target = chain[-1]
        for i in range(self.tree.get_n_items()):
            row = self.tree.get_row(i)
            if row is not None and row.get_item().sym is target:
                self.selection.set_selected(i)
                if hasattr(self.list, "scroll_to"):
                    self.list.scroll_to(i, Gtk.ListScrollFlags.NONE, None)
                return

    def collapse_all(self) -> None:
        for i in reversed(range(self.tree.get_n_items())):
            row = self.tree.get_row(i)
            if row is not None and row.get_expanded():
                row.set_expanded(False)

    # ------------------------------------------------------------------ rows

    def _setup(self, _f, item) -> None:
        exp = Gtk.TreeExpander()
        box = hbox(5)
        badge = label("", "cz-symbol", xalign=0.5)
        badge.set_width_chars(2)
        name = label("", ellipsize=True)
        detail = label("", "cz-file-dir", ellipsize=True, hexpand=True)
        for w in (badge, name, detail):
            box.append(w)
        exp.set_child(box)
        exp._parts = (badge, name, detail)
        item.set_child(exp)

    def _bind(self, _f, item) -> None:
        exp = item.get_child()
        row = item.get_item()
        exp.set_list_row(row)
        s = row.get_item().sym
        badge, name, detail = exp._parts
        badge.set_text(O.KIND_LETTERS.get(s.kind, "•"))
        for c in list(badge.get_css_classes()):
            if c.startswith("cz-symbol-"):
                badge.remove_css_class(c)
        badge.add_css_class("cz-symbol-" + s.kind)
        name.set_text(s.name)
        detail.set_text(s.detail if s.kind in ("function", "method") else "")
        exp.set_tooltip_text(f"{s.kind} {s.name}, line {s.line + 1}")

    def _on_activate(self, _list, pos) -> None:
        row = self.tree.get_row(pos)
        v = self.view
        if row is None or v is None:
            return
        s = row.get_item().sym
        if v.is_editor:
            v.go_to(s.line, 0)
            v.focus()
        elif hasattr(v, "reveal_heading_line"):
            v.reveal_heading_line(s.line)


class HistoryPanel(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ws = ws
        self.window = ws.window
        self.repo = ws.git
        self.path: str | None = None
        self.mode = "file"
        self._gen = 0

        header = hbox(0, "cz-section-header")
        header.append(label("GIT HISTORY", hexpand=True))
        switch = hbox(0, "linked")
        self.file_btn = Gtk.ToggleButton(label="File", active=True)
        self.all_btn = Gtk.ToggleButton(label="All", group=self.file_btn)
        for b, m in ((self.file_btn, "file"), (self.all_btn, "all")):
            b.add_css_class("flat")
            b.add_css_class("cz-mini")
            b.set_focus_on_click(False)
            b.connect("toggled", lambda btn, m=m: btn.get_active() and self.set_mode(m))
            switch.append(b)
        self.file_btn.set_tooltip_text("History of the active file")
        self.all_btn.set_tooltip_text("History of the repository")
        header.append(switch)
        header.append(icon_button("view-refresh-symbolic", "Refresh", on_click=self.reload))
        self.append(header)

        self.store = Gio.ListStore(item_type=CommitItem)
        selection = Gtk.SingleSelection(model=self.store, autoselect=False, can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        self.list = Gtk.ListView(model=selection, factory=factory, single_click_activate=True)
        self.list.add_css_class("cz-tree")
        self.list.add_css_class("cz-history")
        self.list.connect("activate", self._on_activate)
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(Gtk.ScrolledWindow(child=self.list, vexpand=True), "list")
        self.empty = label("", "dim-label", xalign=0.5, wrap=True)
        self.empty.set_margin_top(10)
        self.empty.set_margin_start(10)
        self.empty.set_margin_end(10)
        self.empty.set_valign(Gtk.Align.START)
        self.stack.add_named(self.empty, "empty")
        self.append(self.stack)
        self.repo.connect("head-changed", lambda *_a: self.reload())
        self.repo.connect("changed", lambda *_a: self._maybe_first_load())
        self._loaded_once = False

    def _maybe_first_load(self) -> None:
        if not self._loaded_once and self.repo.is_repo:
            self.reload()

    def set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self.reload()

    def set_path(self, path: str | None) -> None:
        if path != self.path:
            self.path = path
            if self.mode == "file":
                self.reload()

    def _show_empty(self, text: str) -> None:
        self.store.remove_all()
        self.empty.set_text(text)
        self.stack.set_visible_child_name("empty")

    def reload(self) -> None:
        repo = self.repo
        if not repo.is_repo:
            self._show_empty("Not a Git repository." if repo.detected else "")
            return
        self._loaded_once = True
        path = self.path if self.mode == "file" else None
        if self.mode == "file":
            if not path:
                self._show_empty("Open a file to see its history.")
                return
            if not path.startswith(repo.top + os.sep):
                self._show_empty("This file is outside the repository.")
                return
        self._gen += 1
        gen = self._gen

        def got(commits, error):
            if gen != self._gen:
                return
            if error:
                self._show_empty("No commits yet." if "does not have any commits" in error or
                                 "bad default revision" in error else error)
                return
            if not commits:
                self._show_empty("No commits touch this file yet." if path else "No commits yet.")
                return
            self.stack.set_visible_child_name("list")
            self.store.splice(0, self.store.get_n_items(), [CommitItem(c) for c in commits])
        repo.log(got, path=path, n=300)

    def _setup(self, _f, item) -> None:
        box = vbox(0, "cz-commit-row")
        top = hbox(6)
        subject = label("", ellipsize=True, hexpand=True)
        when = label("", "cz-file-dir")
        top.append(subject)
        top.append(when)
        meta = label("", "cz-file-dir", ellipsize=True)
        box.append(top)
        box.append(meta)
        box._parts = (subject, when, meta)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self._on_menu, item)
        box.add_controller(click)
        item.set_child(box)

    def _bind(self, _f, item) -> None:
        box = item.get_child()
        c = item.get_item().commit
        subject, when, meta = box._parts
        subject.set_text(c.subject)
        when.set_text(short_time(c.time))
        meta.set_text(f"{c.short} · {c.author}")
        date = datetime.datetime.fromtimestamp(c.time).strftime("%Y-%m-%d %H:%M")
        box.set_tooltip_text(f"{c.subject}\n{c.author} <{c.email}>\n{date} ({relative_time(c.time)})\n{c.hash}")

    def _on_activate(self, _list, pos) -> None:
        item = self.store.get_item(pos)
        if item is not None:
            open_commit(self.ws, item.commit, self.path if self.mode == "file" else None)

    def _on_menu(self, gesture, _n, x, y, list_item) -> None:
        item = list_item.get_item()
        if item is None:
            return
        c = item.commit
        widget = gesture.get_widget()
        view = self.window.active_view()
        log_bar = getattr(view, "logbar", None) if view is not None else None
        action_group(widget, "commit", {
            "open": lambda: open_commit(self.ws, c, self.path if self.mode == "file" else None, preview=False),
            "open-all": lambda: open_commit(self.ws, c, None, preview=False),
            "copy-hash": lambda: (widget.get_clipboard().set(c.hash), self.window.toast(f"Copied {c.hash}")),
            "copy-subject": lambda: widget.get_clipboard().set(c.subject),
            "insert": lambda: log_bar.insert_commit(c.hash) if log_bar is not None else None,
        })
        sections = [[("Open Changes", "commit.open"), ("Open Whole Commit", "commit.open-all")],
                    [("Copy Hash", "commit.copy-hash"), ("Copy Subject", "commit.copy-subject")]]
        if log_bar is not None:
            sections.append([("Insert “Committed as” Line in the Log", "commit.insert")])
        popup_menu(widget, menu(*sections), x, y)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)


class RightBar(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ws = ws
        self.add_css_class("cz-sidebar")
        self.add_css_class("cz-rightbar")
        self.outline = OutlinePanel(ws)
        self.history = HistoryPanel(ws)
        self.paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, start_child=self.outline,
                               end_child=self.history, vexpand=True)
        self.paned.set_resize_start_child(True)
        self.paned.set_resize_end_child(True)
        self.paned.set_shrink_start_child(False)
        self.paned.set_shrink_end_child(False)
        self.append(self.paned)
        self.set_size_request(160, -1)

    def set_view(self, view) -> None:
        self.outline.set_view(view)
        self.history.set_path(view.path if view is not None else None)

    def place_divider(self, fraction: float = 0.55) -> None:
        h = self.paned.get_height()
        if h > 0:
            self.paned.set_position(int(h * fraction))

