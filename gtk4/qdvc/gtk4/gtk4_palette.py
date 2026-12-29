"""Quick Open, the Command Palette and Go to Line: one floating box at the
top of the window, as in VS Code. What it does depends on the first
character of what is typed: nothing for files (Ctrl+P), ``>`` for commands
(Ctrl+Shift+P, F1), ``:`` for a line number (Ctrl+G). In file mode,
``name:42`` opens the file at line 42."""

from __future__ import annotations

import os
import re

from gi.repository import Gdk, Gio, GObject, Gtk

from .. import fuzzy
from ..ui_prefs import PALETTE
from .gtk4_util import esc, file_icon_name, hbox, label

MAX_ROWS = 60
_LINE_SUFFIX = re.compile(r"^(.*?)(?::(\d+))?(?::(\d+))?$")


def accel_label(accels) -> str:
    out = []
    for a in accels[:1]:
        ok, key, mods = Gtk.accelerator_parse(a)
        out.append(Gtk.accelerator_get_label(key, mods) if ok else a)
    return " ".join(out)


class PaletteItem(GObject.Object):
    def __init__(self, markup: str, detail: str = "", accel: str = "", icon: str | None = None,
                 payload=None, kind: str = ""):
        super().__init__()
        self.markup = markup
        self.detail = detail
        self.accel = accel
        self.icon = icon
        self.payload = payload
        self.kind = kind


class Palette(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.window = window
        self.add_css_class("cz-palette")
        self.set_halign(Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.START)
        self.set_margin_top(4)
        self.set_size_request(620, -1)
        self.recent_commands: list[str] = []

        self.entry = Gtk.Entry(hexpand=True)
        self.entry.connect("changed", lambda *_a: self.refilter())
        self.entry.connect("activate", lambda *_a: self.accept())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.entry.add_controller(keys)
        self.append(self.entry)

        self.store = Gio.ListStore(item_type=PaletteItem)
        self.selection = Gtk.SingleSelection(model=self.store, autoselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        self.list = Gtk.ListView(model=self.selection, factory=factory, single_click_activate=True)
        self.list.connect("activate", lambda _l, pos: self.accept(pos))
        self.scroller = Gtk.ScrolledWindow(child=self.list)
        self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroller.set_max_content_height(420)
        self.scroller.set_propagate_natural_height(True)
        self.append(self.scroller)
        self.empty = label("", "dim-label", xalign=0.5)
        self.empty.set_margin_top(4)
        self.empty.set_margin_bottom(6)
        self.append(self.empty)

        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_a: self._maybe_close())
        self.add_controller(focus)
        self.set_visible(False)

    # ------------------------------------------------------------------ open / close

    def open(self, prefix: str = "") -> None:
        self.set_visible(True)
        self.entry.set_text(prefix)
        self.entry.grab_focus()
        self.entry.set_position(-1)
        ws = self.window.active_workspace()
        if ws is not None and not prefix:
            ws.ensure_file_index(lambda: self.refilter() if self.get_visible() else None)
        self.refilter()

    def close(self, refocus: bool = True) -> None:
        if not self.get_visible():
            return
        self.set_visible(False)
        if refocus:
            v = self.window.active_view()
            if v is not None:
                v.focus()

    def _maybe_close(self) -> None:
        # Focus can move between the entry and the list inside the palette.
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        w = focus
        while w is not None:
            if w is self:
                return
            w = w.get_parent()
        self.close(refocus=False)

    # ------------------------------------------------------------------ filtering

    def mode(self) -> str:
        t = self.entry.get_text()
        if t.startswith(">"):
            return "commands"
        if t.startswith(":"):
            return "line"
        return "files"

    def refilter(self) -> None:
        text = self.entry.get_text()
        mode = self.mode()
        items: list[PaletteItem] = []
        empty = ""
        if mode == "commands":
            items = self._commands(text[1:].strip())
            empty = "No matching commands"
        elif mode == "line":
            items, empty = self._line(text[1:].strip())
        else:
            items, empty = self._files(text.strip())
        self.store.splice(0, self.store.get_n_items(), items)
        self.empty.set_text(empty)
        self.empty.set_visible(not items and bool(empty))
        self.scroller.set_visible(bool(items))
        if items:
            self.selection.set_selected(0)
            if hasattr(self.list, "scroll_to"):
                self.list.scroll_to(0, Gtk.ListScrollFlags.NONE, None)

    def _commands(self, query: str) -> list[PaletteItem]:
        cands = []
        for c in PALETTE:
            if not self.window.lookup_action_enabled(c.action):
                continue
            cands.append(c)
        if not query:
            order = {a: i for i, a in enumerate(self.recent_commands)}
            cands.sort(key=lambda c: (order.get(c.action, 10_000), c.section, c.title))
            scored = [(c, []) for c in cands]
        else:
            scored = fuzzy.filter_sorted(query, cands, key=lambda c: f"{c.section}: {c.title} {c.keywords}",
                                         limit=MAX_ROWS)
        out = []
        for c, pos in scored[:MAX_ROWS]:
            full = f"{c.section}: {c.title}"
            pos = [p for p in pos if p < len(full)]
            recent = " · recently used" if not query and c.action in self.recent_commands[:5] else ""
            out.append(PaletteItem(fuzzy.highlight_markup(full, pos, esc), recent, accel_label(c.accels),
                                   None, c.action, "command"))
        return out

    def _line(self, text: str) -> tuple[list[PaletteItem], str]:
        view = self.window.active_view()
        if view is None:
            return [], "Open a file first to go to a line."
        n = view.doc.buffer.get_line_count()
        line, col = view.cursor()
        if not text:
            return [], f"Current line: {line + 1}, character: {col + 1}. Type a line number between 1 and {n}."
        m = re.match(r"^(\d+)(?::(\d+))?$", text)
        if not m:
            return [], "Type a line number, optionally followed by :column."
        ln = max(1, min(n, int(m.group(1))))
        c = int(m.group(2)) if m.group(2) else 1
        what = f"Go to line {ln}" + (f", character {c}" if m.group(2) else "")
        return [PaletteItem(esc(what), "", "", "go-next-symbolic", (ln - 1, max(0, c - 1)), "line")], ""

    def _files(self, text: str) -> tuple[list[PaletteItem], str]:
        ws = self.window.active_workspace()
        if ws is None:
            return [], "Open a folder first."
        m = _LINE_SUFFIX.match(text)
        query, line, col = (m.group(1), m.group(2), m.group(3)) if m else (text, None, None)
        target = (int(line) - 1 if line else None, int(col) - 1 if col else 0)
        out: list[PaletteItem] = []
        if not query:
            # Recently opened files first, as VS Code does.
            for path in ws.recent_files()[:MAX_ROWS]:
                rel = os.path.relpath(path, ws.root) if ws.root and path.startswith(ws.root + os.sep) else path
                out.append(PaletteItem(esc(os.path.basename(path)), os.path.dirname(rel), "recently opened",
                                       file_icon_name(path), (path, target), "file"))
            if out:
                return out, ""
        files = ws.file_index or []
        if not files:
            return [], ("Indexing files…" if ws.indexing else
                        "No files to show." if ws.root else "Open a folder to find files in it.")
        for rel, pos in fuzzy.filter_sorted(query, files, limit=MAX_ROWS):
            cut = rel.rfind("/") + 1
            name = rel[cut:]
            name_pos = [p - cut for p in pos if p >= cut]
            out.append(PaletteItem(fuzzy.highlight_markup(name, name_pos, esc), rel[:cut].rstrip("/"), "",
                                   file_icon_name(rel), (os.path.join(ws.root, rel), target), "file"))
        empty = "" if out else ("Indexing files…" if ws.indexing else "No matching files")
        return out, empty

    # ------------------------------------------------------------------ rows

    def _setup(self, _f, item: Gtk.ListItem) -> None:
        row = hbox(8)
        icon = Gtk.Image(pixel_size=14)
        title = label("", ellipsize=True)
        detail = label("", "cz-detail", ellipsize=True, hexpand=True)
        accel = label("", "cz-accel", xalign=1.0)
        for w in (icon, title, detail, accel):
            row.append(w)
        row._parts = (icon, title, detail, accel)
        item.set_child(row)

    def _bind(self, _f, item: Gtk.ListItem) -> None:
        icon, title, detail, accel = item.get_child()._parts
        it: PaletteItem = item.get_item()
        icon.set_visible(it.icon is not None)
        if it.icon:
            icon.set_from_icon_name(it.icon)
        title.set_markup(it.markup)
        detail.set_text(it.detail)
        accel.set_text(it.accel)
        accel.set_visible(bool(it.accel))

    # ------------------------------------------------------------------ keys and accept

    def _on_key(self, _ctl, keyval, _code, state):
        n = self.store.get_n_items()
        sel = self.selection.get_selected()
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        if keyval in (Gdk.KEY_Down, Gdk.KEY_Up, Gdk.KEY_Page_Down, Gdk.KEY_Page_Up) and n:
            step = {Gdk.KEY_Down: 1, Gdk.KEY_Up: -1, Gdk.KEY_Page_Down: 10, Gdk.KEY_Page_Up: -10}[keyval]
            cur = 0 if sel == Gtk.INVALID_LIST_POSITION else sel
            nxt = max(0, min(n - 1, cur + step)) if abs(step) > 1 else (cur + step) % n
            self.selection.set_selected(nxt)
            if hasattr(self.list, "scroll_to"):
                self.list.scroll_to(nxt, Gtk.ListScrollFlags.NONE, None)
            return True
        return False

    def accept(self, pos: int | None = None) -> None:
        if pos is None:
            pos = self.selection.get_selected()
        if pos == Gtk.INVALID_LIST_POSITION or pos >= self.store.get_n_items():
            return
        it: PaletteItem = self.store.get_item(pos)
        self.close(refocus=it.kind != "file")
        if it.kind == "command":
            if it.payload in self.recent_commands:
                self.recent_commands.remove(it.payload)
            self.recent_commands.insert(0, it.payload)
            del self.recent_commands[20:]
            self.window.run_action(it.payload)
        elif it.kind == "line":
            view = self.window.active_view()
            if view is not None:
                view.go_to(*it.payload)
                view.focus()
        elif it.kind == "file":
            path, (line, col) = it.payload
            ws = self.window.active_workspace()
            if ws is not None:
                if line is not None:
                    ws.open_file(path, line=line, col=col, preview=False)
                else:
                    ws.open_file(path, preview=False)
