"""The status bar: the folder on the left; the cursor position,
indentation, encoding, line endings and language of the active editor on
the right. Indentation, line endings and language are menus."""

from __future__ import annotations

from gi.repository import Gio, Gtk, GtkSource

from .gtk4_document import NEWLINE_NAMES
from .gtk4_util import esc, hbox, label


class StatusBar(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self.window = window
        self.add_css_class("cz-statusbar")

        self.folder = self._button("folder-symbolic", "Show Explorer", "win.show-explorer")
        self.append(self.folder)
        self.branch = self._button("cz-branch-symbolic", "Source Control (Ctrl+Shift+G)", "win.show-scm")
        self.branch.set_visible(False)
        self.append(self.branch)
        self.message = label("", "cz-status-text", ellipsize=True, hexpand=True)
        self.append(self.message)

        self.position = self._button(None, "Go to Line (Ctrl+G)", "win.go-to-line")
        self.indent = Gtk.MenuButton()
        self.indent.set_tooltip_text("Select Indentation")
        indent_menu = Gio.Menu()
        kind = Gio.Menu()
        kind.append("Indent Using Spaces", "win.indent-style::spaces")
        kind.append("Indent Using Tabs", "win.indent-style::tabs")
        indent_menu.append_section(None, kind)
        widths = Gio.Menu()
        for n in (2, 3, 4, 6, 8):
            widths.append(f"Tab Width: {n}", f"win.tab-width::{n}")
        indent_menu.append_section(None, widths)
        redetect = Gio.Menu()
        redetect.append("Detect Indentation from Content", "win.detect-indentation")
        indent_menu.append_section(None, redetect)
        self.indent.set_menu_model(indent_menu)
        self.encoding = label("", "cz-status-text")
        self.encoding.set_tooltip_text("Encoding (kept when saving)")
        self.eol = Gtk.MenuButton()
        self.eol.set_tooltip_text("Select End of Line Sequence")
        eol_menu = Gio.Menu()
        for key, name in NEWLINE_NAMES.items():
            eol_menu.append(name, f"win.newline::{key}")
        self.eol.set_menu_model(eol_menu)
        self.language = Gtk.MenuButton()
        self.language.set_tooltip_text("Select Language Mode")
        self.language.set_popover(self._language_popover())
        for w in (self.indent, self.eol, self.language):
            w.add_css_class("flat")
        for w in (self.position, self.indent, self.encoding, self.eol, self.language):
            self.append(w)
        self.editor_widgets = (self.position, self.indent, self.encoding, self.eol, self.language)

    def _button(self, icon, tooltip, action) -> Gtk.Button:
        b = Gtk.Button()
        b.add_css_class("flat")
        b.set_focus_on_click(False)
        b.set_tooltip_text(tooltip)
        b.set_action_name(action)
        box = hbox(4)
        if icon:
            img = Gtk.Image(icon_name=icon, pixel_size=12)
            box.append(img)
        lab = Gtk.Label()
        box.append(lab)
        b.set_child(box)
        b._label = lab
        return b

    # ------------------------------------------------------------------ language chooser

    def _language_popover(self) -> Gtk.Popover:
        pop = Gtk.Popover()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.lang_search = Gtk.SearchEntry(placeholder_text="Select language mode")
        box.append(self.lang_search)
        self.lang_list = Gtk.ListBox()
        self.lang_list.add_css_class("navigation-sidebar")
        self.lang_list.set_selection_mode(Gtk.SelectionMode.NONE)
        lm = GtkSource.LanguageManager.get_default()
        langs = [(None, "Plain Text")]
        for lid in lm.get_language_ids() or []:
            lang = lm.get_language(lid)
            if lang is not None and not lang.get_hidden():
                langs.append((lid, lang.get_name()))
        langs[1:] = sorted(langs[1:], key=lambda t: t[1].casefold())
        for lid, name in langs:
            row = Gtk.ListBoxRow()
            row.set_child(label(name))
            row._lid = lid
            row._name = name
            self.lang_list.append(row)
        self.lang_list.set_filter_func(lambda row: self.lang_search.get_text().casefold() in row._name.casefold())
        self.lang_search.connect("search-changed", lambda *_a: self.lang_list.invalidate_filter())
        self.lang_list.connect("row-activated", lambda _l, row: self._pick_language(pop, row._lid))
        self.lang_search.connect("activate", lambda *_a: self._pick_first(pop))
        sw = Gtk.ScrolledWindow(child=self.lang_list)
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_min_content_height(280)
        sw.set_min_content_width(220)
        box.append(sw)
        pop.set_child(box)
        pop.connect("show", lambda *_a: (self.lang_search.set_text(""), self.lang_search.grab_focus()))
        return pop

    def _pick_first(self, pop) -> None:
        row = self.lang_list.get_first_child()
        q = self.lang_search.get_text().casefold()
        while row is not None:
            if isinstance(row, Gtk.ListBoxRow) and q in row._name.casefold():
                self._pick_language(pop, row._lid)
                return
            row = row.get_next_sibling()

    def _pick_language(self, pop, lid) -> None:
        pop.popdown()
        view = self.window.active_view()
        if view is None:
            return
        lang = GtkSource.LanguageManager.get_default().get_language(lid) if lid else None
        view.doc.set_language(lang)

    def open_language_menu(self) -> None:
        if self.language.get_visible():
            self.language.popup()

    def open_indent_menu(self) -> None:
        if self.indent.get_visible():
            self.indent.popup()

    # ------------------------------------------------------------------ updating

    def update(self) -> None:
        win = self.window
        ws = win.active_workspace()
        st = ws.git.status if ws is not None and ws.git.is_repo else None
        self.branch.set_visible(st is not None)
        if st is not None:
            name = st.branch or (st.oid[:8] if st.oid else "no commits")
            extra = ""
            if st.upstream and (st.ahead or st.behind):
                extra = f"  ↑{st.ahead} ↓{st.behind}"
            n = st.count
            self.branch._label.set_text(name + extra + (f"  ●{n}" if n else ""))
            self.branch.set_tooltip_text(f"Branch {name}" + (f", {n} changed file{'s' if n != 1 else ''}" if n else "")
                                         + (f"\n{st.ahead} ahead, {st.behind} behind {st.upstream} (as of the last "
                                            "fetch outside this app)" if st.upstream else ""))
        if ws is None:
            self.folder.set_visible(False)
        else:
            self.folder.set_visible(True)
            self.folder._label.set_text(ws.name or "No Folder")
            self.folder.set_tooltip_text(ws.root or "Files opened without a folder")
        view = win.active_view()
        for w in self.editor_widgets:
            w.set_visible(view is not None)
        if view is None:
            return
        doc = view.doc
        line, col = view.cursor()
        b = doc.buffer
        sel = b.get_selection_bounds()
        pos = f"Ln {line + 1}, Col {col + 1}"
        if sel:
            n = sel[1].get_offset() - sel[0].get_offset()
            pos += f" ({n} selected)"
        self.position._label.set_text(pos)
        self.indent.set_label(f"Spaces: {doc.indent_width}" if doc.use_spaces else f"Tab Size: {doc.indent_width}")
        self.encoding.set_text(doc.encoding_name())
        self.eol.set_label(NEWLINE_NAMES.get(doc.newline, "LF"))
        self.language.set_label(doc.language_name())

    def flash(self, text: str) -> None:
        self.message.set_markup(esc(text))
