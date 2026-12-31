"""Preferences (Adw.PreferencesDialog, applied as you change them, no
Save button). The spec's backend selector is omitted: this app has only the
GTK 4 front-end (see MAINTENANCE.md)."""

from __future__ import annotations

from gi.repository import Adw, Gtk, GtkSource, Pango

from ..config import split_patterns
from .gtk4_util import esc


def _switch(group, cfg, key, title, subtitle, apply) -> Adw.ActionRow:
    row = Adw.ActionRow(title=esc(title), subtitle=esc(subtitle) if subtitle else "")
    sw = Gtk.Switch(valign=Gtk.Align.CENTER, active=bool(cfg.get(key)))

    def changed(s, _p):
        cfg.set(key, s.get_active())
        apply()
    sw.connect("notify::active", changed)
    row.add_suffix(sw)
    row.set_activatable_widget(sw)
    group.add(row)
    return row


def _combo(group, cfg, key, title, subtitle, choices, apply) -> Adw.ComboRow:
    """choices: [(value, label)]."""
    labels = Gtk.StringList()
    for _v, lab in choices:
        labels.append(lab)
    row = Adw.ComboRow(title=esc(title), subtitle=esc(subtitle) if subtitle else "", model=labels)
    values = [v for v, _l in choices]
    cur = cfg.get(key)
    row.set_selected(values.index(cur) if cur in values else 0)

    def changed(r, _p):
        i = r.get_selected()
        if 0 <= i < len(values):
            cfg.set(key, values[i])
            apply()
    row.connect("notify::selected", changed)
    group.add(row)
    return row


def _spin(group, cfg, key, title, subtitle, lo, hi, apply, step: int = 1) -> Adw.ActionRow:
    # Adw.SpinRow with a live notify::value handler has crashed in another
    # QDVC app (Cursed Knowledge); a plain Gtk.SpinButton, connected after its
    # value is set, avoids it.
    row = Adw.ActionRow(title=esc(title), subtitle=esc(subtitle) if subtitle else "")
    spin = Gtk.SpinButton.new_with_range(lo, hi, step)
    spin.set_valign(Gtk.Align.CENTER)
    spin.set_value(cfg.int_in(key, lo, hi))

    def changed(s):
        cfg.set(key, int(s.get_value()))
        apply()
    spin.connect("value-changed", changed)
    row.add_suffix(spin)
    group.add(row)
    return row


def _entry(group, cfg, key, title, apply) -> Adw.EntryRow:
    row = Adw.EntryRow(title=esc(title))
    row.set_text(str(cfg.get(key) or ""))
    row.set_show_apply_button(True)

    def applied(r):
        cfg.set(key, ", ".join(split_patterns(r.get_text())) if key.endswith("exclude") else r.get_text().strip())
        apply()
    row.connect("apply", applied)
    group.add(row)
    return row


def _font(group, cfg, key, title, subtitle, apply, monospace: bool = True) -> Adw.ActionRow:
    row = Adw.ActionRow(title=esc(title), subtitle=esc(subtitle) if subtitle else "")
    dialog = Gtk.FontDialog(title=title)
    btn = Gtk.FontDialogButton(dialog=dialog, valign=Gtk.Align.CENTER)
    btn.set_level(Gtk.FontLevel.FONT)
    btn.set_font_desc(Pango.FontDescription.from_string(cfg.get(key)))
    if monospace:                     # offer only monospaced families
        filt = Gtk.CustomFilter.new(lambda obj: not hasattr(obj, "is_monospace") or obj.is_monospace()
                                    if isinstance(obj, Pango.FontFamily) else True)
        dialog.set_filter(filt)

    def changed(b, _p):
        desc = b.get_font_desc()
        if desc is not None:
            cfg.set(key, desc.to_string())
            apply()
    btn.connect("notify::font-desc", changed)
    row.add_suffix(btn)
    group.add(row)
    return row


def preferences(win) -> None:
    cfg = win.config
    apply = win.apply_prefs
    dlg = Adw.PreferencesDialog()
    dlg.set_search_enabled(True)

    # General ------------------------------------------------------------------
    page = Adw.PreferencesPage(title="General", icon_name="emblem-system-symbolic")
    g = Adw.PreferencesGroup(title="Appearance")
    _combo(g, cfg, "density", "Layout Density",
           "Compact sizes header bars, buttons, rows and tabs closer to VS Code or Xcode",
           [("compact", "Compact"), ("standard", "Standard (Adwaita)")], apply)
    _combo(g, cfg, "color_scheme", "Style", None,
           [("system", "Follow System"), ("light", "Light"), ("dark", "Dark")], apply)
    schemes = [(sid, GtkSource.StyleSchemeManager.get_default().get_scheme(sid).get_name())
               for sid in GtkSource.StyleSchemeManager.get_default().get_scheme_ids() or []]
    _combo(g, cfg, "style_scheme_light", "Light Syntax Theme", None, schemes, apply)
    _combo(g, cfg, "style_scheme_dark", "Dark Syntax Theme", None, schemes, apply)
    page.add(g)
    g = Adw.PreferencesGroup(title="Startup")
    _switch(g, cfg, "reopen_workspaces", "Reopen Folders",
            "Open the folders and files that were open when the app last closed", lambda: None)
    page.add(g)
    dlg.add(page)

    # Editor ---------------------------------------------------------------------
    page = Adw.PreferencesPage(title="Editor", icon_name="text-x-generic-symbolic")
    g = Adw.PreferencesGroup(title="Font")
    _font(g, cfg, "editor_font", "Editor Font", "Ctrl++ and Ctrl+− zoom from this size", apply)
    _spin(g, cfg, "line_height", "Line Height",
          "Percent of the font size (150 for 1.5); 0 uses the font's own spacing", 0, 300, apply, step=5)
    page.add(g)
    g = Adw.PreferencesGroup(title="Typing")
    _switch(g, cfg, "surround_selection", "Wrap Selections",
            "Typing a bracket or quote over a selection wraps it, as do * _ ` and ~ in Markdown", apply)
    page.add(g)
    g = Adw.PreferencesGroup(title="Indentation")
    _spin(g, cfg, "tab_width", "Tab Width", None, 1, 16, apply)
    _switch(g, cfg, "insert_spaces", "Insert Spaces", "Indent with spaces instead of tabs", apply)
    _switch(g, cfg, "detect_indentation", "Detect Indentation",
            "Follow the indentation a file already uses", apply)
    page.add(g)
    g = Adw.PreferencesGroup(title="Display")
    _switch(g, cfg, "show_line_numbers", "Line Numbers", None, apply)
    _switch(g, cfg, "highlight_current_line", "Highlight Current Line", None, apply)
    _switch(g, cfg, "show_minimap", "Minimap", None, apply)
    _switch(g, cfg, "word_wrap", "Word Wrap", None, apply)
    _switch(g, cfg, "draw_whitespace", "Render Whitespace", "Show spaces and tabs", apply)
    _switch(g, cfg, "show_right_margin", "Ruler", None, apply)
    _spin(g, cfg, "right_margin", "Ruler Column", None, 20, 400, apply)
    page.add(g)
    g = Adw.PreferencesGroup(title="Saving")
    _switch(g, cfg, "trim_trailing_whitespace", "Trim Trailing Whitespace", "When saving", apply)
    _switch(g, cfg, "insert_final_newline", "Insert Final Newline",
            "When saving a file that doesn't end with one; otherwise files keep their ending as it is", apply)
    _combo(g, cfg, "auto_save", "Auto Save", None,
           [("off", "Off"), ("focus", "When the Window Loses Focus")], apply)
    page.add(g)
    dlg.add(page)

    # Markdown ---------------------------------------------------------------------
    page = Adw.PreferencesPage(title="Markdown", icon_name="cz-markdown-preview-symbolic")
    g = Adw.PreferencesGroup(title="Preview")
    font_row = None

    def follow_changed():
        font_row.set_sensitive(not cfg.get("markdown_font_follows_system"))
        apply()
    _switch(g, cfg, "markdown_font_follows_system", "Use the System Font", None, follow_changed)
    font_row = _font(g, cfg, "markdown_font", "Preview Font", "Headings and code scale from its size", apply,
                     monospace=False)
    font_row.set_sensitive(not cfg.get("markdown_font_follows_system"))
    _spin(g, cfg, "markdown_line_height", "Line Spacing",
          "Percent of the font size (160 for 1.6, as VS Code's preview); 0 uses the font's own spacing",
          0, 300, apply, step=5)
    page.add(g)
    dlg.add(page)

    # Files ----------------------------------------------------------------------
    page = Adw.PreferencesPage(title="Files", icon_name="folder-symbolic")
    g = Adw.PreferencesGroup(title="Explorer",
                             description="Patterns use .gitignore syntax, separated by commas.")
    _switch(g, cfg, "show_hidden_files", "Show Hidden Files", "Names starting with a dot", apply)
    _entry(g, cfg, "explorer_exclude", "Exclude from Explorer, Search and Go to File", apply)
    page.add(g)
    g = Adw.PreferencesGroup(title="Search and Go to File")
    _entry(g, cfg, "search_exclude", "Also Exclude from Search", apply)
    _switch(g, cfg, "use_gitignore", "Use .gitignore Files",
            "Leave out what Git ignores (the explorer still shows it)", apply)
    page.add(g)
    dlg.add(page)

    # Git ------------------------------------------------------------------------
    page = Adw.PreferencesPage(title="Git", icon_name="cz-scm-symbolic")
    g = Adw.PreferencesGroup(title="Git", description="Source Control commits, stages and shows history "
                                                      "locally. It never fetches, pulls or pushes.")
    _combo(g, cfg, "git_location", "Run Git", "Only matters in the Flatpak. The host's git can sign commits "
                                              "and run hooks that need your own tools.",
           [("bundled", "Bundled with the App (in the sandbox)"), ("host", "On This Computer (outside the sandbox)")],
           apply)
    page.add(g)
    dlg.add(page)

    # Terminal -------------------------------------------------------------------
    page = Adw.PreferencesPage(title="Terminal", icon_name="cz-terminal-symbolic")
    g = Adw.PreferencesGroup(title="Shell")
    _combo(g, cfg, "terminal_location", "Run Shell", "Only matters in the Flatpak",
           [("host", "On This Computer (outside the sandbox)"), ("sandbox", "In the Flatpak Sandbox")],
           lambda: None)
    _entry(g, cfg, "terminal_shell", "Custom Shell Command (empty: your login shell)", lambda: None)
    page.add(g)
    g = Adw.PreferencesGroup(title="Font")
    _switch(g, cfg, "terminal_font_follows_editor", "Use the Editor Font", None, apply)
    _font(g, cfg, "terminal_font", "Terminal Font", None, apply)
    page.add(g)
    dlg.add(page)

    dlg.present(win)
