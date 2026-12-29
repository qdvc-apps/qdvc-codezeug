"""The terminal panel at the foot of a workspace: VTE terminals that start
in the workspace folder.

In the Flatpak a terminal runs the user's login shell on the host through
``flatpak-spawn --host`` by default (Preferences › Terminal), which needs
the ``org.freedesktop.Flatpak`` D-Bus permission in the manifest; that
permission lets the app run any command outside the sandbox. VTE (the
GTK 4 build, typelib Vte-3.91) is built into the Flatpak because the GNOME
runtime doesn't include it; when it is missing (running from a checkout
without gir1.2-vte-3.91) the panel says so instead of failing.
"""

from __future__ import annotations

import os

from gi.repository import Adw, Gdk, GLib, Gtk

from ..platform_utils import in_flatpak, terminal_command, terminal_env
from .gtk4_util import action_group, font_with_zoom, hbox, icon_button, label, menu, popup_menu

try:
    import gi
    gi.require_version("Vte", "3.91")
    from gi.repository import Vte
except (ImportError, ValueError):
    Vte = None

# Palettes in the spirit of GNOME Console (Tango-based), as RGBA strings.
_LIGHT = ("#1e1e1e", "#ffffff",
          ["#241f31", "#c01c28", "#2ec27e", "#f5c211", "#1e78e4", "#9841bb", "#0ab9dc", "#c0bfbc",
           "#5e5c64", "#ed333b", "#57e389", "#f8e45c", "#51a1ff", "#c061cb", "#4fd2fd", "#f6f5f4"])
_DARK = ("#e6e6e6", "#1e1e1e",
         ["#241f31", "#c01c28", "#2ec27e", "#f5c211", "#1e78e4", "#9841bb", "#0ab9dc", "#c0bfbc",
          "#5e5c64", "#ed333b", "#57e389", "#f8e45c", "#51a1ff", "#c061cb", "#4fd2fd", "#f6f5f4"])


def _rgba(s: str) -> Gdk.RGBA:
    c = Gdk.RGBA()
    c.parse(s)
    return c


class TerminalTab:
    def __init__(self, panel: "TerminalPanel", cwd: str, number: int):
        self.panel = panel
        self.number = number
        self.title = os.path.basename(cwd.rstrip(os.sep)) or cwd
        self.pid = -1
        self.term = Vte.Terminal()
        self.term.set_scrollback_lines(10000)
        self.term.set_cursor_blink_mode(Vte.CursorBlinkMode.SYSTEM)
        self.term.set_mouse_autohide(True)
        self.term.set_hexpand(True)
        self.term.set_vexpand(True)
        self.term.connect("child-exited", lambda *_a: panel.remove(self))
        if hasattr(self.term, "connect"):
            try:
                self.term.connect("window-title-changed", lambda *_a: self._title_changed())
            except TypeError:
                pass
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.term.add_controller(keys)
        click = Gtk.GestureClick(button=3)
        click.connect("pressed", self._on_menu)
        self.term.add_controller(click)
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_a: panel.window.set_terminal_focus(True))
        focus.connect("leave", lambda *_a: panel.window.set_terminal_focus(False))
        self.term.add_controller(focus)
        action_group(self.term, "term", {
            "copy": self.copy, "paste": self.paste, "select-all": lambda: self.term.select_all(),
            "clear": lambda: self.term.reset(True, True), "kill": lambda: panel.kill(self),
        })
        self.widget = Gtk.ScrolledWindow(child=self.term)
        self.widget.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.button = Gtk.ToggleButton(label=f"{number}: {self.title}")
        self.button.add_css_class("flat")
        self.button.set_focus_on_click(False)
        self.button.connect("clicked", lambda *_a: panel.show(self))
        self.apply_prefs()
        self._spawn(cwd)

    def _spawn(self, cwd: str) -> None:
        cfg = self.panel.window.config
        argv = terminal_command(cwd, cfg.get("terminal_location"), cfg.get("terminal_shell") or "")
        self.term.spawn_async(Vte.PtyFlags.DEFAULT, cwd, argv, terminal_env(), GLib.SpawnFlags.SEARCH_PATH,
                              None, None, -1, None, self._spawned, None)

    def _spawned(self, _term, pid, error, _data=None):
        if error is not None or pid < 0:
            msg = error.message if error is not None else "unknown error"
            hint = ""
            if in_flatpak() and self.panel.window.config.get("terminal_location") == "host":
                hint = (" The Flatpak needs permission to talk to org.freedesktop.Flatpak to run a shell on the "
                        "host; check it in Flatseal, or choose the sandbox shell in Preferences.")
            self.term.feed(f"\r\nCouldn't start the shell: {msg}.{hint}\r\n".encode())
            return
        self.pid = pid

    def apply_prefs(self) -> None:
        win = self.panel.window
        cfg = win.config
        font = cfg.get("editor_font") if cfg.get("terminal_font_follows_editor") else cfg.get("terminal_font")
        self.term.set_font(font_with_zoom(font, cfg.get("zoom") if cfg.get("terminal_font_follows_editor") else 0))
        fg, bg, pal = _DARK if win.is_dark() else _LIGHT
        self.term.set_colors(_rgba(fg), _rgba(bg), [_rgba(c) for c in pal])

    def _title_changed(self) -> None:
        try:
            t = self.term.get_window_title()
        except Exception:
            t = None
        if t:
            self.title = t
            self.button.set_label(f"{self.number}: {t if len(t) <= 28 else t[:27] + '…'}")

    def copy(self) -> None:
        if hasattr(Vte, "Format"):
            self.term.copy_clipboard_format(Vte.Format.TEXT)
        else:
            self.term.copy_clipboard()

    def paste(self) -> None:
        self.term.paste_clipboard()

    def _on_key(self, _ctl, keyval, _code, state):
        mods = state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.ALT_MASK)
        cs = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        if mods == cs and keyval in (Gdk.KEY_C, Gdk.KEY_c):
            self.copy()
            return True
        if mods == cs and keyval in (Gdk.KEY_V, Gdk.KEY_v):
            self.paste()
            return True
        return False

    def _on_menu(self, gesture, _n, x, y):
        popup_menu(self.term, menu([("Copy", "term.copy"), ("Paste", "term.paste"), ("Select All", "term.select-all")],
                                   [("Clear", "term.clear"), ("Kill Terminal", "term.kill")]), x, y)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)


class TerminalPanel(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ws = ws
        self.window = ws.window
        self.add_css_class("cz-panel")
        self.tabs: list[TerminalTab] = []
        self.current: TerminalTab | None = None
        self._counter = 0

        header = hbox(2, "cz-panel-header")
        header.append(label("TERMINAL", "cz-panel-title"))
        self.switcher = hbox(0)
        sw = Gtk.ScrolledWindow(child=self.switcher, hexpand=True)
        sw.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        sw.set_propagate_natural_height(True)
        header.append(sw)
        header.append(icon_button("list-add-symbolic", "New Terminal (Ctrl+Shift+`)",
                                  on_click=lambda: self.new_terminal()))
        header.append(icon_button("user-trash-symbolic", "Kill Terminal",
                                  on_click=lambda: self.kill(self.current) if self.current else None))
        header.append(icon_button("window-close-symbolic", "Hide Panel (Ctrl+J)",
                                  on_click=lambda: self.ws.set_panel_visible(False)))
        self.append(header)
        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.append(self.stack)
        if Vte is None:
            page = Adw.StatusPage(icon_name="cz-terminal-symbolic", title="Terminal Unavailable",
                                  description="VTE for GTK 4 (the Vte 3.91 typelib, package gir1.2-vte-3.91 on "
                                              "Debian and Ubuntu) isn't installed. The Flatpak includes it.")
            page.add_css_class("compact")
            self.stack.add_named(page, "missing")

    @property
    def available(self) -> bool:
        return Vte is not None

    def ensure_terminal(self) -> None:
        if not self.tabs and Vte is not None:
            self.new_terminal()

    def new_terminal(self, cwd: str | None = None) -> None:
        if Vte is None:
            self.ws.set_panel_visible(True)
            return
        cwd = cwd or self.ws.root or os.path.expanduser("~")
        self._counter += 1
        tab = TerminalTab(self, cwd, self._counter)
        self.tabs.append(tab)
        self.switcher.append(tab.button)
        self.stack.add_child(tab.widget)
        self.ws.set_panel_visible(True, focus=False)
        self.show(tab)

    def show(self, tab: TerminalTab) -> None:
        self.current = tab
        for t in self.tabs:
            t.button.set_active(t is tab)
        self.stack.set_visible_child(tab.widget)
        tab.term.grab_focus()

    def focus(self) -> None:
        if self.current is not None:
            self.current.term.grab_focus()

    def remove(self, tab: TerminalTab) -> None:
        if tab not in self.tabs:
            return
        i = self.tabs.index(tab)
        self.tabs.remove(tab)
        self.switcher.remove(tab.button)
        self.stack.remove(tab.widget)
        # A focused widget that is removed doesn't always report losing the
        # focus; put the app's shortcuts back (another terminal taking the
        # focus removes them again).
        self.window.set_terminal_focus(False)
        if self.current is tab:
            self.current = None
            if self.tabs:
                self.show(self.tabs[min(i, len(self.tabs) - 1)])
            else:
                self.ws.set_panel_visible(False)

    def kill(self, tab: TerminalTab) -> None:
        if tab.pid > 0:
            try:
                os.kill(tab.pid, 1)          # SIGHUP, as closing a terminal window does
            except OSError:
                pass
        self.remove(tab)

    def apply_prefs(self) -> None:
        for t in self.tabs:
            t.apply_prefs()

    def close(self) -> None:
        for t in list(self.tabs):
            self.kill(t)
