"""The explorer: a workspace folder as a lazily loaded tree.

A Gtk.ListView over a Gtk.TreeListModel whose child models are
Gio.ListStores, one per folder, filled when the folder is first asked for
and kept up to date by a Gio.FileMonitor on it. Updates are applied as
minimal splices that keep the existing items, because replacing a folder's
items collapses everything beneath them (Cursed Knowledge, "Rebuilding a
Gtk.TreeListModel's root store collapses everything").
"""

from __future__ import annotations

import difflib
import os

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from ..fileindex import scan_dir
from ..ignore import IgnoreRules
from ..naming import unique_child_name, valid_file_name
from .gtk4_util import (Debouncer, action_group, file_icon_name, hbox, icon_button, idle_once, label, menu,
                        popup_menu)


class FileItem(GObject.Object):
    def __init__(self, name: str, path: str, is_dir: bool):
        super().__init__()
        self.name = name
        self.path = path
        self.is_dir = is_dir


class Explorer(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ws = ws
        self.window = ws.window
        self.root = ws.root
        self.stores: dict[str, Gio.ListStore] = {}
        self.monitors: dict[str, tuple[Gio.FileMonitor, int, Debouncer]] = {}
        self.excludes = IgnoreRules()
        self.show_hidden = True
        self.menu_target: FileItem | None = None
        # Git decorations: path → letter, folders holding changes, and the row
        # widgets currently bound (updated directly; touching the model would
        # collapse folders).
        self.decor: dict[str, str] = {}
        self.decor_dirs: set[str] = set()
        self._bound: set = set()

        header = hbox(0, "cz-section-header")
        self.title = label((ws.name or "No Folder").upper(), ellipsize=True, hexpand=True)
        header.append(self.title)
        for icon, tip, fn in (("document-new-symbolic", "New File…", lambda: self.new_entry(False)),
                              ("folder-new-symbolic", "New Folder…", lambda: self.new_entry(True)),
                              ("view-refresh-symbolic", "Refresh Explorer", self.refresh),
                              ("cz-collapse-all-symbolic", "Collapse Folders", self.collapse_all)):
            header.append(icon_button(icon, tip, on_click=fn))
        self.append(header)

        if self.root is None:
            page = Adw.StatusPage(title="No Folder Open", icon_name="folder-symbolic",
                                  description="Files opened without a folder appear as tabs.")
            page.add_css_class("compact")
            btn = Gtk.Button(label="Open Folder…", halign=Gtk.Align.CENTER, action_name="win.open-folder")
            btn.add_css_class("pill")
            page.set_child(btn)
            page.set_vexpand(True)
            self.append(page)
            self.list = None
            return

        self.root_store = Gio.ListStore(item_type=FileItem)
        self.tree = Gtk.TreeListModel.new(self.root_store, False, False, self._create_children)
        self.selection = Gtk.SingleSelection(model=self.tree, autoselect=False, can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        factory.connect("unbind", self._unbind)
        self.list = Gtk.ListView(model=self.selection, factory=factory)
        self.list.add_css_class("cz-tree")
        self.list.connect("activate", self._on_activate)
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.list.add_controller(keys)
        scroller = Gtk.ScrolledWindow(child=self.list, vexpand=True)
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.append(scroller)

        # Right-click on empty space: actions on the root folder.
        bg_click = Gtk.GestureClick(button=3)
        bg_click.connect("pressed", self._on_background_menu)
        scroller.add_controller(bg_click)

        action_group(self, "explorer", {
            "open": lambda: self._act_open(),
            "open-side": lambda: self._act_open(side=True),
            "new-file": lambda: self.new_entry(False),
            "new-folder": lambda: self.new_entry(True),
            "rename": lambda: self.rename(),
            "delete": lambda: self.delete(),
            "copy-path": lambda: self._act_copy(False),
            "copy-relative-path": lambda: self._act_copy(True),
            "reveal": lambda: self._act_reveal(),
            "terminal": lambda: self._act_terminal(),
            "find-in-folder": lambda: self._act_find(),
        })
        self.apply_prefs(reload=False)
        self._fill(self.root_store, self.root)
        self._watch(self.root, self.root_store)
        ws.git.connect("changed", lambda *_a: self.update_decorations())

    # ------------------------------------------------------------------ prefs

    def apply_prefs(self, reload: bool = True) -> None:
        cfg = self.window.config
        self.excludes = IgnoreRules(cfg.patterns("explorer_exclude"))
        self.show_hidden = bool(cfg.get("show_hidden_files"))
        if reload and self.list is not None:
            self.refresh()

    # ------------------------------------------------------------------ model

    def _entries(self, path: str):
        try:
            return scan_dir(path, self.root, self.excludes, self.show_hidden)
        except OSError:
            return []

    def _fill(self, store: Gio.ListStore, path: str) -> None:
        items = [FileItem(e.name, e.path, e.is_dir) for e in self._entries(path)]
        store.splice(0, store.get_n_items(), items)

    def _create_children(self, item: FileItem):
        if not item.is_dir:
            return None
        store = self.stores.get(item.path)
        if store is None:
            store = Gio.ListStore(item_type=FileItem)
            self.stores[item.path] = store
            self._fill(store, item.path)
            self._watch(item.path, store)
        return store

    def _watch(self, path: str, store: Gio.ListStore) -> None:
        if path in self.monitors:
            return
        try:
            mon = Gio.File.new_for_path(path).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        except GLib.Error:
            return
        deb = Debouncer(200, lambda: self._resync(path))

        def changed(*_a):
            deb()
            # A file's content changing doesn't touch .git: tell Git too.
            self.ws.git.refresh_soon()
        hid = mon.connect("changed", changed)
        self.monitors[path] = (mon, hid, deb)

    def _resync(self, path: str) -> None:
        store = self.root_store if path == self.root else self.stores.get(path)
        if store is None:
            return
        if not os.path.isdir(path):
            self._forget(path)
            return
        old = [store.get_item(i) for i in range(store.get_n_items())]
        new_entries = self._entries(path)
        old_keys = [(it.name, it.is_dir) for it in old]
        new_keys = [(e.name, e.is_dir) for e in new_entries]
        if old_keys == new_keys:
            return
        sm = difflib.SequenceMatcher(a=old_keys, b=new_keys, autojunk=False)
        for tag, i1, i2, j1, j2 in reversed(sm.get_opcodes()):
            if tag == "equal":
                continue
            add = [FileItem(e.name, e.path, e.is_dir) for e in new_entries[j1:j2]]
            for it in old[i1:i2]:
                if it.is_dir:
                    self._forget(it.path)
            store.splice(i1, i2 - i1, add)
        self.ws.files_changed()

    def _forget(self, path: str) -> None:
        """Stop watching a folder (and those under it) that went away."""
        for p in [p for p in self.monitors if p == path or p.startswith(path + os.sep)]:
            mon, hid, deb = self.monitors.pop(p)
            deb.cancel()
            mon.disconnect(hid)
            mon.cancel()
        for p in [p for p in self.stores if p == path or p.startswith(path + os.sep)]:
            self.stores.pop(p, None)

    def refresh(self) -> None:
        if self.list is None:
            return
        expanded = self.expanded_paths()
        for p in list(self.monitors):
            self._forget(p)
        self.stores.clear()
        self._fill(self.root_store, self.root)
        self._watch(self.root, self.root_store)
        self.restore_expanded(expanded)
        self.ws.files_changed()

    def close(self) -> None:
        for p in list(self.monitors):
            self._forget(p)

    # ------------------------------------------------------------------ rows

    def _setup(self, _factory, item: Gtk.ListItem) -> None:
        expander = Gtk.TreeExpander()
        box = hbox(5)
        icon = Gtk.Image(pixel_size=14)
        name = label("", ellipsize=True)
        letter = label("", "cz-git-letter", xalign=0.5)
        letter.set_width_chars(2)
        name.set_hexpand(True)
        box.append(icon)
        box.append(name)
        box.append(letter)
        expander.set_child(box)
        item.set_child(expander)
        expander._letter = letter
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._on_row_pressed, item)
        expander.add_controller(click)
        expander._icon = icon
        expander._name = name
        expander._handler = None

    def _bind(self, _factory, item: Gtk.ListItem) -> None:
        expander = item.get_child()
        row = item.get_item()
        expander.set_list_row(row)
        fi: FileItem = row.get_item()
        expander._name.set_text(fi.name)
        expander.set_tooltip_text(os.path.relpath(fi.path, self.root))

        def update_icon(*_a):
            expander._icon.set_from_icon_name(file_icon_name(fi.path, fi.is_dir, row.get_expanded()))
        update_icon()
        expander._handler = (row, row.connect("notify::expanded", update_icon))
        expander._fi = fi
        self._bound.add(expander)
        self._decorate(expander)

    def _unbind(self, _factory, item: Gtk.ListItem) -> None:
        expander = item.get_child()
        self._bound.discard(expander)
        expander._fi = None
        if expander._handler:
            row, hid = expander._handler
            row.disconnect(hid)
            expander._handler = None
        expander.set_list_row(None)

    # ------------------------------------------------------------------ git decorations

    def update_decorations(self) -> None:
        self.decor = self.ws.git.decorations()
        dirs = set()
        for p in self.decor:
            d = os.path.dirname(p)
            while d and d.startswith(self.root) and d not in dirs:
                dirs.add(d)
                if d == self.root:
                    break
                d = os.path.dirname(d)
        self.decor_dirs = dirs
        for exp in list(self._bound):
            self._decorate(exp)

    def _decorate(self, exp) -> None:
        fi = getattr(exp, "_fi", None)
        name = exp._name
        letter = exp._letter
        for c in list(name.get_css_classes()):
            if c.startswith("cz-git-"):
                name.remove_css_class(c)
        for c in list(letter.get_css_classes()):
            if c.startswith("cz-git-") and c != "cz-git-letter":
                letter.remove_css_class(c)
        if fi is None:
            letter.set_text("")
            return
        if fi.is_dir:
            on = fi.path in self.decor_dirs
            letter.set_text("•" if on else "")
            if on:
                name.add_css_class("cz-git-dir")
                letter.add_css_class("cz-git-dir")
            return
        code = self.decor.get(fi.path, "")
        letter.set_text(code)
        if code:
            cls = {"M": "cz-git-M", "A": "cz-git-A", "U": "cz-git-U", "D": "cz-git-D", "R": "cz-git-A",
                   "C": "cz-git-A", "!": "cz-git-C"}.get(code, "cz-git-M")
            name.add_css_class(cls)
            letter.add_css_class(cls)

    def _row_item(self, position: int) -> FileItem | None:
        row = self.tree.get_row(position)
        return row.get_item() if row is not None else None

    def _on_row_pressed(self, gesture, n_press, x, y, list_item: Gtk.ListItem):
        pos = list_item.get_position()
        row = self.tree.get_row(pos)
        if row is None:
            return
        fi: FileItem = row.get_item()
        button = gesture.get_current_button()
        if button == 1:
            self.selection.set_selected(pos)
            row_widget = gesture.get_widget().get_parent()
            if row_widget is not None:
                row_widget.grab_focus()
            if fi.is_dir:
                if n_press == 1:
                    row.set_expanded(not row.get_expanded())
            else:
                ctrl = bool(gesture.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK)
                if ctrl:
                    self.ws.open_file(fi.path, preview=False, side=True)
                else:
                    self.ws.open_file(fi.path, preview=(n_press == 1), focus=(n_press == 2))
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        elif button == 2 and not fi.is_dir:
            self.ws.open_file(fi.path, preview=False)
        elif button == 3:
            self.selection.set_selected(pos)
            self.menu_target = fi
            sections = []
            if not fi.is_dir:
                sections.append([("Open", "explorer.open"), ("Open to the Side", "explorer.open-side")])
            sections.append([("New File…", "explorer.new-file"), ("New Folder…", "explorer.new-folder")])
            sections.append([("Reveal in Files", "explorer.reveal"), ("Open in Terminal", "explorer.terminal")]
                            + ([("Find in Folder…", "explorer.find-in-folder")] if fi.is_dir else []))
            sections.append([("Copy Path", "explorer.copy-path"), ("Copy Relative Path", "explorer.copy-relative-path")])
            sections.append([("Rename…", "explorer.rename"), ("Move to Trash", "explorer.delete")])
            widget = gesture.get_widget()
            popup_menu(widget, menu(*sections), x, y)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_background_menu(self, gesture, _n, x, y):
        self.menu_target = None
        popup_menu(gesture.get_widget(), menu(
            [("New File…", "explorer.new-file"), ("New Folder…", "explorer.new-folder")],
            [("Reveal in Files", "explorer.reveal"), ("Open in Terminal", "explorer.terminal"),
             ("Find in Folder…", "explorer.find-in-folder")],
            [("Copy Path", "explorer.copy-path")]), x, y)

    def _on_activate(self, _list, position: int) -> None:
        row = self.tree.get_row(position)
        if row is None:
            return
        fi = row.get_item()
        if fi.is_dir:
            row.set_expanded(not row.get_expanded())
        else:
            self.ws.open_file(fi.path, preview=False)

    def _on_key(self, _ctl, keyval, _code, state):
        fi = self.selected()
        if keyval == Gdk.KEY_F2 and fi is not None:
            self.menu_target = fi
            self.rename()
            return True
        if keyval == Gdk.KEY_Delete and fi is not None:
            self.menu_target = fi
            self.delete()
            return True
        return False

    def selected(self) -> FileItem | None:
        pos = self.selection.get_selected()
        if pos == Gtk.INVALID_LIST_POSITION:
            return None
        return self._row_item(pos)

    # ------------------------------------------------------------------ expansion

    def expanded_paths(self) -> list[str]:
        if self.list is None:
            return []
        out = []
        for i in range(self.tree.get_n_items()):
            row = self.tree.get_row(i)
            if row is not None and row.get_expanded():
                out.append(os.path.relpath(row.get_item().path, self.root))
        return out

    def restore_expanded(self, rels: list[str]) -> None:
        if self.list is None:
            return
        for rel in sorted(rels, key=lambda r: r.count(os.sep)):
            row = self._find_row(os.path.join(self.root, rel))
            if row is not None and row.is_expandable():
                row.set_expanded(True)

    def _find_row(self, path: str):
        for i in range(self.tree.get_n_items()):
            row = self.tree.get_row(i)
            if row is not None and row.get_item().path == path:
                return row
        return None

    def collapse_all(self) -> None:
        if self.list is None:
            return
        for i in reversed(range(self.tree.get_n_items())):
            row = self.tree.get_row(i)
            if row is not None and row.get_expanded():
                row.set_expanded(False)

    def reveal(self, path: str) -> bool:
        """Expand the folders down to ``path``, select it and scroll to it."""
        if self.list is None or not path.startswith(self.root + os.sep):
            return False
        rel = os.path.relpath(path, self.root)
        parts = rel.split(os.sep)
        cur = self.root
        for p in parts[:-1]:
            cur = os.path.join(cur, p)
            row = self._find_row(cur)
            if row is None:
                return False
            row.set_expanded(True)
        for i in range(self.tree.get_n_items()):
            row = self.tree.get_row(i)
            if row is not None and row.get_item().path == path:
                self.selection.set_selected(i)
                if hasattr(self.list, "scroll_to"):
                    self.list.scroll_to(i, Gtk.ListScrollFlags.NONE, None)
                return True
        return False

    # ------------------------------------------------------------------ file operations

    def _target_dir(self) -> str:
        fi = self.menu_target or self.selected()
        if fi is None:
            return self.root
        return fi.path if fi.is_dir else os.path.dirname(fi.path)

    def new_entry(self, folder: bool) -> None:
        if self.root is None:
            return
        parent = self._target_dir()
        self.menu_target = None
        default = unique_child_name(parent, "new-folder" if folder else "untitled.txt")
        rel_parent = os.path.relpath(parent, self.root)
        where = "the workspace folder" if rel_parent == "." else rel_parent

        def create(name: str):
            problem = valid_file_name(name)
            if problem:
                self.window.toast(problem)
                return
            path = os.path.join(parent, name)
            if os.path.exists(path):
                self.window.toast(f"“{name}” already exists.")
                return
            try:
                if folder:
                    os.makedirs(path)
                else:
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "x", encoding="utf-8"):
                        pass
            except OSError as e:
                self.window.toast(f"Couldn't create “{name}”: {e.strerror or e}")
                return
            self._resync(parent)
            idle_once(self.reveal, path)
            if not folder:
                self.ws.open_file(path, preview=False)

        self.window.prompt("New Folder" if folder else "New File", f"In {where}. Use / to create subfolders.",
                           default, "Create", create)

    def rename(self) -> None:
        fi = self.menu_target or self.selected()
        self.menu_target = None
        if fi is None:
            return

        def do(name: str):
            if name == fi.name:
                return
            problem = valid_file_name(name)
            if problem or "/" in name:
                self.window.toast(problem or "A new name can't contain “/”.")
                return
            dest = os.path.join(os.path.dirname(fi.path), name)
            if os.path.exists(dest) and dest.lower() != fi.path.lower():
                self.window.toast(f"“{name}” already exists.")
                return
            try:
                os.rename(fi.path, dest)
            except OSError as e:
                self.window.toast(f"Couldn't rename: {e.strerror or e}")
                return
            self.ws.path_renamed(fi.path, dest)
            self._resync(os.path.dirname(fi.path))
            idle_once(self.reveal, dest)

        self.window.prompt("Rename", fi.name, fi.name, "Rename", do, select_stem=not fi.is_dir)

    def delete(self) -> None:
        fi = self.menu_target or self.selected()
        self.menu_target = None
        if fi is None:
            return
        kind = "folder" if fi.is_dir else "file"

        def do(ok: bool):
            if not ok:
                return
            gfile = Gio.File.new_for_path(fi.path)

            def done(f, res, _data=None):
                try:
                    f.trash_finish(res)
                except GLib.Error as e:
                    self.window.toast(f"Couldn't move “{fi.name}” to the trash: {e.message}")
                    return
                self.ws.path_deleted(fi.path)
                self._resync(os.path.dirname(fi.path))
            gfile.trash_async(GLib.PRIORITY_DEFAULT, None, done, None)

        self.window.confirm(f"Move “{fi.name}” to the Trash?",
                            f"The {kind} can be restored from the Trash." +
                            (" Everything inside it goes too." if fi.is_dir else ""),
                            "Move to Trash", do, destructive=True)

    def _act_open(self, side: bool = False) -> None:
        fi = self.menu_target
        if fi is not None and not fi.is_dir:
            self.ws.open_file(fi.path, preview=False, side=side)

    def _act_copy(self, relative: bool) -> None:
        fi = self.menu_target
        self.window.copy_path(fi.path if fi else self.root, relative=relative, root=self.root)

    def _act_reveal(self) -> None:
        fi = self.menu_target
        self.window.reveal_in_files(fi.path if fi else self.root)

    def _act_terminal(self) -> None:
        self.ws.panel.new_terminal(self._target_dir())

    def _act_find(self) -> None:
        rel = os.path.relpath(self._target_dir(), self.root)
        self.ws.show_search(include="" if rel == "." else rel + "/")
