"""Source Control: the third view of the side bar, as in VS Code.

Shows the branch, a commit message box, and the repository's changes in
three groups (Merge Changes, Staged Changes, Changes). Files can be staged,
unstaged and discarded one by one or all at once; clicking a file shows its
diff, double-clicking opens it. Commit commits what is staged (or, if
nothing is, offers to stage everything first, as VS Code does); Commit
(Amend) rewrites the last commit. Nothing here fetches, pulls or pushes.
"""

from __future__ import annotations

import os

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from .. import gitcore as G
from .gtk4_diffview import open_file_changes
from .gtk4_util import action_group, file_icon_name, hbox, icon_button, label, menu, popup_menu, vbox

GROUPS = (("conflicts", "Merge Changes"), ("staged", "Staged Changes"), ("changes", "Changes"))


class ScmItem(GObject.Object):
    def __init__(self, kind: str, title: str = "", entry: G.Entry | None = None, group: str = ""):
        super().__init__()
        self.kind = kind          # group | file
        self.title = title
        self.entry = entry
        self.group = group        # conflicts staged changes
        self.children = Gio.ListStore(item_type=ScmItem) if kind == "group" else None


class ScmPanel(Gtk.Box):
    def __init__(self, ws):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.ws = ws
        self.window = ws.window
        self.repo = ws.git

        header = hbox(0, "cz-section-header")
        header.append(label("SOURCE CONTROL", hexpand=True))
        header.append(icon_button("object-select-symbolic", "Commit (Ctrl+Enter)", on_click=self.commit))
        header.append(icon_button("view-refresh-symbolic", "Refresh", on_click=self.repo.refresh_now))
        more = Gtk.MenuButton(icon_name="view-more-symbolic")
        more.add_css_class("flat")
        more.set_tooltip_text("More Actions")
        more.set_menu_model(menu(
            [("Commit", "scm.commit"), ("Commit (Amend)", "scm.amend")],
            [("Stage All Changes", "scm.stage-all"), ("Unstage All Changes", "scm.unstage-all"),
             ("Discard All Changes…", "scm.discard-all")],
            [("Show Git History", "scm.history")]))
        header.append(more)
        action_group(self, "scm", {
            "commit": self.commit, "amend": lambda: self.commit(amend=True),
            "stage-all": self.repo.stage_all, "unstage-all": self.repo.unstage_all,
            "discard-all": self.discard_all, "history": lambda: self.ws.show_rightbar(history=True),
        })
        self.append(header)

        self.stack = Gtk.Stack(vexpand=True)
        self.append(self.stack)

        # Not a repository
        page = Adw.StatusPage(icon_name="cz-scm-symbolic", title="No Repository",
                              description="This folder isn't in a Git repository.")
        page.add_css_class("compact")
        self.init_button = Gtk.Button(label="Initialize Repository", halign=Gtk.Align.CENTER)
        self.init_button.add_css_class("pill")
        self.init_button.connect("clicked", lambda *_a: self.repo.init_repository())
        page.set_child(self.init_button)
        self.norepo = page
        self.stack.add_named(page, "norepo")

        # The repository
        body = vbox(0)
        form = vbox(4, "cz-scm-form")
        self.message = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False)
        self.message.add_css_class("cz-commit-message")
        self.message.set_top_margin(4)
        self.message.set_bottom_margin(4)
        self.message.set_left_margin(6)
        self.message.set_right_margin(6)
        msg_scroll = Gtk.ScrolledWindow(child=self.message)
        msg_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        msg_scroll.set_min_content_height(52)
        msg_scroll.set_max_content_height(160)
        msg_scroll.set_propagate_natural_height(True)
        msg_scroll.add_css_class("cz-commit-frame")
        overlay = Gtk.Overlay(child=msg_scroll)
        self.placeholder = label("", "cz-placeholder", xalign=0.0, ellipsize=True)
        self.placeholder.set_valign(Gtk.Align.START)
        self.placeholder.set_margin_start(8)
        self.placeholder.set_margin_top(5)
        self.placeholder.set_can_target(False)
        overlay.add_overlay(self.placeholder)
        form.append(overlay)
        self.message.get_buffer().connect("changed", lambda *_a: self._update_placeholder())
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_message_key)
        self.message.add_controller(keys)
        row = hbox(0, "linked")
        self.commit_button = Gtk.Button(label="Commit", hexpand=True)
        self.commit_button.add_css_class("suggested-action")
        self.commit_button.connect("clicked", lambda *_a: self.commit())
        row.append(self.commit_button)
        amend = Gtk.MenuButton(icon_name="pan-down-symbolic")
        amend.add_css_class("suggested-action")
        amend.set_menu_model(menu([("Commit", "scm.commit"), ("Commit (Amend)", "scm.amend")],
                                  [("Stage All Changes", "scm.stage-all")]))
        row.append(amend)
        form.append(row)
        self.branch_label = label("", "cz-scm-branch", ellipsize=True)
        form.append(self.branch_label)
        body.append(form)

        self.root_store = Gio.ListStore(item_type=ScmItem)
        self.tree = Gtk.TreeListModel.new(self.root_store, False, True,
                                          lambda it: it.children if it.kind == "group" else None)
        self.selection = Gtk.SingleSelection(model=self.tree, autoselect=False, can_unselect=True)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        factory.connect("unbind", lambda _f, item: item.get_child().set_list_row(None))
        self.list = Gtk.ListView(model=self.selection, factory=factory)
        self.list.add_css_class("cz-tree")
        self.list.add_css_class("cz-scm-list")
        self.list.connect("activate", self._on_activate)
        body.append(Gtk.ScrolledWindow(child=self.list, vexpand=True))
        self.empty = label("No changes.", "dim-label", xalign=0.5)
        self.empty.set_margin_top(12)
        body.append(self.empty)
        self.stack.add_named(body, "repo")

        self._row_widgets: dict[int, Gtk.TreeExpander] = {}
        self.repo.connect("changed", lambda *_a: self.refresh())
        self._groups: dict[str, ScmItem] = {}
        self._update_placeholder()
        self.refresh()

    # ------------------------------------------------------------------ model

    def refresh(self) -> None:
        repo = self.repo
        if not repo.is_repo:
            self.stack.set_visible_child_name("norepo")
            if repo.error:
                self.norepo.set_title("Git Unavailable")
                self.norepo.set_description(repo.error)
                self.init_button.set_visible(False)
            else:
                self.norepo.set_title("No Repository" if repo.detected else "Looking for a Repository…")
                self.norepo.set_description("This folder isn't in a Git repository." if repo.detected else "")
                self.init_button.set_visible(repo.detected and bool(self.ws.root))
            return
        self.stack.set_visible_child_name("repo")
        st = repo.status
        if st is None:
            return
        groups = {"conflicts": st.conflicts, "staged": st.staged, "changes": st.unstaged}
        wanted = [k for k, _t in GROUPS if groups[k]]
        # Keep the group items (and so their expansion) when they stay.
        current = [self.root_store.get_item(i).group for i in range(self.root_store.get_n_items())]
        if current != wanted:
            items = []
            for k, title in GROUPS:
                if k in wanted:
                    item = self._groups.get(k) or ScmItem("group", title, group=k)
                    self._groups[k] = item
                    items.append(item)
            self.root_store.splice(0, self.root_store.get_n_items(), items)
        for k in wanted:
            g = self._groups[k]
            entries = sorted(groups[k], key=lambda e: e.path.lower())
            old = [(g.children.get_item(i).entry.path, g.children.get_item(i).entry.x,
                    g.children.get_item(i).entry.y, g.children.get_item(i).entry.kind)
                   for i in range(g.children.get_n_items())]
            new = [(e.path, e.x, e.y, e.kind) for e in entries]
            if old != new:
                g.children.splice(0, g.children.get_n_items(), [ScmItem("file", entry=e, group=k) for e in entries])
            g.title_count = len(entries)
        self.empty.set_visible(not wanted)
        # Re-bind the group rows so their counts update.
        n = self.root_store.get_n_items()
        for i in range(n):
            item = self.root_store.get_item(i)
            exp = self._row_widgets.get(id(item))
            # Rows are recycled: only refill one still showing this group.
            if exp is not None and exp.get_list_row() is not None and exp.get_list_row().get_item() is item:
                self._fill_row(exp, item)
        branch = st.branch or (st.oid[:8] + " (detached)" if st.oid else "no commits yet")
        ab = ""
        if st.upstream:
            ab = f" · ↑{st.ahead} ↓{st.behind} {st.upstream}"
        self.branch_label.set_text(f"On {branch}{ab}")
        self.branch_label.set_tooltip_text("Ahead/behind counts are from the last time this repository was "
                                           "fetched outside the app; the app itself never fetches.")
        self._update_placeholder()

    # ------------------------------------------------------------------ rows

    def _setup(self, _f, item: Gtk.ListItem) -> None:
        exp = Gtk.TreeExpander()
        box = hbox(5)
        icon = Gtk.Image(pixel_size=14)
        name = label("", ellipsize=True)
        name.set_hexpand(False)
        detail = label("", "cz-file-dir", ellipsize=True, hexpand=True)
        actions = hbox(0, "cz-row-actions")
        letter = label("", "cz-git-letter", xalign=0.5)
        letter.set_width_chars(2)
        for w in (icon, name, detail, actions, letter):
            box.append(w)
        exp.set_child(box)
        exp._parts = (icon, name, detail, actions, letter)
        item.set_child(exp)
        # The row's buttons appear on hover (as in VS Code), so the name and
        # folder get the room the rest of the time.
        actions.set_visible(False)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_a: actions.set_visible(True))
        motion.connect("leave", lambda *_a: actions.set_visible(False))
        exp.add_controller(motion)
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._on_pressed, item)
        exp.add_controller(click)

    def _bind(self, _f, item: Gtk.ListItem) -> None:
        exp = item.get_child()
        row = item.get_item()
        exp.set_list_row(row)
        obj = row.get_item()
        self._row_widgets[id(obj)] = exp
        self._fill_row(exp, obj)

    def _fill_row(self, exp, obj: ScmItem) -> None:
        icon, name, detail, actions, letter = exp._parts
        child = actions.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            actions.remove(child)
            child = nxt
        for c in list(letter.get_css_classes()):
            if c.startswith("cz-git-") and c != "cz-git-letter":
                letter.remove_css_class(c)
        if obj.kind == "group":
            icon.set_visible(False)
            name.set_markup(f"<b>{GLib.markup_escape_text(obj.title)}</b>")
            detail.set_text("")
            n = obj.children.get_n_items()
            letter.set_text(str(n))
            letter.add_css_class("cz-git-count")
            g = obj.group
            if g == "staged":
                actions.append(self._row_button("list-remove-symbolic", "Unstage All Changes",
                                                self.repo.unstage_all))
            elif g == "changes":
                actions.append(self._row_button("edit-undo-symbolic", "Discard All Changes", self.discard_all))
                actions.append(self._row_button("list-add-symbolic", "Stage All Changes", self.repo.stage_all))
            elif g == "conflicts":
                actions.append(self._row_button("list-add-symbolic", "Stage All Resolved",
                                                lambda: self.repo.stage([e.entry.path for e in self._items(obj)])))
            exp.set_tooltip_text(None)
            return
        e = obj.entry
        icon.set_visible(True)
        icon.set_from_icon_name(file_icon_name(e.path))
        name.set_text(os.path.basename(e.path))
        d = os.path.dirname(e.path)
        if e.kind == "renamed" and e.orig:
            d = f"{d} ← {e.orig}" if d else f"← {e.orig}"
        detail.set_text(d)
        staged = obj.group == "staged"
        lt = e.letter(staged)
        letter.set_text(lt)
        letter.add_css_class({"M": "cz-git-M", "A": "cz-git-A", "U": "cz-git-U", "D": "cz-git-D", "R": "cz-git-A",
                              "!": "cz-git-C"}.get(lt, "cz-git-M"))
        actions.append(self._row_button("document-open-symbolic", "Open File", lambda: self.open_file(e)))
        if staged:
            actions.append(self._row_button("list-remove-symbolic", "Unstage Changes",
                                            lambda: self.repo.unstage([e.path])))
        else:
            actions.append(self._row_button("edit-undo-symbolic", "Discard Changes", lambda: self.discard([e])))
            actions.append(self._row_button("list-add-symbolic", "Stage Changes", lambda: self.repo.stage([e.path])))
        exp.set_tooltip_text(f"{e.path} · {_describe(e, staged)}")

    def _row_button(self, icon, tooltip, fn) -> Gtk.Button:
        b = icon_button(icon, tooltip, on_click=fn)
        b.set_valign(Gtk.Align.CENTER)
        return b

    def _items(self, group: ScmItem) -> list[ScmItem]:
        return [group.children.get_item(i) for i in range(group.children.get_n_items())]

    def _on_pressed(self, gesture, n_press, x, y, list_item):
        obj = list_item.get_item().get_item() if list_item.get_item() else None
        if obj is None:
            return
        button = gesture.get_current_button()
        if obj.kind == "group":
            if button == 1:
                row = list_item.get_item()
                row.set_expanded(not row.get_expanded())
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            return
        self.selection.set_selected(list_item.get_position())
        if button == 1:
            if n_press == 2:
                self.open_file(obj.entry)
            else:
                self.open_changes(obj, focus=False)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        elif button == 3:
            e = obj.entry
            staged = obj.group == "staged"
            self._menu_target = obj
            action_group(gesture.get_widget(), "row", {
                "changes": lambda: self.open_changes(obj),
                "open": lambda: self.open_file(e),
                "stage": lambda: self.repo.stage([e.path]),
                "unstage": lambda: self.repo.unstage([e.path]),
                "discard": lambda: self.discard([e]),
                "copy": lambda: self.window.copy_path(self.repo.abs(e.path)),
                "reveal": lambda: self.ws.reveal_in_explorer(self.repo.abs(e.path)),
            })
            first = [("Open Changes", "row.changes"), ("Open File", "row.open")]
            second = [("Unstage Changes", "row.unstage")] if staged else \
                [("Stage Changes", "row.stage"), ("Discard Changes…", "row.discard")]
            popup_menu(gesture.get_widget(), menu(first, second, [("Copy Path", "row.copy"),
                                                                 ("Reveal in Explorer", "row.reveal")]), x, y)
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def _on_activate(self, _list, pos):
        row = self.tree.get_row(pos)
        if row is None:
            return
        obj = row.get_item()
        if obj.kind == "group":
            row.set_expanded(not row.get_expanded())
        else:
            self.open_changes(obj)

    # ------------------------------------------------------------------ actions

    def open_changes(self, obj: ScmItem, focus: bool = True) -> None:
        e = obj.entry
        open_file_changes(self.ws, e.path, staged=obj.group == "staged", untracked=e.kind == "untracked",
                          preview=True, focus=focus)

    def open_file(self, e: G.Entry) -> None:
        path = self.repo.abs(e.path)
        if os.path.exists(path):
            self.ws.open_file(path)
        else:
            self.window.toast(f"“{e.path}” was deleted.")

    def discard(self, entries: list[G.Entry]) -> None:
        tracked = [e.path for e in entries if e.kind != "untracked"]
        untracked = [e.path for e in entries if e.kind == "untracked"]
        what = os.path.basename(entries[0].path) if len(entries) == 1 else f"{len(entries)} files"
        body = "Your changes will be lost."
        if untracked:
            body = "New files are moved to the Trash; changes to other files are lost."

        def do(ok):
            if not ok:
                return
            for rel in untracked:
                try:
                    Gio.File.new_for_path(self.repo.abs(rel)).trash(None)
                except GLib.Error as err:
                    self.window.toast(f"Couldn't move “{rel}” to the Trash: {err.message}")
            if tracked:
                self.repo.discard(tracked)
            else:
                self.repo.refresh_now()
        self.window.confirm(f"Discard Changes in {what}?", body, "Discard", do, destructive=True)

    def discard_all(self) -> None:
        st = self.repo.status
        if st is not None and st.unstaged:
            self.discard(st.unstaged)

    def _message_text(self) -> str:
        b = self.message.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), False)

    def commit(self, amend: bool = False) -> None:
        repo = self.repo
        st = repo.status
        if not repo.is_repo or st is None:
            return
        msg = self._message_text()
        if not amend and not msg.strip():
            self.window.toast("Enter a commit message first.")
            self.message.grab_focus()
            return

        def done(res):
            if res.ok:
                self.message.get_buffer().set_text("")
                first = msg.strip().split("\n")[0] if msg.strip() else "the last commit"
                self.window.toast(("Amended " if amend else "Committed ") + f"“{first[:60]}”")
            else:
                self.window.show_error("Commit Failed", res.message())

        def go():
            repo.commit(msg, amend=amend, then=done)

        if not amend and not st.staged:
            if not st.unstaged:
                self.window.toast("There are no changes to commit.")
                return
            self.window.confirm("Stage All Changes and Commit?",
                                "There are no staged changes. Stage all your changes and commit them directly?",
                                "Stage and Commit", lambda ok: ok and repo.stage_all(lambda r: r.ok and go()))
            return
        if st.conflicts:
            self.window.toast("Resolve and stage the merge conflicts first.")
            return
        go()

    def amend_prefill(self) -> None:
        if not self._message_text().strip():
            self.repo.last_message(lambda text: self.message.get_buffer().set_text(text))

    # ------------------------------------------------------------------ message box

    def _update_placeholder(self) -> None:
        st = self.repo.status
        branch = st.branch if st and st.branch else "HEAD"
        self.placeholder.set_text(f"Message (Ctrl+Enter to commit on “{branch}”)")
        self.placeholder.set_visible(not self._message_text())

    def _on_message_key(self, _ctl, keyval, _code, state):
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and state & Gdk.ModifierType.CONTROL_MASK:
            self.commit()
            return True
        return False

    def focus(self) -> None:
        self.message.grab_focus()


def _describe(e: G.Entry, staged: bool) -> str:
    if e.kind == "untracked":
        return "Untracked"
    if e.kind == "unmerged":
        return "Conflict"
    code = e.x if staged else e.y
    return {"M": "Modified", "T": "Type changed", "A": "Added", "D": "Deleted", "R": "Renamed",
            "C": "Copied"}.get(code, code) + (" (staged)" if staged else "")
