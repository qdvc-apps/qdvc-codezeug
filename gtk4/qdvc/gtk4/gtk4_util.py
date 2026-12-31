"""Shared GTK helpers: one-shot main-loop callbacks, small widget
factories, icons, and the stylesheets (the compact density lives here)."""

from __future__ import annotations

import os

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


# ---------------------------------------------------------------------------
# Main-loop callbacks. GLib re-runs an idle or timeout callback for as long as
# it returns a truthy value, so a method passed straight to idle_add that
# happens to return True (grab_focus does) spins a core forever (Cursed
# Knowledge, "GLib.idle_add(widget.grab_focus) spins a CPU core forever").
# Everything in the app goes through these wrappers, which always return False.

def idle_once(fn, *args) -> int:
    def run():
        fn(*args)
        return False
    return GLib.idle_add(run)


def timeout_once(ms: int, fn, *args) -> int:
    def run():
        fn(*args)
        return False
    return GLib.timeout_add(ms, run)


class Debouncer:
    """Runs the latest scheduled call once, ``ms`` after the last request."""

    def __init__(self, ms: int, fn):
        self.ms = ms
        self.fn = fn
        self._source = 0
        self._args = ()

    def __call__(self, *args):
        self._args = args
        if self._source:
            GLib.source_remove(self._source)
        self._source = GLib.timeout_add(self.ms, self._fire)

    def _fire(self):
        self._source = 0
        self.fn(*self._args)
        return False

    def cancel(self):
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0


# ---------------------------------------------------------------------------
# Widgets

def esc(text) -> str:
    return GLib.markup_escape_text(str(text or ""))


def label(text: str = "", *classes: str, xalign: float = 0.0, ellipsize: bool = False,
          markup: bool = False, **kw) -> Gtk.Label:
    lab = Gtk.Label(xalign=xalign, **kw)
    if markup:
        lab.set_markup(text)
    else:
        lab.set_text(text)
    if ellipsize:
        lab.set_ellipsize(Pango.EllipsizeMode.END)
    for c in classes:
        lab.add_css_class(c)
    return lab


def icon_button(icon: str, tooltip: str = "", action: str | None = None, on_click=None,
                *classes: str, toggle: bool = False) -> Gtk.Button:
    btn = Gtk.ToggleButton() if toggle else Gtk.Button()
    btn.set_icon_name(icon)
    btn.add_css_class("flat")
    for c in classes:
        btn.add_css_class(c)
    if tooltip:
        btn.set_tooltip_text(tooltip)
    if action:
        btn.set_action_name(action)
    if on_click:
        btn.connect("toggled" if toggle else "clicked", lambda *_a: on_click())
    btn.set_focus_on_click(False)
    return btn


def hbox(spacing: int = 0, *classes: str, **kw) -> Gtk.Box:
    b = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=spacing, **kw)
    for c in classes:
        b.add_css_class(c)
    return b


def vbox(spacing: int = 0, *classes: str, **kw) -> Gtk.Box:
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, **kw)
    for c in classes:
        b.add_css_class(c)
    return b


def clear_box(box: Gtk.Box) -> None:
    child = box.get_first_child()
    while child is not None:
        nxt = child.get_next_sibling()
        box.remove(child)
        child = nxt


def file_icon_name(path: str, is_dir: bool = False, expanded: bool = False) -> str:
    if is_dir:
        return "folder-open-symbolic" if expanded else "folder-symbolic"
    ctype, _uncertain = Gio.content_type_guess(os.path.basename(path), None)
    icon = Gio.content_type_get_symbolic_icon(ctype) if ctype else None
    theme = _theme()
    if isinstance(icon, Gio.ThemedIcon) and theme is not None:
        for name in icon.get_names():
            if theme.has_icon(name):
                return name
    return "text-x-generic-symbolic"


def _theme():
    display = Gdk.Display.get_default()
    return Gtk.IconTheme.get_for_display(display) if display else None


def install_icons() -> None:
    """Make the app's own symbolic icons findable when running from a
    checkout (the Flatpak installs them into hicolor)."""
    theme = _theme()
    path = os.path.join(ROOT, "data", "icons")
    if theme is not None and os.path.isdir(path):
        theme.add_search_path(path)


def copy_text(widget: Gtk.Widget, text: str) -> None:
    widget.get_clipboard().set(text)


def set_cursor_pointer(widget: Gtk.Widget) -> None:
    widget.set_cursor(Gdk.Cursor.new_from_name("pointer", None))


# ---------------------------------------------------------------------------
# Stylesheets. BASE_CSS styles the app's own widgets at any density. The
# density sheets set their sizes and, for "compact", tighten libadwaita's
# stock widgets (header bars, buttons, entries, menus, rows) towards the
# density of VS Code, Nova and Xcode. The selectors were read from
# libadwaita 1.5's own stylesheet; only sizes are changed, never colours.

BASE_CSS = """
.cz-titlebar { background-color: @headerbar_bg_color; color: @headerbar_fg_color;
               box-shadow: inset 0 -1px @headerbar_shade_color; padding: 0 4px; }
.cz-titlebar:backdrop { background-color: @headerbar_backdrop_color; }
.cz-titlebar .cz-window-title { opacity: 0.6; font-size: 0.9em; margin: 0 12px; }
.cz-titlebar windowcontrols.empty { margin: 0; }

.cz-activitybar { background-color: @headerbar_bg_color; box-shadow: inset -1px 0 alpha(currentColor, 0.10); }
.cz-activitybar button { border-radius: 0; margin: 0; padding: 0; opacity: 0.55; box-shadow: none; }
.cz-activitybar button:hover { opacity: 0.85; background: none; }
.cz-activitybar button:checked { opacity: 1; background: none; box-shadow: inset 2px 0 @accent_color; }
/* 32px icons, twice GTK's 16; the symbolic SVGs scale. */
.cz-activitybar button { -gtk-icon-size: 32px; }
.cz-activitybar .cz-badge { margin: 0 6px 6px 0; }

.cz-sidebar { background-color: @sidebar_bg_color; color: @sidebar_fg_color; }
.cz-section-header { font-weight: bold; font-size: 0.78em; letter-spacing: 0.04em; }
.cz-section-header > label { opacity: 0.75; }
.cz-section-header button { opacity: 0.7; }
.cz-section-header button:hover { opacity: 1; }

listview.cz-tree, listview.cz-results { background: transparent; }
listview.cz-tree > row, listview.cz-results > row { border-radius: 0; }
listview.cz-tree > row:selected, listview.cz-results > row:selected { background-color: alpha(@accent_bg_color, 0.22); }
listview.cz-tree:focus-within > row:selected, listview.cz-results:focus-within > row:selected { background-color: alpha(@accent_bg_color, 0.35); }
.cz-tree treeexpander, .cz-results treeexpander { border-spacing: 2px; }
.cz-tree image, .cz-results image { opacity: 0.8; }

.cz-tabstrip { background-color: alpha(currentColor, 0.035); box-shadow: inset 0 -1px alpha(currentColor, 0.10); }
.cz-tab { border-right: 1px solid alpha(currentColor, 0.08); }
.cz-tab:hover { background-color: alpha(currentColor, 0.04); }
.cz-tab.active { background-color: @view_bg_color; }
.cz-group.focused .cz-tab.active { box-shadow: inset 0 2px @accent_color; }
.cz-tab.preview .cz-tab-title { font-style: italic; }
.cz-tab .cz-tab-desc { opacity: 0.55; font-size: 0.9em; }
.cz-tab button { padding: 0; margin: 0; min-width: 18px; min-height: 18px; border-radius: 4px; opacity: 0; }
.cz-tab:hover button, .cz-tab.active button, .cz-tab.modified button { opacity: 0.8; }
.cz-tab button:hover { opacity: 1; background-color: alpha(currentColor, 0.12); }
.cz-tab.drop-before { box-shadow: inset 2px 0 @accent_color; }
.cz-group-actions button { padding: 2px; min-width: 22px; min-height: 22px; margin: 0; }

.cz-editor { font-family: monospace; }
.cz-empty-group label.cz-hint { opacity: 0.55; }
.cz-empty-group .cz-hint-key { opacity: 0.55; font-family: monospace; font-size: 0.92em; }

.cz-infobar { background-color: alpha(@warning_bg_color, 0.25); border-bottom: 1px solid alpha(currentColor, 0.1); padding: 2px 8px; }
.cz-infobar button { padding: 1px 8px; min-height: 20px; }

.cz-findbar { background-color: @popover_bg_color; color: @popover_fg_color; border-radius: 0 0 6px 6px;
              box-shadow: 0 1px 4px alpha(black, 0.28); padding: 3px 4px; margin-right: 14px; }
.cz-findbar entry { min-height: 24px; padding-left: 6px; padding-right: 4px; }
.cz-findbar entry.error { color: @error_color; }
.cz-findbar button { min-width: 22px; min-height: 22px; padding: 0 2px; margin: 0; }
.cz-findbar togglebutton:checked, .cz-findbar button:checked { background-color: alpha(@accent_bg_color, 0.35); }
.cz-findbar .cz-count { font-size: 0.85em; opacity: 0.75; min-width: 72px; }
.cz-toggle-label { font-family: monospace; font-size: 0.85em; font-weight: bold; }

.cz-palette { background-color: @popover_bg_color; color: @popover_fg_color; border-radius: 8px;
              box-shadow: 0 0 0 1px alpha(black, 0.12), 0 4px 18px alpha(black, 0.30); padding: 4px; }
.cz-palette entry { min-height: 28px; }
.cz-palette listview { background: transparent; }
.cz-palette listview > row { border-radius: 4px; padding: 2px 8px; min-height: 22px; }
.cz-palette listview > row:selected { background-color: alpha(@accent_bg_color, 0.35); }
.cz-palette .cz-detail { opacity: 0.6; font-size: 0.9em; }
.cz-palette .cz-accel { opacity: 0.6; font-size: 0.85em; }

.cz-statusbar { background-color: @headerbar_bg_color; box-shadow: inset 0 1px alpha(currentColor, 0.10); font-size: 0.85em; }
.cz-statusbar button { border-radius: 0; padding: 0 8px; min-height: 22px; margin: 0; font-weight: normal; }
.cz-statusbar label.cz-status-text { padding: 0 8px; }

.cz-wstab { border-radius: 5px; padding: 0 2px 0 8px; }
.cz-wstab:hover { background-color: alpha(currentColor, 0.06); }
.cz-wstab.active { background-color: alpha(currentColor, 0.12); }
.cz-wstab .cz-wstab-title { font-weight: normal; }
.cz-wstab.active .cz-wstab-title { font-weight: bold; }
.cz-wstab button { padding: 0; min-width: 16px; min-height: 16px; border-radius: 3px; opacity: 0.6; }
.cz-wstab button:hover { opacity: 1; }
.cz-wstab.drop-before { box-shadow: inset 2px 0 @accent_color; }

.cz-panel { box-shadow: inset 0 1px alpha(currentColor, 0.12); }
.cz-panel-header { font-size: 0.85em; }
.cz-panel-header button { padding: 1px 6px; min-height: 20px; margin: 0; }
.cz-panel-header togglebutton { padding: 1px 8px; }
.cz-panel-header .cz-panel-title { font-weight: bold; letter-spacing: 0.04em; opacity: 0.75; padding: 0 8px; }

.cz-search-form entry { min-height: 24px; }
.cz-search-form button { min-width: 20px; min-height: 20px; padding: 0 2px; margin: 0; }
.cz-search-form togglebutton:checked { background-color: alpha(@accent_bg_color, 0.35); }
.cz-search-status { font-size: 0.85em; opacity: 0.7; }
.cz-results .cz-file-dir { opacity: 0.55; font-size: 0.9em; }
.cz-results .cz-count-badge { font-size: 0.8em; padding: 0 5px; border-radius: 8px; background-color: alpha(currentColor, 0.12); }
.cz-results .cz-match { font-family: monospace; font-size: 0.92em; }

.cz-welcome .cz-welcome-title { font-size: 1.6em; font-weight: 300; }
.cz-welcome .cz-welcome-sub { opacity: 0.6; }
.cz-welcome .cz-welcome-heading { font-weight: bold; font-size: 0.8em; letter-spacing: 0.04em; opacity: 0.7; }
.cz-welcome button.cz-link { padding: 2px 4px; min-height: 0; font-weight: normal; }
.cz-welcome button.cz-link label { color: @accent_color; }
.cz-welcome .cz-recent-path { opacity: 0.55; font-size: 0.9em; }

.cz-badge { background-color: @accent_bg_color; color: @accent_fg_color; border-radius: 8px; font-size: 0.66em;
            font-weight: bold; padding: 0 4px; min-width: 9px; margin: 0 5px 6px 0; }
.cz-git-M { color: @warning_color; }
.cz-git-A, .cz-git-U { color: @success_color; }
.cz-git-D { color: @error_color; }
.cz-git-C { color: #c061cb; }
label.cz-git-dir { color: alpha(@warning_color, 0.85); }
.cz-git-letter { font-size: 0.82em; font-weight: bold; }
.cz-git-count { font-size: 0.78em; padding: 0 5px; border-radius: 8px; background-color: alpha(currentColor, 0.12); }
.cz-row-actions button { opacity: 0.75; padding: 0; min-width: 18px; min-height: 18px; margin: 0; }
listview > row .cz-row-actions button:hover { opacity: 1; background-color: alpha(currentColor, 0.12); }
.cz-scm-form { padding: 4px 8px 8px 10px; }
.cz-commit-frame { border-radius: 5px; background-color: @view_bg_color; box-shadow: inset 0 0 0 1px alpha(currentColor, 0.15); }
textview.cz-commit-message, textview.cz-commit-message > text { background: transparent; }
.cz-placeholder { opacity: 0.45; }
.cz-scm-branch { font-size: 0.82em; opacity: 0.65; }
.cz-symbol { font-size: 0.72em; font-weight: bold; font-family: monospace; }
.cz-symbol-class, .cz-symbol-struct, .cz-symbol-interface, .cz-symbol-trait, .cz-symbol-impl,
.cz-symbol-enum, .cz-symbol-type { color: #e66100; }
.cz-symbol-function, .cz-symbol-method { color: #9141ac; }
.cz-symbol-variable, .cz-symbol-constant, .cz-symbol-key, .cz-symbol-field { color: #1c71d8; }
.cz-symbol-heading, .cz-symbol-section, .cz-symbol-selector, .cz-symbol-module { color: #26a269; }
.cz-commit-row { padding: 2px 0; }
.cz-commit-row label { font-size: 0.92em; }
.cz-mini { padding: 0 6px; min-height: 18px; font-size: 0.82em; font-weight: normal; }
.cz-rightbar { box-shadow: inset 1px 0 alpha(currentColor, 0.10); }
.cz-logbar { background-color: alpha(@accent_bg_color, 0.10); border-bottom: 1px solid alpha(currentColor, 0.10);
             padding: 1px 6px; font-size: 0.92em; }
.cz-logbar button { padding: 1px 8px; min-height: 20px; font-weight: normal; }
.cz-logbar-title { font-weight: bold; }
.cz-log-ok label { color: @success_color; }
.cz-log-warn label { color: @warning_color; }
.cz-log-bad label { color: @error_color; }
.cz-sev-error { color: @error_color; }
.cz-sev-warning { color: @warning_color; }
.cz-sev-info { color: @accent_color; }
.cz-issue-list { background: transparent; }
.cz-issue-list > row { padding: 0; border-radius: 4px; }
.cz-hash { font-family: monospace; font-size: 0.9em; opacity: 0.7; }
.cz-section-header-label { font-weight: bold; font-size: 0.75em; letter-spacing: 0.04em; opacity: 0.65; }
.cz-md-table { border: 1px solid alpha(currentColor, 0.18); border-radius: 4px; margin: 4px 0 8px 0; }
.cz-md-cell { padding: 4px 10px; border-right: 1px solid alpha(currentColor, 0.10);
              border-bottom: 1px solid alpha(currentColor, 0.10); }
.cz-md-head { font-weight: bold; background-color: alpha(currentColor, 0.05); }

.cz-shortcuts .cz-shortcut-section { font-weight: bold; font-size: 0.8em; letter-spacing: 0.04em; opacity: 0.7; margin-top: 10px; }
"""

COMPACT_CSS = """
.cz-titlebar { min-height: 34px; }
.cz-titlebar button { min-height: 22px; min-width: 22px; padding: 2px 4px; }
.cz-titlebar button.image-button { padding: 2px; }
headerbar { min-height: 34px; }
headerbar > windowhandle > box { padding: 2px 4px; }
headerbar > windowhandle > box > box.start, headerbar > windowhandle > box > box.end { border-spacing: 2px; }
headerbar .title { font-size: 0.95em; }
headerbar button { min-height: 22px; min-width: 22px; padding: 2px 4px; }
headerbar button.image-button { padding: 2px; }
windowcontrols > button { min-width: 20px; padding: 2px; }
windowcontrols { border-spacing: 2px; }

button { min-height: 20px; padding: 3px 9px; }
button.image-button { min-width: 20px; padding: 3px; }
button.text-button.image-button, button.image-text-button { padding: 3px 8px; }
menubutton > button { min-height: 20px; }
spinbutton, entry { min-height: 26px; padding-left: 7px; padding-right: 7px; }
dropdown > button { padding: 2px 8px; }

popover.menu modelbutton { min-height: 24px; padding: 0 10px; border-radius: 4px; }
popover.menu list > row, popover.menu listview > row { min-height: 24px; padding: 0 10px; border-radius: 4px; }
popover > contents { padding: 4px; }

row > box.header { min-height: 36px; }
row > box.header > box.title { margin-top: 3px; margin-bottom: 3px; }
preferencespage > scrolledwindow > viewport > clamp > box { margin-top: 12px; margin-bottom: 12px; border-spacing: 16px; }
listview > row, list > row { padding: 1px; }

.cz-activitybar button { min-width: 52px; min-height: 48px; }
.cz-section-header { min-height: 24px; padding: 0 2px 0 10px; }
.cz-section-header button { min-width: 20px; min-height: 20px; padding: 1px; }
listview.cz-tree > row { min-height: 21px; padding: 0 4px 0 2px; }
listview.cz-results > row { min-height: 20px; padding: 0 4px 0 2px; }
.cz-tree label, .cz-results label { font-size: 0.92em; }
.cz-tab { min-height: 30px; padding: 0 3px 0 9px; }
.cz-tab label { font-size: 0.92em; }
.cz-wstab { min-height: 24px; }
.cz-wstab label { font-size: 0.92em; }
.cz-panel-header { min-height: 26px; }
.cz-search-form { padding: 2px 8px 6px 10px; }
"""

STANDARD_CSS = """
.cz-titlebar { min-height: 46px; padding: 0 6px; }
.cz-titlebar > box { border-spacing: 6px; }
.cz-activitybar button { min-width: 58px; min-height: 56px; }
.cz-section-header { min-height: 34px; padding: 0 6px 0 12px; }
.cz-section-header button { min-width: 26px; min-height: 26px; }
listview.cz-tree > row { min-height: 30px; padding: 0 6px 0 4px; }
listview.cz-results > row { min-height: 28px; padding: 0 6px 0 4px; }
.cz-tab { min-height: 38px; padding: 0 6px 0 12px; }
.cz-wstab { min-height: 30px; }
.cz-panel-header { min-height: 34px; }
.cz-search-form { padding: 4px 10px 10px 12px; }
"""


def _provider(css: str) -> Gtk.CssProvider:
    p = Gtk.CssProvider()
    if hasattr(p, "load_from_string"):
        p.load_from_string(css)
    else:
        p.load_from_data(css.encode())
    return p


class Styles:
    """The app's CSS providers, one per concern, swapped at run time."""

    def __init__(self):
        self.display = Gdk.Display.get_default()
        self.base = _provider(BASE_CSS)
        self.compact = _provider(COMPACT_CSS)
        self.standard = _provider(STANDARD_CSS)
        self.font = Gtk.CssProvider()
        self.md_font = Gtk.CssProvider()
        self._density = None
        prio = Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        Gtk.StyleContext.add_provider_for_display(self.display, self.base, prio)
        # Above the base sheet and GtkSourceView's own per-widget providers
        # (APPLICATION - 1, the minimap slider's colour), below the user's
        # gtk.css (STYLE_PROVIDER_PRIORITY_USER).
        Gtk.StyleContext.add_provider_for_display(self.display, self.font, prio + 50)
        Gtk.StyleContext.add_provider_for_display(self.display, self.md_font, prio + 50)

    def set_density(self, density: str) -> None:
        if density == self._density:
            return
        prio = Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        for p in (self.compact, self.standard):
            Gtk.StyleContext.remove_provider_for_display(self.display, p)
        Gtk.StyleContext.add_provider_for_display(
            self.display, self.compact if density == "compact" else self.standard, prio)
        self._density = density

    def set_editor_font(self, desc: Pango.FontDescription, line_height: int = 0) -> None:
        """The editor font, and its line height as a percentage of the font
        size (0: the font's own spacing). CSS line-height on the text view
        keeps the line numbers, the current-line highlight and wrapped lines
        in step, which pixels-above/below-lines don't do for wrapped lines."""
        # The minimap's slider is drawn by GtkSourceView's own provider with
        # the style scheme's colour, a heavy block over a short file; this
        # provider sits above it and lightens it.
        lh = f" line-height: {line_height / 100:g};" if line_height else ""
        css = (".cz-editor { " + font_css(desc) + lh + " }\n"
               "textview.GtkSourceMap slider { background-color: alpha(currentColor, 0.07); }\n"
               "textview.GtkSourceMap slider:hover { background-color: alpha(currentColor, 0.12); }\n"
               "textview.GtkSourceMap slider.dragging { background-color: alpha(currentColor, 0.18); }")
        _load(self.font, css)


    def set_markdown_font(self, desc: Pango.FontDescription | None, line_height: int = 0) -> None:
        """The Markdown preview's font (None: the system's, a little larger)
        and line height, as a percentage of the font size (0: the font's own
        spacing). On the text view, so wrapped lines and the tables and
        images in it follow too; headings and code scale from it."""
        font = font_css(desc) if desc is not None else "font-size: 1.05em;"
        lh = f" line-height: {line_height / 100:g};" if line_height else ""
        _load(self.md_font, "textview.cz-md-text { " + font + lh + " }")


def _load(provider: Gtk.CssProvider, css: str) -> None:
    if hasattr(provider, "load_from_string"):
        provider.load_from_string(css)
    else:
        provider.load_from_data(css.encode())


def font_css(desc: Pango.FontDescription) -> str:
    parts = []
    fam = desc.get_family()
    if fam:
        parts.append(f'font-family: "{fam}";')
    size = desc.get_size()
    if size > 0:
        pts = size / Pango.SCALE
        parts.append(f"font-size: {pts:g}{'px' if desc.get_size_is_absolute() else 'pt'};")
    weight = int(desc.get_weight())
    if weight and weight != 400:
        parts.append(f"font-weight: {weight};")
    style = desc.get_style()
    if style == Pango.Style.ITALIC:
        parts.append("font-style: italic;")
    return " ".join(parts)


def font_with_zoom(font: str, zoom: int) -> Pango.FontDescription:
    desc = Pango.FontDescription.from_string(font or "Monospace 10")
    if desc.get_family() is None:
        desc.set_family("Monospace")
    size = desc.get_size() / Pango.SCALE if desc.get_size() > 0 else 10
    desc.set_size(int(max(6, min(48, size + zoom)) * Pango.SCALE))
    return desc


# ---------------------------------------------------------------------------
# Menus

def popup_menu(widget: Gtk.Widget, model: Gio.MenuModel, x: float | None = None, y: float | None = None) -> Gtk.PopoverMenu:
    """Show ``model`` as a context menu on ``widget`` at (x, y), and
    unparent the popover once it closes."""
    pop = Gtk.PopoverMenu.new_from_model(model)
    pop.set_has_arrow(False)
    pop.set_parent(widget)
    pop.set_halign(Gtk.Align.START)
    if x is not None and y is not None:
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
    pop.connect("closed", lambda p: idle_once(_unparent, p))
    pop.popup()
    return pop


def _unparent(pop: Gtk.Widget) -> None:
    if pop.get_parent() is not None:
        pop.unparent()


def menu(*sections) -> Gio.Menu:
    """A Gio.Menu from sections of (label, detailed action) pairs."""
    m = Gio.Menu()
    for items in sections:
        sec = Gio.Menu()
        for lab, action in items:
            sec.append(lab, action)
        m.append_section(None, sec)
    return m


def action_group(widget: Gtk.Widget, prefix: str, handlers: dict) -> Gio.SimpleActionGroup:
    """Insert a group of parameterless actions named after ``handlers``."""
    group = Gio.SimpleActionGroup()
    for name, fn in handlers.items():
        a = Gio.SimpleAction.new(name, None)
        a.connect("activate", lambda _a, _p, fn=fn: fn())
        group.add_action(a)
    widget.insert_action_group(prefix, group)
    return group
