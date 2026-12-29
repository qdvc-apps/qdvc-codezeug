"""Find and replace within one editor: a small floating bar at the top
right of the text, as in VS Code, using GtkSourceView's search context
(which highlights every match)."""

from __future__ import annotations

from gi.repository import GLib, Gdk, Gtk, GtkSource

from .gtk4_util import Debouncer, hbox, icon_button, label, vbox


def _toggle(text: str, tooltip: str) -> Gtk.ToggleButton:
    b = Gtk.ToggleButton()
    lab = Gtk.Label(label=text)
    lab.add_css_class("cz-toggle-label")
    b.set_child(lab)
    b.add_css_class("flat")
    b.set_tooltip_text(tooltip)
    b.set_focus_on_click(False)
    return b


class FindBar(Gtk.Box):
    def __init__(self, editor):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.editor = editor
        self.add_css_class("cz-findbar")
        self.set_halign(Gtk.Align.END)
        self.set_valign(Gtk.Align.START)
        self.settings = GtkSource.SearchSettings()
        self.settings.set_wrap_around(True)
        self.context: GtkSource.SearchContext | None = None
        self._count_handler = 0

        self.expand = icon_button("pan-end-symbolic", "Toggle Replace", on_click=self.toggle_replace)
        self.expand.set_valign(Gtk.Align.START)
        self.append(self.expand)

        rows = vbox(2)
        self.append(rows)
        row1 = hbox(2)
        self.entry = Gtk.Entry(placeholder_text="Find", width_chars=24)
        self.entry.set_hexpand(True)
        row1.append(self.entry)
        self.case = _toggle("Aa", "Match Case")
        self.word = _toggle("ab", "Match Whole Word")
        self.regex = _toggle(".*", "Use Regular Expression")
        for t in (self.case, self.word, self.regex):
            row1.append(t)
            t.connect("toggled", lambda *_a: self._apply_settings())
        self.count = label("No results", "cz-count", xalign=0.5)
        row1.append(self.count)
        row1.append(icon_button("go-up-symbolic", "Previous Match (Shift+Enter)", on_click=self.previous))
        row1.append(icon_button("go-down-symbolic", "Next Match (Enter)", on_click=self.next))
        row1.append(icon_button("window-close-symbolic", "Close (Escape)", on_click=self.close))
        rows.append(row1)

        self.replace_row = hbox(2)
        self.replace_entry = Gtk.Entry(placeholder_text="Replace", width_chars=24)
        self.replace_entry.set_hexpand(True)
        self.replace_row.append(self.replace_entry)
        rb = Gtk.Button(label="Replace")
        rb.set_tooltip_text("Replace (Enter)")
        rb.connect("clicked", lambda *_a: self.replace_one())
        rab = Gtk.Button(label="All")
        rab.set_tooltip_text("Replace All (Ctrl+Alt+Enter)")
        rab.connect("clicked", lambda *_a: self.replace_all())
        for b in (rb, rab):
            b.add_css_class("flat")
            b.set_focus_on_click(False)
            self.replace_row.append(b)
        self.replace_row.set_visible(False)
        rows.append(self.replace_row)

        self._live = Debouncer(80, self._search_from_cursor)
        self.entry.connect("changed", lambda *_a: self._on_text_changed())
        self.entry.connect("activate", lambda *_a: self.next())
        self.replace_entry.connect("activate", lambda *_a: self.replace_one())
        for w in (self.entry, self.replace_entry):
            keys = Gtk.EventControllerKey()
            keys.connect("key-pressed", self._on_key)
            w.add_controller(keys)
        self.set_visible(False)

    # ------------------------------------------------------------------ open / close

    @property
    def buffer(self) -> GtkSource.Buffer:
        return self.editor.doc.buffer

    def open(self, replace: bool = False) -> None:
        sel = self.buffer.get_selection_bounds()
        if sel:
            start, end = sel
            text = self.buffer.get_text(start, end, False)
            if text and "\n" not in text:
                self.entry.set_text(text)
        self._ensure_context()
        self.set_visible(True)
        self.set_replace(replace or self.replace_row.get_visible())
        target = self.replace_entry if replace and self.entry.get_text() else self.entry
        target.grab_focus()
        target.select_region(0, -1)
        self._apply_settings()

    def close(self) -> None:
        self.set_visible(False)
        self._drop_context()
        self.editor.view.grab_focus()

    def _ensure_context(self) -> None:
        if self.context is None or self.context.get_buffer() is not self.buffer:
            self._drop_context()
            self.context = GtkSource.SearchContext.new(self.buffer, self.settings)
            self.context.set_highlight(True)
            self._count_handler = self.context.connect("notify::occurrences-count", lambda *_a: self._update_count())

    def _drop_context(self) -> None:
        if self.context is not None:
            if self._count_handler:
                self.context.disconnect(self._count_handler)
            self.context.set_highlight(False)
        self.context = None
        self._count_handler = 0

    def toggle_replace(self) -> None:
        self.set_replace(not self.replace_row.get_visible())

    def set_replace(self, on: bool) -> None:
        self.replace_row.set_visible(on)
        self.expand.set_icon_name("pan-down-symbolic" if on else "pan-end-symbolic")

    # ------------------------------------------------------------------ searching

    def _apply_settings(self) -> None:
        self.settings.set_case_sensitive(self.case.get_active())
        self.settings.set_at_word_boundaries(self.word.get_active())
        self.settings.set_regex_enabled(self.regex.get_active())
        self.settings.set_search_text(self.entry.get_text() or None)
        self._update_count()

    def _on_text_changed(self) -> None:
        self._apply_settings()
        self._live()

    def _search_from_cursor(self) -> None:
        """Select the first match at or after the start of the selection,
        as the user types."""
        if self.context is None or not self.entry.get_text():
            return
        b = self.buffer
        sel = b.get_selection_bounds()
        start = sel[0] if sel else b.get_iter_at_mark(b.get_insert())
        self._select(self.context.forward(start))

    def _select(self, found) -> None:
        ok, start, end, _wrapped = found
        if not ok:
            self._update_count()
            return
        self.buffer.select_range(start, end)
        self.editor.scroll_to_cursor()
        self._update_count()

    def next(self) -> None:
        if not self.get_visible():
            self.open()
            return
        self._ensure_context()
        if self.context is None or not self.entry.get_text():
            return
        b = self.buffer
        sel = b.get_selection_bounds()
        it = sel[1] if sel else b.get_iter_at_mark(b.get_insert())
        self._select(self.context.forward(it))

    def previous(self) -> None:
        if not self.get_visible():
            self.open()
            return
        self._ensure_context()
        if self.context is None or not self.entry.get_text():
            return
        b = self.buffer
        sel = b.get_selection_bounds()
        it = sel[0] if sel else b.get_iter_at_mark(b.get_insert())
        self._select(self.context.backward(it))

    def _update_count(self) -> None:
        ctx = self.context
        text = self.entry.get_text()
        self.entry.remove_css_class("error")
        if ctx is None or not text:
            self.count.set_text("No results")
            return
        err = ctx.get_regex_error()
        if err is not None:
            self.entry.add_css_class("error")
            self.count.set_text("Bad pattern")
            self.entry.set_tooltip_text(err.message)
            return
        self.entry.set_tooltip_text(None)
        n = ctx.get_occurrences_count()
        if n < 0:
            self.count.set_text("…")
            return
        if n == 0:
            self.count.set_text("No results")
            self.entry.add_css_class("error")
            return
        sel = self.buffer.get_selection_bounds()
        pos = ctx.get_occurrence_position(sel[0], sel[1]) if sel else -1
        self.count.set_text(f"{pos} of {n}" if pos > 0 else f"{n} results" if n != 1 else "1 result")

    # ------------------------------------------------------------------ replacing

    def replace_one(self) -> None:
        self._ensure_context()
        if self.context is None or not self.entry.get_text():
            return
        b = self.buffer
        sel = b.get_selection_bounds()
        if sel and self.context.get_occurrence_position(sel[0], sel[1]) > 0:
            start, end = sel
            try:
                self.context.replace(start, end, self.replace_entry.get_text(), -1)
            except GLib.Error as e:
                self.editor.window.toast(f"Can't replace: {e.message}")
                return
        self.next()

    def replace_all(self) -> None:
        self._ensure_context()
        if self.context is None or not self.entry.get_text():
            return
        try:
            n = self.context.replace_all(self.replace_entry.get_text(), -1)
        except GLib.Error as e:
            self.editor.window.toast(f"Can't replace: {e.message}")
            return
        self.editor.window.toast(f"Replaced {n} occurrence{'s' if n != 1 else ''}")
        self._update_count()

    # ------------------------------------------------------------------ keys

    def _on_key(self, _ctl, keyval, _code, state):
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(state & Gdk.ModifierType.ALT_MASK)
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if ctrl and alt:
                self.replace_all()
            elif shift:
                self.previous()
            else:
                return False          # "activate" handles plain Enter
            return True
        return False
