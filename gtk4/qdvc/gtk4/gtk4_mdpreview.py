"""Markdown preview: a tab that renders a Markdown document natively (a
read-only Gtk.TextView with tags; tables, rules and images as embedded
widgets), updated as you type, as VS Code's preview is. Scrolling either
the editor or the preview scrolls the other to the same place: whichever
the user last scrolled, clicked or typed in leads, so the two never chase
each other. A preview to the side of its editor follows the active
Markdown editor: switching to another Markdown file's tab shows that file.
There is no web view and nothing is fetched: remote images show as their
alt text. Links open in the editor (files), scroll the preview (#headings)
or open in the browser (web addresses). Double-clicking the preview moves
the editor to that place. Its font and line spacing are preferences
(Styles.set_markdown_font).
"""

from __future__ import annotations

import os

from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango

from .. import markdown as M
from .gtk4_editor import TabContent
from .gtk4_util import Debouncer, esc, idle_once

HEADING_SCALE = {1: 1.9, 2: 1.5, 3: 1.25, 4: 1.1, 5: 1.0, 6: 0.92}
INDENT = 24
MAX_IMAGE_WIDTH = 760


class _PreviewTextView(Gtk.TextView):
    """Keeps embedded tables and images no wider than the text."""

    def __init__(self, preview):
        super().__init__()
        self.preview = preview

    def do_size_allocate(self, width, height, baseline):
        Gtk.TextView.do_size_allocate(self, width, height, baseline)
        if width != getattr(self, "_last_width", None):
            self._last_width = width
            self.preview.fit_children(width)


class MarkdownPreview(TabContent):
    icon_name = "cz-markdown-preview-symbolic"

    def __init__(self, group, doc):
        super().__init__(group, doc)
        self.add_css_class("cz-md")
        self.tv = _PreviewTextView(self)
        tv = self.tv
        tv.set_editable(False)
        tv.set_cursor_visible(False)
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        tv.set_left_margin(28)
        tv.set_right_margin(28)
        tv.set_top_margin(18)
        tv.set_bottom_margin(40)
        tv.add_css_class("cz-md-text")
        clamp = Adw.ClampScrollable(child=tv, maximum_size=900, tightening_threshold=700)
        self.scroller = Gtk.ScrolledWindow(child=clamp, hexpand=True, vexpand=True)
        self.append(self.scroller)

        self.buffer = tv.get_buffer()
        self.links: dict[Gtk.TextTag, str] = {}
        self.anchors: dict[str, Gtk.TextMark] = {}
        self.source_marks: list[tuple[int, Gtk.TextMark]] = []
        self.embedded: list[Gtk.Widget] = []
        self._textures: dict[tuple, Gdk.Texture] = {}
        self._tag_cache: dict[str, Gtk.TextTag] = {}
        self._dark = None
        self._sync_view = None
        self._sync_handler = 0
        self._applying = False          # while this preview sets one of the two scroll positions
        self._lead = "editor"           # the side the user last scrolled, clicked or typed in
        self._editor_controllers: list[tuple[Gtk.Widget, Gtk.EventController]] = []
        self.follows = True             # to the side of its editor: show the active Markdown editor's file

        click = Gtk.GestureClick()
        click.connect("released", self._on_click)
        tv.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        tv.add_controller(motion)

        self._render_soon = Debouncer(250, self.render)
        self._connect_doc()
        self._dark_handler = self.window.style_manager.connect("notify::dark", lambda *_a: self.render())
        pv = self.scroller.get_vadjustment()
        pv.connect("value-changed", lambda *_a: self._sync_from_preview())
        self._watch(self.scroller, "preview", self._preview_widgets())
        self.render()
        idle_once(self.attach_scroll_sync)

    def _connect_doc(self) -> None:
        doc = self.doc
        self._handler = doc.buffer.connect("changed", lambda *_a: self._render_soon())
        self._state = doc.connect("state-changed", lambda *_a: self.group.tab_for(self) and
                                  self.group.tab_for(self).refresh())

    def _disconnect_doc(self) -> None:
        for obj, hid in ((self.doc.buffer, self._handler), (self.doc, self._state)):
            try:
                obj.disconnect(hid)
            except TypeError:
                pass

    def show_doc(self, doc) -> None:
        """Preview ``doc`` instead (the active Markdown editor changed). If
        another tab in this group already previews it, that one comes to the
        front instead."""
        if doc is self.doc:
            return
        other = self.group.view_for_identity("mdpreview:" + (doc.path or doc.title))
        if other is not None and other is not self:
            self.group.activate(other, focus=False)
            return
        old = self.doc
        self._render_soon.cancel()
        self._disconnect_doc()
        self.detach_scroll_sync()
        self.doc = doc
        self._connect_doc()
        self._lead = "editor"
        self.render(keep_position=False)
        tab = self.group.tab_for(self)
        if tab is not None:
            tab.refresh()
        doc.ws.release_doc(old)
        doc.ws.refresh_tab_labels()
        idle_once(self.attach_scroll_sync)

    # ------------------------------------------------------------------ tab

    @property
    def identity(self) -> str:
        return "mdpreview:" + (self.doc.path or self.doc.title)

    def tab_title(self) -> str:
        return "Preview " + self.doc.title

    def tab_icon(self) -> str:
        return self.icon_name

    def focus(self) -> None:
        self.tv.grab_focus()

    def destroy_view(self) -> None:
        self._render_soon.cancel()
        self._disconnect_doc()
        try:
            self.window.style_manager.disconnect(self._dark_handler)
        except TypeError:
            pass
        self.detach_scroll_sync()

    # ------------------------------------------------------------------ tags

    def _colors(self) -> dict:
        dark = self.window.is_dark()
        return {
            "code_bg": "#2b2f36" if dark else "#eff1f3",
            "quote_fg": "#a8adb5" if dark else "#5e6670",
            "quote_bg": "#26292e" if dark else "#f6f7f8",
            "link": "#78aeed" if dark else "#1c71d8",
            "rule": "#4a4e55" if dark else "#d5d8dc",
            "html": "#9aa0a6" if dark else "#77767b",
        }

    def _reset_tags(self) -> None:
        table = self.buffer.get_tag_table()
        for tag in list(self._tag_cache.values()) + list(self.links):
            table.remove(tag)
        self._tag_cache.clear()
        self.links.clear()
        c = self._colors()
        self._c = c
        mk = self._make
        for level, scale in HEADING_SCALE.items():
            mk(f"h{level}", scale=scale, weight=Pango.Weight.BOLD if level > 1 else Pango.Weight.SEMIBOLD,
               pixels_above_lines=int(18 * scale) if level <= 2 else 12, pixels_below_lines=8 if level <= 2 else 4)
        mk("p", pixels_below_lines=10)
        mk("tight", pixels_below_lines=2)
        mk("emph", style=Pango.Style.ITALIC)
        mk("strong", weight=Pango.Weight.BOLD)
        mk("strike", strikethrough=True)
        mk("code", family="monospace", background=c["code_bg"], scale=0.92)
        mk("codeblock", family="monospace", paragraph_background=c["code_bg"], scale=0.92,
           pixels_above_lines=0, pixels_below_lines=0, wrap_mode=Gtk.WrapMode.CHAR)
        mk("codeblock-first", pixels_above_lines=8)
        mk("codeblock-last", pixels_below_lines=14)
        mk("quote", foreground=c["quote_fg"], paragraph_background=c["quote_bg"])
        # A paragraph background also covers the paragraph's pixels above and
        # below, so the rule is a one-pixel-ish line between two spacer lines.
        mk("rule", paragraph_background=c["rule"], scale=0.12, pixels_above_lines=0, pixels_below_lines=0)
        mk("rule-space", scale=0.6, pixels_above_lines=0, pixels_below_lines=0)
        mk("html", family="monospace", foreground=c["html"], scale=0.9)
        mk("dim", foreground=c["html"])

    def _make(self, name: str, **props) -> Gtk.TextTag:
        tag = self.buffer.create_tag(None, **props)
        self._tag_cache[name] = tag
        return tag

    def _tag(self, name: str) -> Gtk.TextTag:
        return self._tag_cache[name]

    def _margin(self, px: int, hang: int = 0) -> Gtk.TextTag:
        key = f"margin-{px}-{hang}"
        tag = self._tag_cache.get(key)
        if tag is None:
            tag = self._make(key, left_margin=28 + px, indent=-hang)
        return tag

    def _link_tag(self, url: str) -> Gtk.TextTag:
        tag = self.buffer.create_tag(None, foreground=self._c["link"], underline=Pango.Underline.SINGLE)
        self.links[tag] = url
        return tag

    # ------------------------------------------------------------------ rendering

    def render(self, keep_position: bool = True) -> None:
        text = self.doc.text()
        vadj = self.scroller.get_vadjustment()
        pos = vadj.get_value() if keep_position else 0
        blocks = M.parse(text)
        buf = self.buffer
        self.embedded = []          # the buffer removes anchored widgets with their anchors
        buf.set_text("")
        for _line, mark in self.source_marks:
            buf.delete_mark(mark)
        for mark in self.anchors.values():
            buf.delete_mark(mark)
        self.source_marks = []
        self.anchors = {}
        self._reset_tags()
        self._first = True
        for b in blocks:
            self._block(b, [], 0, tight=False)
        # Drop the trailing newline the last block added.
        end = buf.get_end_iter()
        start = end.copy()
        if start.backward_char() and start.get_char() == "\n":
            buf.delete(start, end)
        if not blocks:
            buf.insert_with_tags(buf.get_end_iter(), "Nothing to preview yet.", self._tag("dim"))
        def restore():
            self._applying = True
            vadj.set_value(min(pos, vadj.get_upper() - vadj.get_page_size()))
            self._applying = False
            if not keep_position:
                self._sync_from_editor()
        idle_once(restore)
        self.fit_children(self.tv.get_width())

    def _end(self) -> Gtk.TextIter:
        return self.buffer.get_end_iter()

    def _insert(self, text: str, tags: list) -> None:
        if text:
            self.buffer.insert_with_tags(self._end(), text, *tags)

    def _mark_source(self, line: int) -> None:
        mark = self.buffer.create_mark(None, self._end(), True)
        self.source_marks.append((line, mark))

    def _block(self, b: M.Block, ctx: list, indent: int, tight: bool, prefix: str = "") -> None:
        self._mark_source(b.line)
        margin = self._margin(indent)
        spacing = self._tag("tight") if tight else self._tag("p")
        if b.kind == "heading":
            self.anchors[b.anchor] = self.buffer.create_mark(None, self._end(), True)
            tags = ctx + [margin, self._tag(f"h{min(6, b.level)}")]
            self._inlines(b.inlines, tags)
            self._insert("\n", tags)
        elif b.kind == "paragraph":
            tags = ctx + [margin, spacing]
            if prefix:
                hang_tags = ctx + [self._margin(indent, 18), spacing]
                self._insert(prefix, hang_tags)
                tags = hang_tags
            self._inlines(b.inlines, tags)
            self._insert("\n", tags)
        elif b.kind == "code":
            if prefix:
                self._insert(prefix.rstrip() + "\n", ctx + [margin, self._tag("tight")])
            lines = b.text.split("\n") or [""]
            cmargin = self._margin(indent + 12)
            for i, line in enumerate(lines):
                tags = ctx + [cmargin, self._tag("codeblock")]
                if i == 0:
                    tags.append(self._tag("codeblock-first"))
                if i == len(lines) - 1:
                    tags.append(self._tag("codeblock-last"))
                self._insert((line or " ") + "\n", tags)
        elif b.kind == "quote":
            qctx = ctx + [self._tag("quote")]
            if prefix:
                self._insert(prefix.rstrip() + "\n", ctx + [margin, self._tag("tight")])
            for child in b.children:
                self._block(child, qctx, indent + 16, tight)
        elif b.kind == "list":
            n = b.start
            for item in b.children:
                if item.checked is not None:
                    bullet = "☑ " if item.checked else "☐ "
                elif b.ordered:
                    bullet = f"{n}. "
                else:
                    bullet = ("•", "◦", "▪")[min(2, b.level)] + "  "
                n += 1
                self._mark_source(item.line)
                children = item.children or [M.Block("paragraph", item.line)]
                for k, child in enumerate(children):
                    self._block(child, ctx, indent + INDENT, b.tight, bullet if k == 0 else "")
        elif b.kind == "hr":
            self._insert("\n", ctx + [margin, self._tag("rule-space")])
            self._insert("\u200b\n", ctx + [margin, self._tag("rule")])
            self._insert("\n", ctx + [margin, self._tag("rule-space")])
        elif b.kind == "table":
            self._table(b, ctx + [margin, spacing])
        elif b.kind == "html":
            self._insert(b.text + "\n", ctx + [margin, spacing, self._tag("html")])

    def _inlines(self, nodes: list[M.Inline], tags: list) -> None:
        for nd in nodes:
            k = nd.kind
            if k == "text":
                self._insert(nd.text, tags)
            elif k == "code":
                self._insert(nd.text, tags + [self._tag("code")])
            elif k in ("emph", "strong", "strike"):
                self._inlines(nd.children, tags + [self._tag(k)])
            elif k == "link":
                self._inlines(nd.children, tags + [self._link_tag(nd.url)])
            elif k == "image":
                self._image(nd, tags)
            elif k == "break":
                self._insert("\u2028", tags)
            elif k == "softbreak":
                self._insert(" ", tags)
            elif k == "html":
                self._insert(nd.text, tags + [self._tag("html")])

    def _image(self, nd: M.Inline, tags: list) -> None:
        url = nd.url
        local = None
        if url and "://" not in url and not url.startswith(("data:", "mailto:")):
            base = os.path.dirname(self.doc.path) if self.doc.path else (self.doc.ws.root or "")
            local = os.path.normpath(os.path.join(base, url.split("#")[0].split("?")[0]))
        texture = self._texture(local) if local and os.path.isfile(local) else None
        if texture is None:
            self._insert(f"[image: {nd.text or os.path.basename(url)}]", tags + [self._tag("dim")])
            return
        anchor = self.buffer.create_child_anchor(self._end())
        pic = Gtk.Picture.new_for_paintable(texture)
        pic.set_can_shrink(True)
        pic.set_content_fit(Gtk.ContentFit.SCALE_DOWN)
        pic.set_tooltip_text(nd.text or url)
        pic._natural = (texture.get_width(), texture.get_height())
        self.tv.add_child_at_anchor(pic, anchor)
        self.embedded.append(pic)
        self._apply_tags_back(1, tags)

    def _apply_tags_back(self, n: int, tags: list) -> None:
        end = self._end()
        start = end.copy()
        start.backward_chars(n)
        for t in tags:
            self.buffer.apply_tag(t, start, end)

    def _texture(self, path: str):
        """The image scaled once to at most MAX_IMAGE_WIDTH (a Gtk.Picture
        loaded from a file asks for the full image size; Cursed Knowledge)."""
        try:
            key = (path, os.path.getmtime(path))
        except OSError:
            return None
        if key in self._textures:
            return self._textures[key]
        try:
            pb = GdkPixbuf.Pixbuf.new_from_file(path)
            if pb.get_width() > MAX_IMAGE_WIDTH:
                h = max(1, pb.get_height() * MAX_IMAGE_WIDTH // pb.get_width())
                pb = pb.scale_simple(MAX_IMAGE_WIDTH, h, GdkPixbuf.InterpType.BILINEAR)
            tex = Gdk.Texture.new_for_pixbuf(pb)
        except GLib.Error:
            return None
        self._textures[key] = tex
        return tex

    def _table(self, b: M.Block, tags: list) -> None:
        grid = Gtk.Grid()
        grid.add_css_class("cz-md-table")
        rows = [b.header] + b.rows
        for r, row in enumerate(rows):
            for col, cell in enumerate(row):
                lab = Gtk.Label(xalign={"right": 1.0, "center": 0.5}.get(b.aligns[col] if col < len(b.aligns) else "",
                                                                          0.0))
                lab.set_markup(_markup(cell))
                # No wrapping: a wrapping label is measured very tall at the narrow
                # width the text view allocates first. Wide tables scroll sideways.
                lab.set_selectable(True)
                lab.add_css_class("cz-md-cell")
                if r == 0:
                    lab.add_css_class("cz-md-head")
                lab.connect("activate-link", lambda _l, uri: (self.open_link(uri), True)[1])
                grid.attach(lab, col, r, 1, 1)
        sw = Gtk.ScrolledWindow(child=grid)
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        sw.set_propagate_natural_width(True)
        sw.set_propagate_natural_height(True)
        sw._is_table = True
        anchor = self.buffer.create_child_anchor(self._end())
        self.tv.add_child_at_anchor(sw, anchor)
        self.embedded.append(sw)
        self._apply_tags_back(1, tags)
        self._insert("\n", tags)

    def fit_children(self, width: int) -> None:
        avail = max(120, min(width, 900) - 80)
        for w in self.embedded:
            if getattr(w, "_is_table", False):
                # The text view gives an embedded widget its minimum width, and a
                # scrolled window's minimum is tiny: ask for the table's natural
                # width (up to the space there is) as the minimum.
                _m, nat, _b, _b2 = w.get_child().measure(Gtk.Orientation.HORIZONTAL, -1)
                w.set_max_content_width(avail)
                w.set_min_content_width(min(nat, avail))
            elif hasattr(w, "_natural"):
                nw, nh = w._natural
                if nw > avail:
                    w.set_size_request(avail, max(1, nh * avail // nw))
                else:
                    w.set_size_request(nw, nh)

    # ------------------------------------------------------------------ links and clicks

    def _iter_at(self, x: float, y: float):
        bx, by = self.tv.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, int(x), int(y))
        ok, it = self.tv.get_iter_at_location(bx, by)
        return it if ok else None

    def _link_at(self, it) -> str | None:
        if it is None:
            return None
        for tag in it.get_tags():
            if tag in self.links:
                return self.links[tag]
        return None

    def _on_motion(self, _ctl, x, y):
        url = self._link_at(self._iter_at(x, y))
        self.tv.set_cursor_from_name("pointer" if url else "text")

    def _on_click(self, gesture, n_press, x, y):
        if self.buffer.get_has_selection():
            return
        it = self._iter_at(x, y)
        if n_press == 2 and it is not None:
            self.reveal_source(it.get_offset())
            return
        url = self._link_at(it)
        if url:
            self.open_link(url)

    def open_link(self, url: str) -> None:
        if url.startswith("#"):
            mark = self.anchors.get(url[1:].lower())
            if mark is not None:
                self.tv.scroll_to_mark(mark, 0.0, True, 0.0, 0.0)
            return
        if "://" in url or url.startswith("mailto:"):
            Gtk.UriLauncher.new(url).launch(self.window, None, None, None)
            return
        path, _, frag = url.partition("#")
        base = os.path.dirname(self.doc.path) if self.doc.path else (self.doc.ws.root or "")
        target = os.path.normpath(os.path.join(base, path))
        if os.path.isdir(target):
            self.doc.ws.reveal_in_explorer(target)
        elif os.path.exists(target):
            self.doc.ws.open_file(target)
        else:
            self.window.toast(f"“{path}” doesn't exist.")

    def reveal_source(self, offset: int) -> None:
        line = 0
        for src, mark in self.source_marks:
            if self.buffer.get_iter_at_mark(mark).get_offset() <= offset:
                line = src
            else:
                break
        v = self._editor()
        if v is not None:
            v.group.activate(v)
            v.go_to(line, 0)

    # ------------------------------------------------------------------ scroll sync

    def _editor(self):
        best = None
        for v in self.group.area.all_views():
            if v.is_editor and v.doc is self.doc:
                if v.group is not self.group and v.group.active is v:
                    return v
                best = best or v
        return best

    def _preview_widgets(self) -> list:
        """The preview's own widgets whose use makes the preview lead."""
        return [self.scroller.get_vscrollbar(), self.tv]

    def _watch(self, scrolled: Gtk.ScrolledWindow, lead: str, others: list, keep=None) -> None:
        """Make ``lead`` the leading side whenever the user scrolls
        ``scrolled`` or clicks or types in it or in ``others``."""
        def set_lead(*_a):
            self._lead = lead
        controllers = []
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll-begin", set_lead)
        wheel.connect("scroll", lambda *_a: (set_lead(), False)[1])
        controllers.append((scrolled, wheel))
        for w in others:
            if w is None:
                continue
            click = Gtk.GestureClick(button=0)
            click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            click.connect("pressed", set_lead)
            keys = Gtk.EventControllerKey()
            keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            keys.connect("key-pressed", lambda *_a: (set_lead(), False)[1])
            controllers += [(w, click), (w, keys)]
        for w, c in controllers:
            w.add_controller(c)
        if keep is not None:
            keep.extend(controllers)

    def attach_scroll_sync(self) -> None:
        v = self._editor()
        if v is self._sync_view:
            return
        self.detach_scroll_sync()
        if v is None:
            return
        adj = v.scrolled.get_vadjustment()
        self._sync_view = v
        self._sync_adj = adj
        self._sync_handler = adj.connect("value-changed", lambda *_a: self._sync_from_editor())
        self._watch(v.scrolled, "editor", [v.view, v.minimap, v.scrolled.get_vscrollbar()],
                    keep=self._editor_controllers)

    def detach_scroll_sync(self) -> None:
        if self._sync_handler:
            try:
                self._sync_adj.disconnect(self._sync_handler)
            except TypeError:
                pass
        for w, c in self._editor_controllers:
            w.remove_controller(c)
        self._editor_controllers = []
        self._sync_handler = 0
        self._sync_view = None

    def _marks(self) -> list[tuple[int, float]]:
        """(source line, y in the preview) for each block, in order."""
        return [(line, self._mark_y(mark)) for line, mark in self.source_marks]

    def _sync_from_editor(self) -> None:
        v = self._sync_view
        if self._applying or self._lead != "editor" or v is None or not self.source_marks or v.get_root() is None:
            return
        adj = self._sync_adj
        it, _top = v.view.get_line_at_y(int(adj.get_value()))
        top_line = it.get_line()
        before, after = _bracket(self._marks(), top_line, key=0)
        y = before[1]
        if after is not None and after[0] > before[0]:
            frac = (top_line - before[0]) / (after[0] - before[0])
            y = before[1] + (after[1] - before[1]) * max(0.0, min(1.0, frac))
        pv = self.scroller.get_vadjustment()
        if adj.get_value() <= 0:
            y = 0
        elif adj.get_value() >= adj.get_upper() - adj.get_page_size() - 1:
            y = pv.get_upper()                   # the editor's end: the preview's end
        self._set(pv, y)

    def _sync_from_preview(self) -> None:
        v = self._sync_view
        if self._applying or self._lead != "preview" or v is None or not self.source_marks or \
                v.get_root() is None:
            return
        pv = self.scroller.get_vadjustment()
        y = pv.get_value()
        before, after = _bracket(self._marks(), y, key=1)
        line = float(before[0])
        if after is not None and after[1] > before[1]:
            frac = (y - before[1]) / (after[1] - before[1])
            line = before[0] + (after[0] - before[0]) * max(0.0, min(1.0, frac))
        adj = self._sync_adj
        if y <= 0:
            target = 0
        elif y >= pv.get_upper() - pv.get_page_size() - 1:
            target = adj.get_upper()
        else:
            b = v.view.get_buffer()
            whole = int(line)
            ok, it = b.get_iter_at_line(whole)
            if not ok:
                it = b.get_end_iter()
            y0, h0 = v.view.get_line_yrange(it)
            target = y0 + h0 * (line - whole)
        self._set(adj, target)

    def _set(self, adj: Gtk.Adjustment, value: float) -> None:
        self._applying = True
        try:
            adj.set_value(max(0, min(value, adj.get_upper() - adj.get_page_size())))
        finally:
            self._applying = False

    def _mark_y(self, mark) -> float:
        rect = self.tv.get_iter_location(self.buffer.get_iter_at_mark(mark))
        return rect.y


def _bracket(points: list[tuple], value: float, key: int):
    """The last point whose ``key`` field is at or before ``value`` (or the
    first point), and the point after it (or None)."""
    before = points[0]
    for i, p in enumerate(points):
        if p[key] <= value:
            before = p
        else:
            return before, p
    return before, None


def _markup(nodes: list[M.Inline]) -> str:
    """Pango markup for inlines inside a table cell."""
    out = []
    for nd in nodes:
        k = nd.kind
        if k == "text":
            out.append(esc(nd.text))
        elif k == "code":
            out.append(f"<tt>{esc(nd.text)}</tt>")
        elif k == "emph":
            out.append(f"<i>{_markup(nd.children)}</i>")
        elif k == "strong":
            out.append(f"<b>{_markup(nd.children)}</b>")
        elif k == "strike":
            out.append(f"<s>{_markup(nd.children)}</s>")
        elif k == "link":
            out.append(f'<a href="{esc(nd.url)}">{_markup(nd.children)}</a>')
        elif k == "image":
            out.append(esc(f"[image: {nd.text}]"))
        elif k in ("break", "softbreak"):
            out.append(" ")
        elif k == "html":
            out.append(esc(nd.text))
    return "".join(out)


def open_preview(ws, doc, side: bool = True, focus: bool = False):
    """Open the preview of ``doc``: to the side (the next group, created if
    needed) by default, as VS Code's "Open Preview to the Side"."""
    area = ws.area
    src = None
    for v in area.all_views():
        if v.is_editor and v.doc is doc and v.group is area.active_group:
            src = v
    group = area.group_right_of(src.group if src is not None else area.active_group) if side \
        else area.active_group
    view = area.open_content("mdpreview:" + (doc.path or doc.title), lambda g: MarkdownPreview(g, doc),
                             group, preview=False, focus=focus)
    if src is not None and not focus:
        idle_once(src.focus)
    idle_once(view.attach_scroll_sync)
    return view

