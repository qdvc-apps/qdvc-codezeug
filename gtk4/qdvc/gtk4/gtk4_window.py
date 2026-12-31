"""The main window.

Layout, top to bottom: a compact header bar holding the **workspace tabs**
(one per open folder, as Nova shows projects as window tabs) with layout
toggles and the primary menu; then the activity bar (Explorer, Search,
Terminal) beside the active workspace's side bar, editor groups and
terminal panel; then the status bar. With no folder open, a welcome page.
Quick Open and the Command Palette float over the top of the content.
"""

from __future__ import annotations

import os

from gi.repository import Adw, Gio, GLib, Gtk, GtkSource, Pango

from .. import APP_NAME
from ..naming import display_path
from ..session import SessionState
from ..textutil import toggle_block_comment, toggle_line_comment
from . import gtk4_actions as A
from .gtk4_diffview import open_file_changes
from .gtk4_mdpreview import open_preview
from .gtk4_palette import Palette
from .gtk4_statusbar import StatusBar
from .gtk4_util import (Debouncer, action_group, clear_box, esc, font_with_zoom, hbox, icon_button, idle_once,
                        label, menu, popup_menu, vbox)
from .gtk4_workspace import WorkspaceView

ICON_NAME = "qdvc.codezeug.gtk4app"


class WorkspaceTab(Gtk.Box):
    def __init__(self, window: "MainWindow", ws: WorkspaceView):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.window = window
        self.ws = ws
        self.add_css_class("cz-wstab")
        self.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image(icon_name="folder-symbolic" if ws.root else "text-x-generic-symbolic", pixel_size=12)
        self.append(icon)
        self.title = label(ws.name, "cz-wstab-title")
        self.append(self.title)
        close = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER)
        close.add_css_class("flat")
        close.set_focus_on_click(False)
        close.set_tooltip_text("Close Folder (Ctrl+Shift+W)")
        close.connect("clicked", lambda *_a: window.close_workspace(ws))
        self.append(close)
        self.set_tooltip_text(display_path(ws.root) if ws.root else "Files opened without a folder")
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._pressed)
        self.add_controller(click)
        action_group(self, "wstab", {
            "close": lambda: window.close_workspace(ws),
            "close-others": lambda: window.close_other_workspaces(ws),
            "reveal": lambda: window.reveal_in_files(ws.root) if ws.root else None,
            "copy-path": lambda: window.copy_path(ws.root) if ws.root else None,
            "terminal": lambda: (window.switch_workspace(ws), ws.panel.new_terminal()),
        })

    def _pressed(self, gesture, _n, x, y):
        b = gesture.get_current_button()
        if b == 1:
            self.window.switch_workspace(self.ws)
        elif b == 2:
            self.window.close_workspace(self.ws)
        elif b == 3:
            popup_menu(self, menu([("Close Folder", "wstab.close"), ("Close Other Folders", "wstab.close-others")],
                                  [("Reveal in Files", "wstab.reveal"), ("Copy Path", "wstab.copy-path"),
                                   ("New Terminal Here", "wstab.terminal")]), x, y)
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def set_active(self, on: bool) -> None:
        (self.add_css_class if on else self.remove_css_class)("active")


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app, config, styles):
        super().__init__(application=app)
        self.config = config
        self.styles = styles
        self.set_title(APP_NAME)
        self.set_icon_name(app.icon_name if hasattr(app, "icon_name") else ICON_NAME)
        self.set_default_size(config.int_in("window_width", 600, 8000), config.int_in("window_height", 400, 8000))
        if config.get("window_maximized"):
            self.maximize()
        self.workspaces: list[WorkspaceView] = []
        self.current: WorkspaceView | None = None
        self.views: dict[str, object] = {}
        self.editor_focused = False
        self.terminal_focused = False
        self._syncing = False
        self._closing = False
        self._pending_config: dict = {}
        self._config_flush = Debouncer(600, self._flush_config)

        # Title bar ---------------------------------------------------------
        # A Gtk.WindowHandle laid out by hand rather than an Adw.HeaderBar:
        # the header bar keeps its title area centred, which squeezes the
        # workspace tabs into the middle of the bar; here they start at the
        # left and take all the width that is free, as tabs do in Nova.
        bar = hbox(2, "cz-titlebar")
        bar.append(Gtk.WindowControls(side=Gtk.PackType.START))
        quick = icon_button("system-search-symbolic", "Go to File (Ctrl+P)", "win.quick-open")
        quick.set_valign(Gtk.Align.CENTER)
        bar.append(quick)
        self.ws_box = hbox(2)
        self.ws_scroll = Gtk.ScrolledWindow(child=self.ws_box)
        self.ws_scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self.ws_scroll.set_propagate_natural_height(True)
        self.ws_scroll.set_propagate_natural_width(True)
        self.ws_scroll.set_valign(Gtk.Align.CENTER)
        bar.append(self.ws_scroll)
        add = icon_button("list-add-symbolic", "Open Folder (Ctrl+Shift+O)", "win.open-folder")
        add.set_valign(Gtk.Align.CENTER)
        bar.append(add)
        self.window_title = label("", "cz-window-title", ellipsize=True, xalign=0.5, hexpand=True)
        bar.append(self.window_title)
        self.sidebar_toggle = icon_button("sidebar-show-symbolic", "Toggle Side Bar (Ctrl+B)", "win.toggle-sidebar")
        self.panel_toggle = icon_button("cz-panel-bottom-symbolic", "Toggle Panel (Ctrl+J)", "win.toggle-panel")
        self.rightbar_toggle = icon_button("sidebar-show-right-symbolic",
                                           "Toggle Secondary Side Bar: Outline and Git History (Ctrl+Alt+B)",
                                           "win.toggle-rightbar")
        self.menu_button = Gtk.MenuButton(icon_name="open-menu-symbolic", primary=True)
        self.menu_button.add_css_class("flat")
        self.menu_button.set_tooltip_text("Main Menu")
        self.menu_button.set_menu_model(self._primary_menu())
        for w in (self.sidebar_toggle, self.panel_toggle, self.rightbar_toggle, self.menu_button):
            w.set_valign(Gtk.Align.CENTER)
            bar.append(w)
        bar.append(Gtk.WindowControls(side=Gtk.PackType.END))
        self.header = Gtk.WindowHandle(child=bar)

        # Activity bar ------------------------------------------------------
        self.activity = vbox(0, "cz-activitybar")
        self.act_explorer = icon_button("cz-files-symbolic", "Explorer (Ctrl+Shift+E)",
                                        on_click=lambda: self._activity("explorer"), toggle=True)
        self.act_search = icon_button("system-search-symbolic", "Search (Ctrl+Shift+F)",
                                      on_click=lambda: self._activity("search"), toggle=True)
        self.act_scm = icon_button("cz-scm-symbolic", "Source Control (Ctrl+Shift+G)",
                                   on_click=lambda: self._activity("scm"), toggle=True)
        self.scm_badge = label("", "cz-badge", xalign=0.5)
        self.scm_badge.set_halign(Gtk.Align.END)
        self.scm_badge.set_valign(Gtk.Align.END)
        self.scm_badge.set_can_target(False)
        self.scm_badge.set_visible(False)
        scm_overlay = Gtk.Overlay(child=self.act_scm)
        scm_overlay.add_overlay(self.scm_badge)
        self.act_terminal = icon_button("cz-terminal-symbolic", "Terminal (Ctrl+`)",
                                        on_click=lambda: self._activity("terminal"), toggle=True)
        for b in (self.act_explorer, self.act_search, scm_overlay):
            self.activity.append(b)
        self.activity.append(Gtk.Box(vexpand=True))
        self.activity.append(self.act_terminal)
        gear = Gtk.MenuButton(icon_name="emblem-system-symbolic")
        gear.add_css_class("flat")
        gear.set_tooltip_text("Manage")
        gear.set_direction(Gtk.ArrowType.RIGHT)
        gear.set_menu_model(menu([("Command Palette…", "win.command-palette")],
                                 [("Preferences", "app.preferences"), ("Keyboard Shortcuts", "app.shortcuts")],
                                 [("Toggle Compact Layout", "win.toggle-density")]))
        self.activity.append(gear)

        # Content -----------------------------------------------------------
        self.stack = Gtk.Stack(hexpand=True, vexpand=True, transition_type=Gtk.StackTransitionType.NONE)
        self.welcome = self._build_welcome()
        self.stack.add_named(self.welcome, "__welcome__")
        body = hbox(0)
        body.append(self.activity)
        body.append(self.stack)
        self.palette = Palette(self)
        overlay = Gtk.Overlay(child=body)
        overlay.add_overlay(self.palette)
        self.toasts = Adw.ToastOverlay(child=overlay)
        self.statusbar = StatusBar(self)
        tv = Adw.ToolbarView()
        tv.add_top_bar(self.header)
        tv.set_content(self.toasts)
        tv.add_bottom_bar(self.statusbar)
        self.set_content(tv)

        self.actions = A.install(self)
        self.connect("close-request", self._on_close_request)
        self.connect("notify::is-active", lambda *_a: self._on_active_changed())
        self.style_manager = Adw.StyleManager.get_default()
        self.style_manager.connect("notify::dark", lambda *_a: self._restyle())
        self.apply_prefs()
        self._show_welcome()

    # ------------------------------------------------------------------ building

    def _primary_menu(self) -> Gio.Menu:
        return menu(
            [("New File", "win.new-file"), ("New AI Assistance Log…", "win.new-ai-log"),
             ("Open File…", "win.open-file"), ("Open Folder…", "win.open-folder")],
            [("Save", "win.save"), ("Save As…", "win.save-as"), ("Save All", "win.save-all")],
            [("Go to File…", "win.quick-open"), ("Show All Commands", "win.command-palette"),
             ("Find in Files", "win.find-in-files")],
            [("Show Source Control", "win.show-scm"), ("Toggle Secondary Side Bar", "win.toggle-rightbar"),
             ("Markdown: Open Preview to the Side", "win.markdown-preview-side")],
            [("Split Editor Right", "win.split-editor"), ("Toggle Word Wrap", "win.toggle-word-wrap"),
             ("Toggle Minimap", "win.toggle-minimap"), ("Toggle Compact Layout", "win.toggle-density")],
            [("Close Editor", "win.close-tab"), ("Close Folder", "win.close-workspace")],
            [("Preferences", "app.preferences"), ("Keyboard Shortcuts", "app.shortcuts"),
             ("About QDVC Codezeug", "app.about")],
        )

    def _build_welcome(self) -> Gtk.Widget:
        outer = Gtk.ScrolledWindow()
        box = vbox(18, "cz-welcome", halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        box.set_margin_top(32)
        box.set_margin_bottom(32)
        head = vbox(2)
        head.append(label(APP_NAME, "cz-welcome-title"))
        head.append(label("Open one or more folders. Each opens in its own tab.", "cz-welcome-sub"))
        box.append(head)
        cols = hbox(48)
        start = vbox(4)
        start.append(label("START", "cz-welcome-heading"))
        for text, action, icon in (("New File", "win.new-file", "document-new-symbolic"),
                                   ("Open File…", "win.open-file", "document-open-symbolic"),
                                   ("Open Folder…", "win.open-folder", "folder-open-symbolic")):
            start.append(self._link(text, action, icon))
        start.append(label("HELP", "cz-welcome-heading", margin_top=12))
        start.append(self._link("Show All Commands", "win.command-palette", "system-search-symbolic"))
        start.append(self._link("Keyboard Shortcuts", "app.shortcuts", "input-keyboard-symbolic"))
        start.append(self._link("Preferences", "app.preferences", "emblem-system-symbolic"))
        cols.append(start)
        recent = vbox(4)
        recent.append(label("RECENT", "cz-welcome-heading"))
        self.recent_box = vbox(2)
        recent.append(self.recent_box)
        cols.append(recent)
        box.append(cols)
        outer.set_child(box)
        return outer

    def _link(self, text: str, action: str | None, icon: str | None = None, on_click=None) -> Gtk.Button:
        b = Gtk.Button()
        b.add_css_class("flat")
        b.add_css_class("cz-link")
        b.set_halign(Gtk.Align.START)
        box = hbox(6)
        if icon:
            box.append(Gtk.Image(icon_name=icon, pixel_size=14))
        box.append(Gtk.Label(label=text, xalign=0))
        b.set_child(box)
        if action:
            b.set_action_name(action)
        if on_click:
            b.connect("clicked", lambda *_a: on_click())
        return b

    def _fill_recent(self) -> None:
        clear_box(self.recent_box)
        recent = [p for p in self.config.recent if os.path.isdir(p)]
        if not recent:
            self.recent_box.append(label("No recent folders", "dim-label"))
            return
        for p in recent[:10]:
            row = hbox(8)
            row.append(self._link(os.path.basename(p.rstrip(os.sep)) or p, None, None,
                                  on_click=lambda p=p: self.open_folder(p)))
            row.append(label(display_path(os.path.dirname(p)), "cz-recent-path", ellipsize=True))
            self.recent_box.append(row)
        clear = self._link("Clear Recent", None, None, on_click=lambda: (self.config.clear_recent(),
                                                                          self._fill_recent()))
        clear.set_margin_top(6)
        self.recent_box.append(clear)

    def _show_welcome(self) -> None:
        self._fill_recent()
        self.stack.set_visible_child_name("__welcome__")
        self.activity.set_visible(False)
        self.on_active_changed(None)

    # ------------------------------------------------------------------ preferences and styling

    def apply_prefs(self) -> None:
        cfg = self.config
        self.styles.set_density(cfg.get("density"))
        self.styles.set_editor_font(font_with_zoom(cfg.get("editor_font"), cfg.get("zoom")),
                                    cfg.int_in("line_height", 0, 300))
        md_font = None if cfg.get("markdown_font_follows_system") else \
            Pango.FontDescription.from_string(cfg.get("markdown_font") or "Sans 11")
        self.styles.set_markdown_font(md_font, cfg.int_in("markdown_line_height", 0, 300))
        scheme = {"light": Adw.ColorScheme.FORCE_LIGHT, "dark": Adw.ColorScheme.FORCE_DARK}.get(
            cfg.get("color_scheme"), Adw.ColorScheme.DEFAULT)
        self.style_manager.set_color_scheme(scheme)
        for ws in self.workspaces:
            ws.apply_prefs()
        self._restyle()

    def is_dark(self) -> bool:
        return self.style_manager.get_dark()

    def style_buffer(self, buffer: GtkSource.Buffer) -> None:
        mgr = GtkSource.StyleSchemeManager.get_default()
        dark = self.is_dark()
        want = self.config.get("style_scheme_dark" if dark else "style_scheme_light")
        scheme = mgr.get_scheme(want) or mgr.get_scheme("Adwaita-dark" if dark else "Adwaita") \
            or mgr.get_scheme("classic-dark" if dark else "classic")
        if scheme is not None:
            buffer.set_style_scheme(scheme)

    def _restyle(self) -> None:
        for ws in self.workspaces:
            for d in ws.all_docs():
                self.style_buffer(d.buffer)
            ws.panel.apply_prefs()

    def config_later(self, key: str, value) -> None:
        self._pending_config[key] = value
        self._config_flush()

    def _flush_config(self) -> None:
        pending, self._pending_config = self._pending_config, {}
        for k, v in pending.items():
            self.config.set(k, v)

    # ------------------------------------------------------------------ views registry

    def register_view(self, view) -> None:
        self.views[view.key] = view
        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_a: self._set_editor_focus(True))
        focus.connect("leave", lambda *_a: self._set_editor_focus(False))
        view.view.add_controller(focus)

    def unregister_view(self, view) -> None:
        self.views.pop(view.key, None)

    def view_by_key(self, key: str):
        return self.views.get(key)

    def _set_editor_focus(self, on: bool) -> None:
        if self.editor_focused != on:
            self.editor_focused = on
            A.update(self, self.actions)

    def set_terminal_focus(self, on: bool) -> None:
        if self.terminal_focused != on:
            self.terminal_focused = on
            app = self.get_application()
            if app is not None:
                A.set_terminal_keys(app, on)

    # ------------------------------------------------------------------ active things

    def active_workspace(self) -> WorkspaceView | None:
        return self.current

    def active_view(self):
        """The active tab if it is a text editor (what editing commands act on)."""
        v = self.active_tab()
        return v if v is not None and v.is_editor else None

    def active_tab(self):
        """The active tab, whatever it shows (an editor, a preview, a diff)."""
        return self.current.area.active_view() if self.current is not None else None

    def on_active_changed(self, ws) -> None:
        if ws is not None and ws is not self.current:
            return
        view = self.active_view()
        tab = self.active_tab()
        self.statusbar.update()
        A.update(self, self.actions)
        self._sync_doc_actions(view)
        title = APP_NAME
        if self.current is not None:
            title = f"{self.current.name} — {APP_NAME}"
            if tab is not None:
                title = f"{'● ' if tab.is_dirty() else ''}{tab.tab_title()} — {title}"
        self.set_title(title)
        self.window_title.set_text(tab.tab_title() if tab is not None else "")
        self.window_title.set_tooltip_text(tab.path if tab is not None and tab.path else None)
        for ws in ([self.current] if self.current is not None else []):
            ws.active_changed()

    def on_doc_state(self, view) -> None:
        if view is self.active_tab():
            self.on_active_changed(self.current)

    def update_status(self) -> None:
        self.statusbar.update()

    def _sync_doc_actions(self, view) -> None:
        if view is None:
            return
        doc = view.doc
        self.actions["indent-style"].set_state(GLib.Variant("s", "spaces" if doc.use_spaces else "tabs"))
        self.actions["tab-width"].set_state(GLib.Variant("s", str(doc.indent_width)))
        self.actions["newline"].set_state(GLib.Variant("s", doc.newline))

    def lookup_action_enabled(self, name: str) -> bool:
        if name.startswith("app."):
            app = self.get_application()
            a = app.lookup_action(name[4:]) if app else None
            return a is not None and a.get_enabled()
        return A.available(self, name[4:] if name.startswith("win.") else name, palette=True)

    def run_action(self, name: str) -> None:
        A.call(self, name)

    # ------------------------------------------------------------------ workspaces

    def _add_workspace(self, root: str | None) -> WorkspaceView:
        ws = WorkspaceView(self, root)
        self.workspaces.append(ws)
        self.stack.add_child(ws)
        tab = WorkspaceTab(self, ws)
        ws.tab = tab
        self.ws_box.append(tab)
        ws.git.connect("changed", lambda *_a: self._on_git_changed(ws))
        return ws

    def _on_git_changed(self, ws) -> None:
        if ws is not self.current:
            return
        self._update_scm_badge()
        self.statusbar.update()
        A.update(self, self.actions)

    def _update_scm_badge(self) -> None:
        ws = self.current
        st = ws.git.status if ws is not None else None
        n = st.count if st is not None else 0
        self.scm_badge.set_text(str(n) if n < 1000 else "999+")
        self.scm_badge.set_visible(n > 0)

    def find_workspace(self, root: str | None) -> WorkspaceView | None:
        for ws in self.workspaces:
            if (ws.root is None and root is None) or (ws.root and root and os.path.abspath(root) == ws.root):
                return ws
        return None

    def open_folder(self, path: str, state=None, activate: bool = True) -> WorkspaceView | None:
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            self.toast(f"“{display_path(path)}” isn't a folder.")
            self.config.remove_recent(path)
            return None
        ws = self.find_workspace(path)
        if ws is None:
            ws = self._add_workspace(path)
            if state is not None:
                ws.restore(state)
            self.config.add_recent(path)
        if activate:
            self.switch_workspace(ws)
        self.save_session()
        return ws

    def open_path(self, path: str) -> None:
        """Open a folder as a workspace, or a file in the workspace that
        contains it (else the current one, else a workspace with no folder)."""
        path = os.path.abspath(path)
        if os.path.isdir(path):
            self.open_folder(path)
            return
        ws = None
        for w in self.workspaces:
            if w.root and path.startswith(w.root + os.sep):
                ws = w
                break
        if ws is None:
            ws = self.current or self.find_workspace(None) or self._add_workspace(None)
        self.switch_workspace(ws)
        if os.path.exists(path):
            ws.open_file(path)
        else:
            self.toast(f"“{display_path(path)}” doesn't exist.")

    def switch_workspace(self, ws: WorkspaceView) -> None:
        if ws not in self.workspaces:
            return
        self.current = ws
        self.stack.set_visible_child(ws)
        self.activity.set_visible(True)
        for w in self.workspaces:
            w.tab.set_active(w is ws)
        idle_once(self._scroll_ws_tab, ws.tab)
        self.sync_activity_bar()
        self._update_scm_badge()
        self.on_active_changed(ws)
        ws.git.refresh_soon()
        v = ws.area.active_view()
        if v is not None:
            idle_once(v.focus)

    def _scroll_ws_tab(self, tab) -> None:
        ok, rect = tab.compute_bounds(self.ws_box)
        if not ok:
            return
        adj = self.ws_scroll.get_hadjustment()
        if rect.get_x() < adj.get_value():
            adj.set_value(rect.get_x())
        elif rect.get_x() + rect.get_width() > adj.get_value() + adj.get_page_size():
            adj.set_value(rect.get_x() + rect.get_width() - adj.get_page_size())

    def switch_workspace_index(self, i: int) -> None:
        if 0 <= i < len(self.workspaces):
            self.switch_workspace(self.workspaces[i])

    def close_workspace(self, ws: WorkspaceView, then=None) -> None:
        def finish(ok: bool):
            if not ok:
                if then:
                    then(False)
                return
            i = self.workspaces.index(ws)
            ws.close()
            self.workspaces.remove(ws)
            self.ws_box.remove(ws.tab)
            self.stack.remove(ws)
            if self.current is ws:
                self.current = None
                if self.workspaces:
                    self.switch_workspace(self.workspaces[max(0, i - 1)])
                else:
                    self._show_welcome()
            self.save_session()
            if then:
                then(True)

        unsaved = ws.unsaved_docs()
        if unsaved:
            self.ask_save(unsaved, lambda choice: self._resolve_unsaved(unsaved, choice, finish),
                          f"Close “{ws.name}”?")
        else:
            finish(True)

    def close_other_workspaces(self, keep: WorkspaceView) -> None:
        others = [w for w in self.workspaces if w is not keep]

        def step(ok=True):
            if ok and others:
                self.close_workspace(others.pop(0), step)
        step()

    def _resolve_unsaved(self, docs, choice: str, then) -> None:
        if choice == "cancel":
            then(False)
        elif choice == "discard":
            then(True)
        else:
            self.save_docs(docs, then)

    def save_docs(self, docs, then) -> None:
        docs = list(docs)

        def step(ok=True):
            if not ok:
                then(False)
                return
            if not docs:
                then(True)
                return
            d = docs.pop(0)
            d.ws.save_doc(d, step)
        step()

    # ------------------------------------------------------------------ session and closing

    def save_session(self) -> None:
        if self._closing and not self.workspaces:
            return
        st = SessionState([ws.state() for ws in self.workspaces],
                          self.workspaces.index(self.current) if self.current in self.workspaces else 0)
        self.config.set("session", st.to_plain())

    def restore_session(self) -> bool:
        st = SessionState.from_plain(self.config.get("session"))
        if not st.workspaces:
            return False
        opened = []
        for w in st.workspaces:
            if w.root is None:
                ws = self.find_workspace(None) or self._add_workspace(None)
                ws.restore(w)
                opened.append(ws)
            elif os.path.isdir(w.root):
                ws = self.open_folder(w.root, state=w, activate=False)
                if ws is not None:
                    opened.append(ws)
        if not opened:
            return False
        self.switch_workspace(opened[min(st.active, len(opened) - 1)])
        return True

    def _on_close_request(self, _win) -> bool:
        if self._closing:
            return False
        unsaved = [d for ws in self.workspaces for d in ws.unsaved_docs()]

        def finish(ok: bool):
            if ok:
                self._closing = True
                self._save_window_state()
                for ws in list(self.workspaces):
                    ws.close()
                self.close()

        if unsaved:
            self.ask_save(unsaved, lambda choice: self._resolve_unsaved(unsaved, choice, finish), "Quit?")
            return True
        self._closing = True
        self._save_window_state()
        for ws in list(self.workspaces):
            ws.close()
        return False

    def _save_window_state(self) -> None:
        self._config_flush.cancel()
        self._flush_config()
        self.save_session()
        self.config.set("window_maximized", self.is_maximized())
        if not self.is_maximized():
            self.config.set("window_width", self.get_width())
            self.config.set("window_height", self.get_height())

    def _on_active_changed(self) -> None:
        if self.is_active() and self.current is not None:
            self.current.git.refresh_soon()
        if not self.is_active() and self.config.get("auto_save") == "focus":
            for ws in self.workspaces:
                for d in ws.unsaved_docs():
                    if d.path:
                        d.save()

    # ------------------------------------------------------------------ dialogs

    def toast(self, text: str) -> None:
        t = Adw.Toast(title=esc(text))
        t.set_timeout(4)
        self.toasts.add_toast(t)

    def ask_save(self, docs, callback, heading: str | None = None) -> None:
        if len(docs) == 1:
            h = heading or f"Save changes to “{docs[0].title}”?"
            body = "Your changes will be lost if you don't save them."
            if heading:
                body = f"“{docs[0].title}” has unsaved changes. " + body
        else:
            h = heading or f"Save changes to {len(docs)} files?"
            names = ", ".join(d.title for d in docs[:6]) + ("…" if len(docs) > 6 else "")
            body = f"{len(docs)} files have unsaved changes: {names}."
        d = Adw.AlertDialog(heading=h, body=body)
        d.add_response("cancel", "Cancel")
        d.add_response("discard", "Don't Save")
        d.add_response("save", "Save All" if len(docs) > 1 else "Save")
        d.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("save")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: callback(r))
        d.present(self)

    def show_error(self, heading: str, message: str) -> None:
        d = Adw.AlertDialog(heading=heading)
        text = Gtk.Label(label=message.strip()[:4000], xalign=0.0, wrap=True, selectable=True)
        text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        text.add_css_class("monospace")
        text.set_max_width_chars(70)
        sw = Gtk.ScrolledWindow(child=text)
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_max_content_height(260)
        sw.set_propagate_natural_height(True)
        d.set_extra_child(sw)
        d.add_response("ok", "Close")
        d.set_close_response("ok")
        d.present(self)

    def ask_overwrite(self, doc, callback) -> None:
        d = Adw.AlertDialog(heading=f"“{doc.title}” Changed on Disk",
                            body="The file was changed by another program since it was opened. "
                                 "Overwrite it with your version?")
        d.add_response("cancel", "Cancel")
        d.add_response("overwrite", "Overwrite")
        d.set_response_appearance("overwrite", Adw.ResponseAppearance.DESTRUCTIVE)
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: callback(r == "overwrite"))
        d.present(self)

    def confirm(self, heading: str, body: str, action_label: str, callback, destructive: bool = False) -> None:
        d = Adw.AlertDialog(heading=heading, body=body)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", action_label)
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                  else Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("cancel" if destructive else "ok")
        d.set_close_response("cancel")
        d.connect("response", lambda _d, r: callback(r == "ok"))
        d.present(self)

    def prompt(self, heading: str, body: str, default: str, action_label: str, callback,
               select_stem: bool = False) -> None:
        d = Adw.AlertDialog(heading=heading, body=body)
        entry = Gtk.Entry(text=default, activates_default=True)
        d.set_extra_child(entry)
        d.add_response("cancel", "Cancel")
        d.add_response("ok", action_label)
        d.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("ok")
        d.set_close_response("cancel")

        def respond(_d, r):
            if r == "ok":
                text = entry.get_text().strip()
                if text:
                    callback(text)
        d.connect("response", respond)
        d.present(self)

        def select():
            entry.grab_focus()
            stem = os.path.splitext(default)[0] if select_stem else default
            entry.select_region(0, len(stem) if stem else -1)
        idle_once(select)

    def save_as_dialog(self, doc, on_done=None) -> None:
        dlg = Gtk.FileDialog(title="Save As", modal=True)
        ws = doc.ws
        folder = os.path.dirname(doc.path) if doc.path else (ws.root or os.path.expanduser("~"))
        dlg.set_initial_folder(Gio.File.new_for_path(folder))
        dlg.set_initial_name(os.path.basename(doc.path) if doc.path else f"{doc.title}.txt")

        def done(d, res):
            try:
                f = d.save_finish(res)
            except GLib.Error:
                if on_done:
                    on_done(False)
                return
            if f is None or f.get_path() is None:
                if on_done:
                    on_done(False)
                return
            doc.save(on_done, target_path=f.get_path())
        dlg.save(self, None, done)

    def copy_path(self, path: str | None, relative: bool = False, root: str | None = None) -> None:
        if not path:
            return
        root = root or (self.current.root if self.current else None)
        text = os.path.relpath(path, root) if relative and root and path.startswith(root) else path
        self.get_clipboard().set(text)
        self.toast(f"Copied “{text}”")

    def reveal_in_files(self, path: str | None) -> None:
        if not path:
            return
        launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(path))

        def done(l, res):
            try:
                l.open_containing_folder_finish(res)
            except GLib.Error as e:
                self.toast(f"Couldn't show the folder: {e.message}")
        launcher.open_containing_folder(self, None, done)

    # ------------------------------------------------------------------ activity bar

    def _activity(self, which: str) -> None:
        if self._syncing or self.current is None:
            return
        ws = self.current
        if which == "terminal":
            ws.set_panel_visible(not ws.panel.get_visible())
            return
        if which == "scm" and ws.sidebar_view() != "scm":
            ws.show_scm()
            self.config.set("sidebar_shown", True)
            return
        if ws.sidebar_view() == which:
            ws.set_sidebar(None)
        else:
            ws.set_sidebar(which)
            if which == "search":
                idle_once(ws.search.focus)
        self.config.set("sidebar_shown", ws.sidebar.get_visible())

    def sync_activity_bar(self) -> None:
        ws = self.current
        self._syncing = True
        try:
            view = ws.sidebar_view() if ws else None
            self.act_explorer.set_active(view == "explorer")
            self.act_search.set_active(view == "search")
            self.act_scm.set_active(view == "scm")
            self.act_terminal.set_active(bool(ws and ws.panel.get_visible()))
        finally:
            self._syncing = False

    # ================================================================== command handlers
    # Each act_* method is a win.* action (see gtk4_actions).

    def _view(self):
        return self.active_view()

    # File -----------------------------------------------------------------

    def act_new_file(self) -> None:
        ws = self.current or self.find_workspace(None) or self._add_workspace(None)
        if self.current is not ws:
            self.switch_workspace(ws)
        ws.new_untitled()

    def act_open_file(self) -> None:
        dlg = Gtk.FileDialog(title="Open File", modal=True)
        if self.current and self.current.root:
            dlg.set_initial_folder(Gio.File.new_for_path(self.current.root))

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            for i in range(files.get_n_items()):
                f = files.get_item(i)
                if f.get_path():
                    self.open_path(f.get_path())
        dlg.open_multiple(self, None, done)

    def act_open_folder(self) -> None:
        dlg = Gtk.FileDialog(title="Open Folder", modal=True)

        def done(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            if f is not None and f.get_path():
                self.open_folder(f.get_path())
        dlg.select_folder(self, None, done)

    def act_save(self) -> None:
        v = self._view()
        if v is not None:
            v.group.pin(v)
            v.doc.ws.save_doc(v.doc)

    def act_save_as(self) -> None:
        v = self._view()
        if v is not None:
            self.save_as_dialog(v.doc)

    def act_save_all(self) -> None:
        docs = [d for ws in self.workspaces for d in ws.unsaved_docs()]
        self.save_docs(docs, lambda ok: None)

    def act_revert(self) -> None:
        v = self._view()
        if v is None or not v.doc.path:
            return
        if not v.doc.modified:
            v.doc.reload()
            return
        self.confirm(f"Revert “{v.doc.title}”?", "Unsaved changes will be lost.", "Revert",
                     lambda ok: v.doc.reload() if ok else None, destructive=True)

    def act_close_tab(self) -> None:
        v = self.active_tab()
        if v is not None:
            v.group.close_view(v)
        elif self.current is not None and len(self.current.area.groups) > 1:
            self.current.area.group_emptied(self.current.area.active_group)

    def act_close_all_tabs(self) -> None:
        if self.current is None:
            return
        groups = list(self.current.area.groups)

        def step(ok=True):
            if ok and groups:
                groups.pop(0).close_all(step)
        step()

    def act_close_saved_tabs(self) -> None:
        if self.current is not None:
            for g in list(self.current.area.groups):
                g.close_saved()

    def act_reopen_closed(self) -> None:
        if self.current is not None:
            self.current.reopen_closed()

    def act_close_workspace(self) -> None:
        if self.current is not None:
            self.close_workspace(self.current)

    # Edit -----------------------------------------------------------------

    def act_undo(self) -> None:
        v = self._view()
        if v is not None and v.doc.buffer.get_can_undo():
            v.doc.buffer.undo()

    def act_redo(self) -> None:
        v = self._view()
        if v is not None and v.doc.buffer.get_can_redo():
            v.doc.buffer.redo()

    def act_find(self) -> None:
        v = self._view()
        if v is not None:
            v.findbar.open(replace=False)

    def act_replace(self) -> None:
        v = self._view()
        if v is not None:
            v.findbar.open(replace=True)

    def act_find_next(self) -> None:
        v = self._view()
        if v is not None:
            v.findbar.next()

    def act_find_previous(self) -> None:
        v = self._view()
        if v is not None:
            v.findbar.previous()

    def act_find_in_files(self) -> None:
        if self.current is not None:
            self.current.show_search()

    def act_replace_in_files(self) -> None:
        if self.current is not None:
            self.current.show_search(replace=True)

    def _line_range(self, v):
        """(start iter at the start of the first selected line, end iter at
        the end of the last one), not counting a last line the selection
        only touches at its start."""
        b = v.doc.buffer
        sel = b.get_selection_bounds()
        if sel:
            start, end = sel
            if end.starts_line() and end.get_line() > start.get_line():
                end.backward_char()
        else:
            start = b.get_iter_at_mark(b.get_insert())
            end = start.copy()
        start.set_line_offset(0)
        if not end.ends_line():
            end.forward_to_line_end()
        return start, end

    def act_toggle_comment(self) -> None:
        v = self._view()
        if v is None:
            return
        lang = v.doc.buffer.get_language()
        prefix = lang.get_metadata("line-comment-start") if lang else None
        if not prefix:
            self.act_toggle_block_comment()
            return
        b = v.doc.buffer
        start, end = self._line_range(v)
        text = b.get_text(start, end, True)
        new = "\n".join(toggle_line_comment(text.split("\n"), prefix))
        if new == text:
            return
        sline = start.get_line()
        eline = end.get_line()
        had_sel = bool(b.get_selection_bounds())
        line, col = v.cursor()
        b.begin_user_action()
        b.delete(start, end)
        b.insert(start, new)
        b.end_user_action()
        if had_sel:
            ok1, s = b.get_iter_at_line(sline)
            ok2, e = b.get_iter_at_line(eline)
            if not e.ends_line():
                e.forward_to_line_end()
            b.select_range(s, e)
        else:
            delta = len(new.split("\n")[0]) - len(text.split("\n")[0])
            v.doc.place_cursor(line, max(0, col + delta))

    def act_toggle_block_comment(self) -> None:
        v = self._view()
        if v is None:
            return
        lang = v.doc.buffer.get_language()
        start_tok = lang.get_metadata("block-comment-start") if lang else None
        end_tok = lang.get_metadata("block-comment-end") if lang else None
        if not (start_tok and end_tok):
            self.toast(f"{v.doc.language_name()} has no comment syntax.")
            return
        b = v.doc.buffer
        sel = b.get_selection_bounds()
        if sel:
            start, end = sel
        else:
            start, end = self._line_range(v)
        text = b.get_text(start, end, True)
        new = toggle_block_comment(text, start_tok, end_tok)
        off = start.get_offset()
        b.begin_user_action()
        b.delete(start, end)
        b.insert(b.get_iter_at_offset(off), new)
        b.end_user_action()
        b.select_range(b.get_iter_at_offset(off), b.get_iter_at_offset(off + len(new)))

    def act_duplicate_line(self) -> None:
        v = self._view()
        if v is None:
            return
        b = v.doc.buffer
        start, end = self._line_range(v)
        text = b.get_text(start, end, True)
        line, col = v.cursor()
        n = text.count("\n") + 1
        b.begin_user_action()
        b.insert(end, "\n" + text)
        b.end_user_action()
        v.doc.place_cursor(line + n, col)

    def act_delete_line(self) -> None:
        v = self._view()
        if v is None:
            return
        b = v.doc.buffer
        start, end = self._line_range(v)
        line, col = v.cursor()
        if not end.forward_char():          # last line: take the newline before it instead
            if start.get_line() > 0:
                start.backward_char()
        b.begin_user_action()
        b.delete(start, end)
        b.end_user_action()
        v.doc.place_cursor(min(line, b.get_line_count() - 1), col)

    def act_move_line_up(self) -> None:
        v = self._view()
        if v is not None:
            v.view.emit("move-lines", False)

    def act_move_line_down(self) -> None:
        v = self._view()
        if v is not None:
            v.view.emit("move-lines", True)

    def act_indent(self) -> None:
        v = self._view()
        if v is not None:
            s, e = self._line_range(v)
            v.view.indent_lines(s, e)

    def act_outdent(self) -> None:
        v = self._view()
        if v is not None:
            s, e = self._line_range(v)
            v.view.unindent_lines(s, e)

    def act_select_line(self) -> None:
        v = self._view()
        if v is None:
            return
        b = v.doc.buffer
        sel = b.get_selection_bounds()
        start, end = (sel if sel else (b.get_iter_at_mark(b.get_insert()), b.get_iter_at_mark(b.get_insert())))
        start.set_line_offset(0)
        end.forward_line()
        b.select_range(start, end)

    def _selection_or_lines(self, v):
        b = v.doc.buffer
        sel = b.get_selection_bounds()
        return sel if sel else self._line_range(v)

    def act_join_lines(self) -> None:
        v = self._view()
        if v is not None:
            b = v.doc.buffer
            sel = b.get_selection_bounds()
            if sel:
                s, e = sel
            else:
                s, e = self._line_range(v)
                e.forward_line()
                if not e.ends_line():
                    e.forward_to_line_end()
            b.join_lines(s, e)

    def act_sort_lines(self) -> None:
        v = self._view()
        if v is not None:
            s, e = self._line_range(v)
            if s.get_line() == e.get_line():
                s = v.doc.buffer.get_start_iter()
                e = v.doc.buffer.get_end_iter()
            v.doc.buffer.sort_lines(s, e, GtkSource.SortFlags.NONE, 0)

    def act_uppercase(self) -> None:
        v = self._view()
        if v is not None:
            s, e = self._selection_or_lines(v)
            v.doc.buffer.change_case(GtkSource.ChangeCaseType.UPPER, s, e)

    def act_lowercase(self) -> None:
        v = self._view()
        if v is not None:
            s, e = self._selection_or_lines(v)
            v.doc.buffer.change_case(GtkSource.ChangeCaseType.LOWER, s, e)

    def act_trim_whitespace(self) -> None:
        v = self._view()
        if v is not None:
            v.doc.trim_trailing_whitespace()

    def act_go_to_line(self) -> None:
        self.palette.open(":")

    # Go ---------------------------------------------------------------------

    def act_quick_open(self) -> None:
        self.palette.open("")

    def act_command_palette(self) -> None:
        self.palette.open(">")

    def act_next_tab(self) -> None:
        if self.current and self.current.area.active_group:
            self.current.area.active_group.cycle(1)

    def act_previous_tab(self) -> None:
        if self.current and self.current.area.active_group:
            self.current.area.active_group.cycle(-1)

    def act_next_workspace(self) -> None:
        if self.current in self.workspaces:
            i = self.workspaces.index(self.current)
            self.switch_workspace(self.workspaces[(i + 1) % len(self.workspaces)])

    def act_previous_workspace(self) -> None:
        if self.current in self.workspaces:
            i = self.workspaces.index(self.current)
            self.switch_workspace(self.workspaces[(i - 1) % len(self.workspaces)])

    def focus_group(self, n: int) -> None:
        if self.current is not None:
            self.current.area.focus_group(n)

    def act_reveal_in_explorer(self) -> None:
        v = self._view()
        if v is not None and self.current is not None:
            self.current.reveal_in_explorer(v.doc.path)

    # View -------------------------------------------------------------------

    def act_toggle_sidebar(self) -> None:
        ws = self.current
        if ws is None:
            return
        if ws.sidebar.get_visible():
            ws.set_sidebar(None)
        else:
            ws.set_sidebar(ws.sidebar.get_visible_child_name() or "explorer")
        self.config.set("sidebar_shown", ws.sidebar.get_visible())

    def act_show_explorer(self) -> None:
        ws = self.current
        if ws is not None:
            ws.set_sidebar("explorer")
            if ws.explorer.list is not None:
                idle_once(ws.explorer.list.grab_focus)

    def act_toggle_panel(self) -> None:
        ws = self.current
        if ws is not None:
            ws.set_panel_visible(not ws.panel.get_visible())

    def act_toggle_terminal(self) -> None:
        ws = self.current
        if ws is None:
            return
        if not ws.panel.get_visible():
            ws.set_panel_visible(True)
        elif self.terminal_focused:
            ws.set_panel_visible(False)
        else:
            ws.panel.focus()

    def act_new_terminal(self) -> None:
        if self.current is not None:
            self.current.panel.new_terminal()

    def act_split_editor(self) -> None:
        if self.current is not None:
            self.current.area.split()

    def act_close_group(self) -> None:
        if self.current is not None and self.current.area.active_group is not None:
            self.current.area.close_group(self.current.area.active_group)

    def _toggle_pref(self, key: str) -> None:
        self.config.set(key, not self.config.get(key))
        for ws in self.workspaces:
            for v in ws.area.all_views():
                v.apply_prefs()

    def act_toggle_word_wrap(self) -> None:
        self._toggle_pref("word_wrap")

    def act_toggle_minimap(self) -> None:
        self._toggle_pref("show_minimap")

    def act_toggle_whitespace(self) -> None:
        self._toggle_pref("draw_whitespace")

    def _zoom(self, value: int) -> None:
        self.config.set("zoom", max(-6, min(24, value)))
        self.styles.set_editor_font(font_with_zoom(self.config.get("editor_font"), self.config.get("zoom")),
                                    self.config.int_in("line_height", 0, 300))
        for ws in self.workspaces:
            ws.panel.apply_prefs()

    def act_zoom_in(self) -> None:
        self._zoom(self.config.get("zoom") + 1)

    def act_zoom_out(self) -> None:
        self._zoom(self.config.get("zoom") - 1)

    def act_zoom_reset(self) -> None:
        self._zoom(0)

    def act_toggle_density(self) -> None:
        self.config.set("density", "standard" if self.config.get("density") == "compact" else "compact")
        self.styles.set_density(self.config.get("density"))

    def act_change_language(self) -> None:
        self.statusbar.open_language_menu()

    def act_change_indentation(self) -> None:
        self.statusbar.open_indent_menu()

    def act_indent_style(self, value: str) -> None:
        v = self._view()
        if v is not None:
            v.doc.set_indent(use_spaces=(value == "spaces"))

    def act_tab_width(self, value: str) -> None:
        v = self._view()
        if v is not None:
            try:
                v.doc.set_indent(width=int(value))
            except ValueError:
                pass

    def act_newline(self, value: str) -> None:
        v = self._view()
        if v is not None:
            v.doc.set_newline(value)

    def act_detect_indentation(self) -> None:
        v = self._view()
        if v is not None:
            v.doc.indent_overridden = False
            v.doc.detect_indent()
            v.doc.emit("state-changed")

    def act_toggle_rightbar(self) -> None:
        ws = self.current
        if ws is not None:
            on = not ws.rightbar.get_visible()
            self.config.set("rightbar_shown", on)
            for w in self.workspaces:
                w.set_rightbar_visible(on)

    def act_show_scm(self) -> None:
        if self.current is not None:
            self.current.show_scm()

    # Markdown -----------------------------------------------------------------

    def act_markdown_preview_side(self) -> None:
        v = self._view()
        if v is not None:
            open_preview(v.doc.ws, v.doc, side=True)

    def act_markdown_preview(self) -> None:
        v = self._view()
        if v is not None:
            open_preview(v.doc.ws, v.doc, side=False, focus=True)

    # Git --------------------------------------------------------------------------

    def _repo_file(self):
        v = self._view()
        ws = self.current
        if v is None or ws is None or not ws.git.is_repo or not v.doc.path:
            return None, None
        return ws, ws.git.rel(v.doc.path)

    def act_git_commit(self) -> None:
        if self.current is not None:
            self.current.show_scm()
            self.current.scm.commit()

    def act_git_commit_amend(self) -> None:
        if self.current is not None:
            self.current.show_scm()
            self.current.scm.amend_prefill()
            self.confirm("Amend the Last Commit?", "The staged changes, and the message in Source Control if you "
                         "wrote one, replace the last commit. Don't amend a commit you have already pushed.",
                         "Amend", lambda ok: ok and self.current.scm.commit(amend=True))

    def act_git_stage_all(self) -> None:
        if self.current is not None:
            self.current.git.stage_all()

    def act_git_unstage_all(self) -> None:
        if self.current is not None:
            self.current.git.unstage_all()

    def act_git_refresh(self) -> None:
        if self.current is not None:
            self.current.git.refresh_now()

    def act_git_init(self) -> None:
        if self.current is not None:
            self.current.git.init_repository()

    def act_git_stage_file(self) -> None:
        ws, rel = self._repo_file()
        if ws is not None:
            ws.git.stage([rel])

    def act_git_unstage_file(self) -> None:
        ws, rel = self._repo_file()
        if ws is not None:
            ws.git.unstage([rel])

    def act_git_open_changes(self) -> None:
        ws, rel = self._repo_file()
        if ws is None:
            return
        st = ws.git.status
        entry = next((e for e in (st.entries if st else []) if e.path == rel), None)
        if entry is None:
            self.toast("This file has no changes.")
            return
        staged = entry.staged and not entry.unstaged
        open_file_changes(ws, rel, staged=staged, untracked=entry.kind == "untracked",
                          group=ws.area.group_right_of(ws.area.active_group), preview=True)

    def act_git_file_history(self) -> None:
        ws = self.current
        if ws is not None:
            ws.show_rightbar(history=True)
            ws.rightbar.history.file_btn.set_active(True)

    # Recordkeeping --------------------------------------------------------------

    def act_log_validate(self) -> None:
        v = self._view()
        if v is not None and getattr(v, "logbar", None) is not None:
            v.logbar.validate()
            v.logbar.summary.popup()

    def act_log_insert_commit(self) -> None:
        v = self._view()
        if v is not None and getattr(v, "logbar", None) is not None:
            v.logbar.insert_button.popup()

    def act_log_paste_questions(self) -> None:
        v = self._view()
        if v is not None and getattr(v, "logbar", None) is not None:
            v.logbar.paste_clarifying()

    def act_new_ai_log(self) -> None:
        if self.current is not None and self.current.root:
            from .gtk4_recordkeeping import new_log_dialog
            new_log_dialog(self, self.current)

    # Explorer -----------------------------------------------------------------

    def act_new_folder(self) -> None:
        if self.current is not None:
            self.current.set_sidebar("explorer")
            self.current.explorer.new_entry(True)

    def act_collapse_explorer(self) -> None:
        if self.current is not None:
            self.current.explorer.collapse_all()

    def act_refresh_explorer(self) -> None:
        if self.current is not None:
            self.current.explorer.refresh()
