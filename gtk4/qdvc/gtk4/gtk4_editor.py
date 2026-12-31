"""The editor area of a workspace: editor groups side by side (Split
Editor), each with a VS Code-style tab strip and a stack of editor views.

* TabContent: what a tab shows. EditorView is the text editor; the
  Markdown preview and the diff view (other modules) are TabContents too.
* EditorView: a GtkSourceView (plus minimap and find bar) on a Document.
  Two views can share one document (a split).
* Tab: the tab itself: icon, name, the folder that tells same-named files
  apart, and a close button that shows a dot while the file is modified.
  Single-clicking a file in the explorer opens it in a *preview* tab
  (italic) that the next single-click replaces; editing it, double-clicking
  the tab or double-clicking the file keeps it.
* EditorGroup: a tab strip and its views. Tabs can be dragged to reorder
  them or onto another group.
* EditorArea: the groups, laid out in nested horizontal Gtk.Paned.
"""

from __future__ import annotations

from gi.repository import Adw, Gdk, GObject, Gtk, GtkSource

from ..markdown import is_markdown_path
from ..naming import display_path
from ..textutil import surround_closer
from .gtk4_findbar import FindBar
from .gtk4_util import (action_group, clear_box, file_icon_name, hbox, icon_button, idle_once, label, menu,
                        popup_menu, timeout_once, vbox)

DND_PREFIX = "cz-tab:"


# ---------------------------------------------------------------------------

class TabContent(Gtk.Box):
    """Base of everything a tab can show. ``identity`` names what is shown,
    so opening the same thing again activates the existing tab."""

    is_editor = False
    icon_name = "text-x-generic-symbolic"

    def __init__(self, group: "EditorGroup", doc=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.group = group
        self.doc = doc
        self.window = group.area.ws.window
        self.key = str(id(self))
        self.preview = False

    @property
    def identity(self) -> str:
        return self.key

    @property
    def path(self) -> str | None:
        return self.doc.path if self.doc is not None else None

    def tab_title(self) -> str:
        return self.doc.title if self.doc is not None else ""

    def tab_description(self) -> str:
        return ""

    def tab_icon(self) -> str:
        return self.icon_name

    def tab_tooltip(self) -> str:
        return display_path(self.path) if self.path else self.tab_title()

    def is_dirty(self) -> bool:
        return False

    def focus(self) -> None:
        self.grab_focus()

    def cursor(self) -> tuple[int, int]:
        return 0, 0

    def apply_prefs(self) -> None:
        pass

    def destroy_view(self) -> None:
        pass


class EditorView(TabContent):
    is_editor = True

    def __init__(self, group: "EditorGroup", doc):
        super().__init__(group, doc)
        self._handlers = []

        # Notice for files changed or deleted on disk
        self.infobar = hbox(6, "cz-infobar")
        self.info_label = label("", ellipsize=True, hexpand=True)
        self.infobar.append(self.info_label)
        self.info_reload = Gtk.Button(label="Reload")
        self.info_reload.connect("clicked", lambda *_a: self.doc.reload())
        self.info_keep = Gtk.Button(label="Keep My Changes")
        self.info_keep.connect("clicked", lambda *_a: self.doc.keep_mine())
        for b in (self.info_reload, self.info_keep):
            b.add_css_class("flat")
            self.infobar.append(b)
        self.infobar.set_visible(False)
        self.append(self.infobar)

        self.view = GtkSource.View.new_with_buffer(doc.buffer)
        self.view.add_css_class("cz-editor")
        self.view.set_monospace(True)
        self.view.set_auto_indent(True)
        self.view.set_indent_on_tab(True)
        self.view.set_smart_backspace(True)
        self.view.set_smart_home_end(GtkSource.SmartHomeEndType.BEFORE)
        self.view.set_left_margin(6)
        self.view.set_highlight_current_line(True)
        self.scrolled = Gtk.ScrolledWindow(child=self.view, hexpand=True, vexpand=True)
        self.minimap = GtkSource.Map()
        self.minimap.set_view(self.view)
        body = hbox()
        body.append(self.scrolled)
        body.append(self.minimap)
        self.overlay = Gtk.Overlay(child=body)
        self.findbar = FindBar(self)
        self.overlay.add_overlay(self.findbar)

        from ..recordkeeping import is_log_path
        self.logbar = None
        if is_log_path(doc.path, group.area.ws.root):
            from .gtk4_recordkeeping import LogBar
            self.logbar = LogBar(self)
            self.append(self.logbar)

        self.message = Adw.StatusPage(icon_name="text-x-generic-symbolic")
        self.message.add_css_class("compact")
        self.open_anyway = Gtk.Button(label="Open Anyway", halign=Gtk.Align.CENTER)
        self.open_anyway.add_css_class("pill")
        self.open_anyway.connect("clicked", lambda *_a: self.doc.load(force=True))
        self.message.set_child(self.open_anyway)

        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.stack.add_named(self.overlay, "editor")
        self.stack.add_named(self.message, "message")
        self.append(self.stack)

        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_a: self.group.area.set_active(self.group, self))
        self.view.add_controller(focus)
        # Capture phase: GtkTextView replaces the selection with a typed character
        # in its own key handling, so wrapping it has to come first.
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key)
        self.view.add_controller(keys)
        self.window.register_view(self)

        self._handlers.append((doc, doc.connect("state-changed", lambda *_a: self._on_doc_state())))
        self._handlers.append((doc, doc.connect("loaded", lambda *_a: self._on_doc_loaded())))
        self._handlers.append((doc.buffer, doc.buffer.connect("notify::cursor-position",
                                                              lambda *_a: self._on_cursor())))
        # After the buffer's own handler: GtkTextBuffer sets its modified flag
        # in its class handler for "changed", which runs after ordinary handlers.
        self._handlers.append((doc.buffer, doc.buffer.connect_after("changed", lambda *_a: self._on_changed())))
        self.apply_prefs()
        self._on_doc_state()
        self._show_content()

    # ------------------------------------------------------------------ tab

    @property
    def identity(self) -> str:
        return "file:" + (self.doc.path or self.doc.title)

    def tab_title(self) -> str:
        return self.doc.title

    def tab_description(self) -> str:
        return self.group.area.ws.tab_description(self.doc)

    def tab_icon(self) -> str:
        return file_icon_name(self.doc.path or "untitled.txt")

    def is_dirty(self) -> bool:
        return self.doc.modified

    # ------------------------------------------------------------------ state

    def apply_prefs(self) -> None:
        cfg = self.window.config
        v = self.view
        v.set_show_line_numbers(bool(cfg.get("show_line_numbers")))
        v.set_highlight_current_line(bool(cfg.get("highlight_current_line")))
        v.set_wrap_mode(Gtk.WrapMode.WORD_CHAR if cfg.get("word_wrap") else Gtk.WrapMode.NONE)
        v.set_show_right_margin(bool(cfg.get("show_right_margin")))
        v.set_right_margin_position(cfg.int_in("right_margin", 20, 400))
        self.minimap.set_visible(bool(cfg.get("show_minimap")))
        drawer = v.get_space_drawer()
        if cfg.get("draw_whitespace"):
            drawer.set_types_for_locations(GtkSource.SpaceLocationFlags.ALL,
                                           GtkSource.SpaceTypeFlags.SPACE | GtkSource.SpaceTypeFlags.TAB)
        else:
            drawer.set_types_for_locations(GtkSource.SpaceLocationFlags.ALL, GtkSource.SpaceTypeFlags.NONE)
        drawer.set_enable_matrix(True)
        self.apply_indent()

    def apply_indent(self) -> None:
        self.view.set_insert_spaces_instead_of_tabs(self.doc.use_spaces)
        self.view.set_tab_width(self.doc.indent_width)
        self.view.set_indent_width(-1)

    def _on_doc_state(self) -> None:
        self.apply_indent()
        doc = self.doc
        if doc.deleted:
            self.info_label.set_text("This file has been deleted or moved on disk.")
            self.info_reload.set_visible(False)
            self.info_keep.set_visible(False)
            self.infobar.set_visible(True)
        elif doc.externally_changed:
            self.info_label.set_text("This file has changed on disk since you started editing it.")
            self.info_reload.set_visible(True)
            self.info_keep.set_visible(True)
            self.infobar.set_visible(True)
        elif doc.invalid_chars:
            self.info_label.set_text(f"Some bytes couldn't be read as {doc.encoding_name()} and are shown "
                                     "escaped; saving keeps them as they are.")
            self.info_reload.set_visible(False)
            self.info_keep.set_visible(False)
            self.infobar.set_visible(True)
        else:
            self.infobar.set_visible(False)
        tab = self.group.tab_for(self)
        if tab is not None:
            tab.refresh()
        self.window.on_doc_state(self)

    def _on_doc_loaded(self) -> None:
        self._show_content()

    def _show_content(self) -> None:
        doc = self.doc
        if doc.binary:
            self.message.set_title("Binary File")
            self.message.set_description("This file looks binary, so it isn't shown in the editor.")
            self.open_anyway.set_visible(True)
            self.stack.set_visible_child_name("message")
        elif doc.load_error:
            self.message.set_title("Can't Open File")
            self.message.set_description(doc.load_error)
            self.open_anyway.set_visible(False)
            self.stack.set_visible_child_name("message")
        else:
            self.stack.set_visible_child_name("editor")

    def _on_cursor(self) -> None:
        if self.window.active_view() is self:
            self.window.update_status()

    def _on_key(self, _ctl, keyval, _code, state) -> bool:
        """Typing a bracket, quote or (in Markdown) * _ ` ~ over a selection
        wraps it, as one undoable step, and keeps the wrapped text selected."""
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK
                    | Gdk.ModifierType.META_MASK):
            return False
        code = Gdk.keyval_to_unicode(keyval)
        if not code or not self.window.config.get("surround_selection") or not self.view.get_editable():
            return False
        b = self.doc.buffer
        bounds = b.get_selection_bounds()
        if not bounds:
            return False
        lang = b.get_language()
        markdown = (lang is not None and lang.get_id() in ("markdown", "markdown-extra")) or \
            is_markdown_path(self.doc.path)
        char = chr(code)
        close = surround_closer(char, markdown)
        if close is None:
            return False
        start, end = bounds[0].get_offset(), bounds[1].get_offset()
        cursor_at_start = b.get_iter_at_mark(b.get_insert()).get_offset() == start
        b.begin_user_action()
        b.insert(b.get_iter_at_offset(end), close)
        b.insert(b.get_iter_at_offset(start), char)
        s_it, e_it = b.get_iter_at_offset(start + len(char)), b.get_iter_at_offset(end + len(char))
        if cursor_at_start:
            b.select_range(s_it, e_it)
        else:
            b.select_range(e_it, s_it)
        b.end_user_action()
        return True

    def _on_changed(self) -> None:
        # The file loader fills the buffer through ordinary inserts, which
        # mark it modified until loading finishes: those don't count as edits.
        if self.preview and self.doc.modified and not self.doc.loading:
            self.group.pin(self)

    # ------------------------------------------------------------------ actions

    def focus(self) -> None:
        if self.stack.get_visible_child_name() == "editor":
            self.view.grab_focus()
        else:
            self.open_anyway.grab_focus()

    def scroll_to_cursor(self) -> None:
        def go():
            self.view.scroll_to_mark(self.doc.buffer.get_insert(), 0.15, False, 0.0, 0.0)
        idle_once(go)

    def go_to(self, line: int, col: int = 0, select_len: int = 0) -> None:
        """Move the cursor to a 0-based line and column, optionally
        selecting ``select_len`` characters, and scroll it into view."""
        doc = self.doc
        if doc.loading:
            def later(_d, ok):
                doc.disconnect(hid)
                if ok:
                    self.go_to(line, col, select_len)
            hid = doc.connect("loaded", later)
            return
        doc.place_cursor(line, col)
        if select_len:
            b = doc.buffer
            start = b.get_iter_at_mark(b.get_insert())
            end = start.copy()
            end.forward_chars(select_len)
            b.select_range(start, end)
        # Scrolling only works once the view has a size and line heights.
        timeout_once(30, lambda: self.view.scroll_to_mark(doc.buffer.get_insert(), 0.25, True, 0.0, 0.4))

    def cursor(self) -> tuple[int, int]:
        b = self.doc.buffer
        it = b.get_iter_at_mark(b.get_insert())
        return it.get_line(), it.get_line_offset()

    def destroy_view(self) -> None:
        for obj, hid in self._handlers:
            try:
                obj.disconnect(hid)
            except TypeError:
                pass
        self._handlers.clear()
        if self.logbar is not None:
            self.logbar.destroy()
        self.findbar._drop_context()
        self.window.unregister_view(self)


# ---------------------------------------------------------------------------

class Tab(Gtk.Box):
    def __init__(self, view: TabContent):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=5)
        self.view = view
        self.add_css_class("cz-tab")
        self.icon = Gtk.Image(pixel_size=14)
        self.title = label("", "cz-tab-title")
        self.desc = label("", "cz-tab-desc", ellipsize=True)
        self.desc.set_max_width_chars(24)
        self.close = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER)
        self.close.add_css_class("flat")
        self.close.set_focus_on_click(False)
        self.close.set_tooltip_text("Close (Ctrl+W)")
        self.close.connect("clicked", lambda *_a: self.view.group.close_view(self.view))
        for w in (self.icon, self.title, self.desc, self.close):
            self.append(w)
        self._hover = False

        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._on_pressed)
        click.connect("released", self._on_released)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_a: self._set_hover(True))
        motion.connect("leave", lambda *_a: self._set_hover(False))
        self.add_controller(motion)

        drag = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        drag.connect("prepare", lambda *_a: Gdk.ContentProvider.new_for_value(DND_PREFIX + self.view.key))
        drag.connect("drag-begin", lambda src, _d: src.set_icon(Gtk.WidgetPaintable.new(self), 0, 0))
        self.add_controller(drag)
        drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        drop.connect("enter", lambda *_a: (self.add_css_class("drop-before"), Gdk.DragAction.MOVE)[1])
        drop.connect("leave", lambda *_a: self.remove_css_class("drop-before"))
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)

        action_group(self, "tab", {
            "close": lambda: self.view.group.close_view(self.view),
            "close-others": lambda: self.view.group.close_others(self.view),
            "close-right": lambda: self.view.group.close_to_right(self.view),
            "close-saved": lambda: self.view.group.close_saved(),
            "close-all": lambda: self.view.group.close_all(),
            "copy-path": lambda: self.view.window.copy_path(self.view.path, relative=False),
            "copy-relative-path": lambda: self.view.window.copy_path(self.view.path, relative=True),
            "reveal": lambda: self.view.group.area.ws.reveal_in_explorer(self.view.path),
            "split": lambda: self.view.group.area.split(self.view),
            "keep-open": lambda: self.view.group.pin(self.view),
        })
        self.refresh()

    def refresh(self) -> None:
        v = self.view
        self.title.set_text(v.tab_title())
        desc = v.tab_description()
        self.desc.set_text(desc)
        self.desc.set_visible(bool(desc))
        self.icon.set_from_icon_name(v.tab_icon())
        self.set_tooltip_text(v.tab_tooltip())
        if v.is_dirty():
            self.add_css_class("modified")
        else:
            self.remove_css_class("modified")
        if self.view.preview:
            self.add_css_class("preview")
        else:
            self.remove_css_class("preview")
        self._update_close_icon()

    def _set_hover(self, on: bool) -> None:
        self._hover = on
        self._update_close_icon()

    def _update_close_icon(self) -> None:
        dot = self.view.is_dirty() and not self._hover
        self.close.set_icon_name("media-record-symbolic" if dot else "window-close-symbolic")

    def set_active(self, on: bool) -> None:
        if on:
            self.add_css_class("active")
        else:
            self.remove_css_class("active")

    def _on_pressed(self, gesture, n_press, x, y):
        button = gesture.get_current_button()
        group = self.view.group
        if button == 1:
            group.activate(self.view)
            if n_press == 2:
                group.pin(self.view)
        elif button == 3:
            group.activate(self.view, focus=False)
            m = menu(
                [("Close", "tab.close"), ("Close Others", "tab.close-others"),
                 ("Close to the Right", "tab.close-right"), ("Close Saved", "tab.close-saved"),
                 ("Close All", "tab.close-all")],
                [("Copy Path", "tab.copy-path"), ("Copy Relative Path", "tab.copy-relative-path"),
                 ("Reveal in Explorer", "tab.reveal")],
                [("Keep Open", "tab.keep-open"), ("Split Right", "tab.split")],
            )
            popup_menu(self, m, x, y)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_released(self, gesture, n_press, x, y):
        if gesture.get_current_button() == 2:
            self.view.group.close_view(self.view)

    def _on_drop(self, _target, value, _x, _y):
        self.remove_css_class("drop-before")
        if isinstance(value, str) and value.startswith(DND_PREFIX):
            return self.view.group.accept_drop(value[len(DND_PREFIX):], before=self.view)
        return False


# ---------------------------------------------------------------------------

class EditorGroup(Gtk.Box):
    def __init__(self, area: "EditorArea"):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.area = area
        self.add_css_class("cz-group")
        self.views: list[EditorView] = []
        self.tabs: dict[str, Tab] = {}
        self.active: EditorView | None = None
        self.mru: list[EditorView] = []
        self.set_hexpand(True)
        self.set_vexpand(True)

        self.tabs_box = hbox(0)
        self.tab_scroll = Gtk.ScrolledWindow(child=self.tabs_box, hexpand=True)
        self.tab_scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        self.tab_scroll.set_propagate_natural_height(True)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.connect("scroll", self._on_wheel)
        self.tab_scroll.add_controller(wheel)
        filler_drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        filler_drop.connect("drop", lambda _t, v, _x, _y: self._drop_value(v, None))
        self.tab_scroll.add_controller(filler_drop)
        # Double-click on the empty part of the strip: new untitled file here.
        strip_click = Gtk.GestureClick(button=1)
        strip_click.connect("pressed", self._on_strip_pressed)
        self.tab_scroll.add_controller(strip_click)

        actions = hbox(0, "cz-group-actions")
        actions.set_valign(Gtk.Align.CENTER)
        self.md_button = icon_button("cz-markdown-preview-symbolic", "Open Preview to the Side (Ctrl+Shift+V)",
                                     "win.markdown-preview-side")
        self.md_button.set_visible(False)
        actions.append(self.md_button)
        actions.append(icon_button("cz-split-symbolic", "Split Editor Right (Ctrl+\\)",
                                   on_click=lambda: self.area.split(self.active if self.active is not None
                                                                    and self.active.is_editor else None)))
        more = Gtk.MenuButton(icon_name="view-more-symbolic")
        more.add_css_class("flat")
        more.set_tooltip_text("More Actions")
        more.set_menu_model(menu([("Close All", "group.close-all"), ("Close Saved", "group.close-saved")],
                                 [("Close Group", "group.close-group")]))
        actions.append(more)
        action_group(self, "group", {
            "close-all": self.close_all,
            "close-saved": self.close_saved,
            "close-group": lambda: self.area.close_group(self),
        })
        self.actions_box = actions

        strip = hbox(0, "cz-tabstrip")
        strip.append(self.tab_scroll)
        strip.append(actions)
        self.append(strip)

        self.stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.empty = self._build_empty()
        self.stack.add_named(self.empty, "__empty__")
        drop = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        drop.connect("drop", lambda _t, v, _x, _y: self._drop_value(v, None))
        self.stack.add_controller(drop)
        self.append(self.stack)

        focus = Gtk.EventControllerFocus()
        focus.connect("enter", lambda *_a: self.area.set_active(self, self.active))
        self.add_controller(focus)
        click = Gtk.GestureClick()
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("pressed", lambda *_a: self.area.set_active(self, self.active))
        self.add_controller(click)

    def _build_empty(self) -> Gtk.Widget:
        box = vbox(6, "cz-empty-group", halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        grid = Gtk.Grid(column_spacing=16, row_spacing=6)
        rows = [("Show All Commands", "Ctrl+Shift+P"), ("Go to File", "Ctrl+P"),
                ("Find in Files", "Ctrl+Shift+F"), ("Toggle Terminal", "Ctrl+`"),
                ("Open Folder", "Ctrl+Shift+O")]
        for i, (t, k) in enumerate(rows):
            grid.attach(label(t, "cz-hint", xalign=1.0), 0, i, 1, 1)
            grid.attach(label(k, "cz-hint-key"), 1, i, 1, 1)
        box.append(grid)
        return box

    # ------------------------------------------------------------------ views and tabs

    def tab_for(self, view: EditorView) -> Tab | None:
        return self.tabs.get(view.key)

    def view_for_doc(self, doc) -> EditorView | None:
        for v in self.views:
            if v.is_editor and v.doc is doc:
                return v
        return None

    def view_for_identity(self, identity: str) -> TabContent | None:
        for v in self.views:
            if v.identity == identity:
                return v
        return None

    def preview_view(self) -> EditorView | None:
        for v in self.views:
            if v.preview:
                return v
        return None

    def add_view(self, view: EditorView, index: int | None = None, activate: bool = True,
                 focus: bool = True) -> None:
        view.group = self
        if index is None or index < 0 or index > len(self.views):
            index = len(self.views)
            if self.active is not None and self.active in self.views:
                index = self.views.index(self.active) + 1
        self.views.insert(index, view)
        tab = Tab(view)
        self.tabs[view.key] = tab
        sibling = self.tabs[self.views[index - 1].key] if index > 0 else None
        self.tabs_box.insert_child_after(tab, sibling)
        self.stack.add_named(view, view.key)
        self.area.ws.refresh_tab_labels()
        if activate:
            self.activate(view, focus=focus)

    def detach_view(self, view: EditorView) -> None:
        """Take a view out of this group without destroying it (for moves)."""
        if view not in self.views:
            return
        self.views.remove(view)
        if view in self.mru:
            self.mru.remove(view)
        tab = self.tabs.pop(view.key, None)
        if tab is not None:
            self.tabs_box.remove(tab)
        self.stack.remove(view)
        if self.active is view:
            self.active = None
            nxt = self.mru[0] if self.mru else (self.views[-1] if self.views else None)
            if nxt is not None:
                self.activate(nxt, focus=False)
        if not self.views:
            self.stack.set_visible_child_name("__empty__")
            self.update_actions_box()
            self.area.notify_active()

    def remove_view(self, view: TabContent) -> None:
        """Remove and destroy a view (no questions asked)."""
        if view.is_editor and view.doc.path:
            self.area.ws.remember_closed(view.doc.path, *view.cursor())
        self.detach_view(view)
        view.destroy_view()
        if view.doc is not None:
            self.area.ws.release_doc(view.doc)
        self.area.ws.refresh_tab_labels()
        if not self.views:
            self.area.group_emptied(self)

    def activate(self, view: EditorView, focus: bool = True) -> None:
        if view not in self.views:
            return
        if self.active is not None and self.active is not view:
            t = self.tab_for(self.active)
            if t:
                t.set_active(False)
        self.active = view
        if view in self.mru:
            self.mru.remove(view)
        self.mru.insert(0, view)
        t = self.tab_for(view)
        if t:
            t.set_active(True)
            idle_once(self._scroll_tab_into_view, t)
        self.stack.set_visible_child(view)
        self.update_actions_box()
        self.area.set_active(self, view)
        if focus:
            idle_once(view.focus)

    def update_actions_box(self) -> None:
        from ..markdown import is_markdown_path
        v = self.active
        self.md_button.set_visible(bool(v is not None and v.is_editor and is_markdown_path(v.doc.path)))

    def _scroll_tab_into_view(self, tab: Tab) -> None:
        if tab.get_parent() is None:
            return
        adj = self.tab_scroll.get_hadjustment()
        ok, rect = tab.compute_bounds(self.tabs_box)
        if not ok:
            return
        x, w = rect.get_x(), rect.get_width()
        page = adj.get_page_size()
        if x < adj.get_value():
            adj.set_value(x)
        elif x + w > adj.get_value() + page:
            adj.set_value(x + w - page)

    def pin(self, view: EditorView) -> None:
        if view.preview:
            view.preview = False
            t = self.tab_for(view)
            if t:
                t.refresh()

    def cycle(self, step: int) -> None:
        if not self.views:
            return
        i = self.views.index(self.active) if self.active in self.views else 0
        self.activate(self.views[(i + step) % len(self.views)])

    # ------------------------------------------------------------------ closing

    def close_view(self, view: EditorView, then=None) -> None:
        ws = self.area.ws

        def done(ok=True):
            if then:
                then(ok)

        if view.is_editor and view.doc.modified and ws.editor_count(view.doc) == 1:
            def answer(choice):
                if choice == "save":
                    ws.save_doc(view.doc, lambda ok: (self.remove_view(view) if ok else None, done(ok)))
                elif choice == "discard":
                    doc = view.doc
                    self.remove_view(view)
                    # A preview still showing the document goes back to what is on disk.
                    if ws.view_count(doc) > 0 and doc.path:
                        doc.reload()
                    done(True)
                else:
                    done(False)
            ws.window.ask_save([view.doc], answer)
            return
        self.remove_view(view)
        done(True)

    def close_many(self, views: list[EditorView], then=None) -> None:
        """Close views one after another, stopping if the user cancels."""
        views = [v for v in views if v in self.views]

        def step(ok=True):
            if not ok or not views:
                if then:
                    then(ok)
                return
            self.close_view(views.pop(0), step)
        step()

    def close_others(self, view: EditorView) -> None:
        self.close_many([v for v in self.views if v is not view])

    def close_to_right(self, view: EditorView) -> None:
        i = self.views.index(view)
        self.close_many(self.views[i + 1:])

    def close_saved(self) -> None:
        self.close_many([v for v in self.views if not v.is_dirty()])

    def close_all(self, then=None) -> None:
        self.close_many(list(self.views), then)

    # ------------------------------------------------------------------ drag and drop

    def _drop_value(self, value, before) -> bool:
        if isinstance(value, str) and value.startswith(DND_PREFIX):
            return self.accept_drop(value[len(DND_PREFIX):], before)
        return False

    def accept_drop(self, key: str, before: EditorView | None) -> bool:
        view = self.area.ws.window.view_by_key(key)
        if view is None or view.group.area is not self.area or view is before:
            return False
        src = view.group
        if src is self:
            self.views.remove(view)
            idx = self.views.index(before) if before in self.views else len(self.views)
            self.views.insert(idx, view)
            tab = self.tabs[view.key]
            sibling = self.tabs[self.views[idx - 1].key] if idx > 0 else None
            self.tabs_box.reorder_child_after(tab, sibling)
            return True
        existing = self.view_for_identity(view.identity)
        if existing is not None:
            # The document is already open here: just close the dragged copy.
            src.remove_view(view)
            self.activate(existing)
            return True
        src.detach_view(view)
        idx = self.views.index(before) if before in self.views else len(self.views)
        self.add_view(view, idx)
        if not src.views:
            self.area.group_emptied(src)
        return True

    def _on_wheel(self, _ctl, dx, dy):
        adj = self.tab_scroll.get_hadjustment()
        adj.set_value(adj.get_value() + (dy + dx) * 40)
        return True

    def _on_strip_pressed(self, gesture, n_press, x, y):
        if n_press == 2:
            picked = self.tab_scroll.pick(x, y, Gtk.PickFlags.DEFAULT)
            w = picked
            while w is not None and w is not self.tab_scroll:
                if isinstance(w, Tab):
                    return
                w = w.get_parent()
            self.area.ws.new_untitled(self)


# ---------------------------------------------------------------------------

class EditorArea(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self.ws = ws
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.groups: list[EditorGroup] = []
        self.active_group: EditorGroup | None = None
        self._root: Gtk.Widget | None = None
        self.add_group()

    def add_group(self, index: int | None = None) -> EditorGroup:
        g = EditorGroup(self)
        if index is None or index > len(self.groups):
            index = len(self.groups)
        self.groups.insert(index, g)
        self._relayout()
        if self.active_group is None:
            self.set_active(g, None)
        return g

    def close_group(self, group: EditorGroup) -> None:
        def after(ok):
            if ok and group in self.groups and not group.views:
                self.group_emptied(group, force=True)
        group.close_all(after)

    def group_emptied(self, group: EditorGroup, force: bool = False) -> None:
        """An empty group closes itself unless it is the only one."""
        if len(self.groups) <= 1 or group not in self.groups:
            if group is self.active_group:
                self.notify_active()
            return
        i = self.groups.index(group)
        self.groups.remove(group)
        self._relayout()
        nxt = self.groups[max(0, i - 1)]
        if self.active_group is group:
            self.active_group = None
            self.set_active(nxt, nxt.active)
            if nxt.active is not None:
                idle_once(nxt.active.focus)

    def _dismantle(self, w) -> None:
        if isinstance(w, Gtk.Paned):
            s, e = w.get_start_child(), w.get_end_child()
            w.set_start_child(None)
            w.set_end_child(None)
            self._dismantle(s)
            self._dismantle(e)

    def _chain(self, groups: list[EditorGroup]) -> Gtk.Widget:
        if len(groups) == 1:
            return groups[0]
        p = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        p.set_start_child(groups[0])
        p.set_end_child(self._chain(groups[1:]))
        p.set_resize_start_child(True)
        p.set_resize_end_child(True)
        p.set_shrink_start_child(False)
        p.set_shrink_end_child(False)
        return p

    def _relayout(self) -> None:
        if self._root is not None:
            self.remove(self._root)
            self._dismantle(self._root)
        self._root = self._chain(self.groups)
        self.append(self._root)
        self._equalize_tries = 0
        idle_once(self._equalize)

    def _equalize(self) -> None:
        w = self._root
        n = len(self.groups)
        if n < 2:
            return
        if self.get_width() <= 0 and self._equalize_tries < 20:
            self._equalize_tries += 1
            timeout_once(50, self._equalize)
            return
        i = 0
        while isinstance(w, Gtk.Paned):
            width = w.get_width() or self.get_width()
            w.set_position(max(80, width // (n - i)))
            w = w.get_end_child()
            i += 1

    # ------------------------------------------------------------------ active editor

    def set_active(self, group: EditorGroup, view: EditorView | None) -> None:
        changed = group is not self.active_group
        if changed and self.active_group is not None:
            self.active_group.remove_css_class("focused")
        self.active_group = group
        group.add_css_class("focused")
        self.notify_active()

    def notify_active(self) -> None:
        self.ws.window.on_active_changed(self.ws)

    def active_view(self) -> TabContent | None:
        """The active group's active tab, whatever it shows."""
        return self.active_group.active if self.active_group else None

    def all_views(self) -> list[EditorView]:
        return [v for g in self.groups for v in g.views]

    def focus_group(self, n: int) -> None:
        """Focus the n-th group (0-based), creating it by splitting as VS Code
        does when it is just one past the last."""
        if n < len(self.groups):
            g = self.groups[n]
            if g.active is not None:
                g.activate(g.active)
            else:
                self.set_active(g, None)
                g.grab_focus()
        elif n == len(self.groups):
            v = self.active_view()
            self.split(v if v is not None and v.is_editor else None)

    # ------------------------------------------------------------------ opening

    def open_doc(self, doc, group: EditorGroup | None = None, preview: bool = False,
                 focus: bool = True) -> EditorView:
        group = group or self.active_group or self.groups[0]
        view = group.view_for_doc(doc)
        if view is not None:
            if not preview:
                group.pin(view)
            group.activate(view, focus=focus)
            return view
        index = None
        if preview:
            old = group.preview_view()
            if old is not None and not old.is_dirty():
                index = group.views.index(old)
                group.remove_view(old)
                if group not in self.groups:      # the group closed itself: fall back
                    group = self.active_group or self.groups[0]
                    index = None
        view = EditorView(group, doc)
        view.preview = preview
        group.add_view(view, index, focus=focus)
        return view

    def split(self, source: EditorView | None = None) -> EditorGroup:
        source = source or self.active_view()
        if source is not None and not source.is_editor:
            source = None
        base = source.group if source is not None else self.active_group
        idx = self.groups.index(base) + 1 if base in self.groups else len(self.groups)
        g = self.add_group(idx)
        if source is not None:
            view = EditorView(g, source.doc)
            g.add_view(view)
            line, col = source.cursor()
            view.go_to(line, col)
        else:
            self.set_active(g, None)
        return g

    def open_content(self, identity: str, factory, group: EditorGroup | None = None, preview: bool = False,
                     focus: bool = True) -> TabContent:
        """Show the content named ``identity`` in ``group``: activate it if
        it is already there, else build it with ``factory(group)``. A preview
        replaces the group's current preview tab, as for files."""
        group = group or self.active_group or self.groups[0]
        view = group.view_for_identity(identity)
        if view is not None:
            if not preview:
                group.pin(view)
            group.activate(view, focus=focus)
            return view
        index = None
        if preview:
            old = group.preview_view()
            if old is not None and not old.is_dirty():
                index = group.views.index(old)
                group.remove_view(old)
                if group not in self.groups:
                    group = self.active_group or self.groups[0]
                    index = None
        view = factory(group)
        view.preview = preview
        group.add_view(view, index, focus=focus)
        return view

    def group_right_of(self, group: EditorGroup) -> EditorGroup:
        """The group to the right of ``group``, created if there is none."""
        i = self.groups.index(group) if group in self.groups else len(self.groups) - 1
        if i + 1 < len(self.groups):
            return self.groups[i + 1]
        return self.add_group(i + 1)

    def refresh_tabs(self) -> None:
        for g in self.groups:
            for t in g.tabs.values():
                t.refresh()

    def clear(self) -> None:
        for g in list(self.groups):
            for v in list(g.views):
                g.detach_view(v)
                v.destroy_view()
        clear_box(self)
