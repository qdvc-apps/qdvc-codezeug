"""The Adw.Application: accelerators from ui_prefs.COMMANDS, the
stylesheets and icons, the app.* actions, and opening folders and files
given on the command line or by the desktop."""

from __future__ import annotations

import sys

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import APP_ID, APP_NAME, PRGNAME
from .. import ui_prefs as U
from ..config import Config
from .gtk4_preferences import preferences
from .gtk4_shortcuts import shortcuts
from .gtk4_util import Styles, install_icons
from .gtk4_window import ICON_NAME, MainWindow

GLib.set_prgname(PRGNAME)
GLib.set_application_name(APP_NAME)
FALLBACK_ICON = "accessories-text-editor"


class App(Adw.Application):
    def __init__(self, config: Config | None = None):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        self.config = config or Config()
        self.window: MainWindow | None = None
        self.icon_name = ICON_NAME
        self.styles = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        install_icons()
        self.styles = Styles()
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
        if not theme.has_icon(ICON_NAME):
            self.icon_name = FALLBACK_ICON
        Gtk.Window.set_default_icon_name(self.icon_name)
        for name, fn in (("quit", self._quit), ("preferences", lambda: preferences(self._win())),
                         ("shortcuts", lambda: shortcuts(self._win())), ("about", self._about)):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda _a, _p, fn=fn: fn())
            self.add_action(a)
        for c in U.COMMANDS:
            if c.action and c.accels:
                existing = list(self.get_accels_for_action(c.action))
                self.set_accels_for_action(c.action, existing + [a for a in c.accels if a not in existing])

    def _win(self) -> MainWindow:
        if self.window is None:
            self.window = MainWindow(self, self.config, self.styles)
        return self.window

    def do_activate(self):
        first = self.window is None
        win = self._win()
        win.present()
        if first and self.config.get("reopen_workspaces"):
            win.restore_session()

    def do_open(self, files, n, hint):
        first = self.window is None
        win = self._win()
        win.present()
        if first and self.config.get("reopen_workspaces"):
            win.restore_session()
        for f in files:
            if f.get_path():
                win.open_path(f.get_path())

    def _quit(self):
        if self.window is not None:
            self.window.close()
        else:
            self.quit()

    def _about(self):
        # No version or licence until the app needs one (spec §8.1).
        d = Adw.AboutDialog(application_name=APP_NAME, application_icon=self.icon_name, developer_name="QDVC",
                            website="https://github.com/qdvc-apps/qdvc-codezeug",
                            comments="A compact code editor for GNOME: open several folders side by side, "
                                     "edit with syntax highlighting, split editors, find across files and use "
                                     "a terminal, in the spirit of VS Code and Nova.")
        d.present(self._win())


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    argv = [a for a in argv if a != "--gtk4"]
    return App().run(argv)
