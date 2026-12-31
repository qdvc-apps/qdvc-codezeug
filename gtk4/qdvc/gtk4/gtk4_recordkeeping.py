"""Help with AI assistance logs (the Vibecoding Recordkeeping
Specification): a bar above the editor of a log that validates it, pastes
a clarifying-questions exchange (Rule A4) in the QDVC logs' form, and
inserts Rule B4's "Committed as" line; and the dialog that starts a new log
for today (Rules A1 and A2).

A log is a Markdown file in a chat-log folder of the workspace
(``ai-assistance-logs/`` and the other names the specification allows).
Validation checks the text (qdvc.recordkeeping.check_text) and, in a Git
repository, the recorded commits against the history (check_git): that each
exists and is on the current branch, carries the ``[AI-assisted] [type]``
title and a ``Co-authored-by`` trailer, follows the previous one, and that
no AI-assisted commit in between went unrecorded. Problems are listed in a
menu (click one to go to its line) and underlined in the text. It reruns a
moment after each change.
"""

from __future__ import annotations

import datetime
import os

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from .. import gitcore as G
from .. import recordkeeping as R
from .gtk4_util import Debouncer, esc, hbox, icon_button, idle_once, label

SEVERITY_ICON = {"error": "dialog-error-symbolic", "warning": "dialog-warning-symbolic",
                 "info": "dialog-information-symbolic"}


class LogBar(Gtk.Box):
    def __init__(self, editor):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.editor = editor
        self.doc = editor.doc
        self.ws = editor.group.area.ws
        self.window = editor.window
        self.add_css_class("cz-logbar")
        self.issues: list[R.Issue] = []
        self._gen = 0
        self._head: list[R.CommitInfo] = []
        self._recorded: set[str] = set()

        icon = Gtk.Image(icon_name="cz-ai-log-symbolic", pixel_size=14)
        self.append(icon)
        title = label("AI assistance log", "cz-logbar-title")
        title.set_tooltip_text("This file is a chat log under the Vibecoding Recordkeeping Specification "
                               f"({R.SPEC_URL}).")
        self.append(title)

        self.summary = Gtk.MenuButton()
        self.summary.add_css_class("flat")
        self.summary.set_tooltip_text("Problems found in this log")
        self.issue_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.issue_list.add_css_class("cz-issue-list")
        self.issue_list.connect("row-activated", self._go_to_issue)
        sw = Gtk.ScrolledWindow(child=self.issue_list)
        sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw.set_max_content_height(380)
        sw.set_propagate_natural_height(True)
        sw.set_size_request(460, -1)       # min-content-width is ignored without a horizontal scrollbar
        pop = Gtk.Popover(child=sw)
        self.summary.set_popover(pop)
        self.append(self.summary)
        self.append(Gtk.Box(hexpand=True))

        paste = Gtk.Button(label="Paste Questions")
        paste.add_css_class("flat")
        paste.set_tooltip_text("Paste a clarifying-questions exchange from the clipboard: each question in bold, "
                               "its answer on the next line, under a “Clarifying questions” heading (Rule A4)")
        paste.connect("clicked", lambda *_a: self.paste_clarifying())
        self.append(paste)

        self.insert_button = Gtk.MenuButton(label="Insert Commit Line")
        self.insert_button.add_css_class("flat")
        self.insert_button.set_tooltip_text("Insert “_Committed as <hash>_” at the cursor's line (Rule B4)")
        self.commit_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.commit_list.add_css_class("cz-issue-list")
        self.commit_list.connect("row-activated", lambda _l, row: self._pick_commit(row))
        sw2 = Gtk.ScrolledWindow(child=self.commit_list)
        sw2.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sw2.set_max_content_height(420)
        sw2.set_propagate_natural_height(True)
        sw2.set_size_request(520, -1)
        self.insert_popover = Gtk.Popover(child=sw2)
        self.insert_popover.connect("show", lambda *_a: self._fill_commits())
        self.insert_button.set_popover(self.insert_popover)
        self.append(self.insert_button)
        self.append(icon_button("view-refresh-symbolic", "Validate Again", on_click=self.validate))

        buf = self.doc.buffer
        table = buf.get_tag_table()
        self.tags = {}
        for sev, color in (("error", "#e01b24"), ("warning", "#e5a50a")):
            name = f"cz-log-{sev}"
            tag = table.lookup(name)
            if tag is None:
                tag = buf.create_tag(name, underline=Pango.Underline.ERROR)
                rgba = _rgba(color)
                tag.set_property("underline-rgba", rgba)
            self.tags[sev] = tag
        self._soon = Debouncer(1200, self.validate)
        self._handlers = [(buf, buf.connect("changed", lambda *_a: self._changed())),
                          (self.doc, self.doc.connect("loaded", lambda *_a: self.validate())),
                          (self.ws.git, self.ws.git.connect("head-changed", lambda *_a: self.validate())),
                          (self.ws.git, self.ws.git.connect("changed", lambda *_a: self._repo_appeared()))]
        self._checked_git = False
        self.summary.set_label("Checking…")
        if self.doc.loaded_ok and not self.doc.loading:
            GLib.idle_add(lambda: (self.validate(), False)[1])

    def destroy(self) -> None:
        self._soon.cancel()
        for obj, hid in self._handlers:
            try:
                obj.disconnect(hid)
            except TypeError:
                pass
        self._handlers = []
        self._clear_marks()

    def _repo_appeared(self) -> None:
        """Git found the repository after the log was first checked."""
        if self.ws.git.is_repo and not self._checked_git:
            self.validate()

    def _changed(self) -> None:
        if not self.doc.loading:
            self._soon()

    # ------------------------------------------------------------------ validation

    def validate(self) -> None:
        if self.doc.loading or not self.doc.path:
            return
        self._gen += 1
        gen = self._gen
        text = self.doc.text()
        log = R.parse(text)
        issues = R.check_text(self.doc.path, text, log)
        self._show(issues, pending_git=self.ws.git.is_repo)
        if not self.ws.git.is_repo:
            return
        self._checked_git = True
        self._git_checks(log, lambda git_issues: gen == self._gen and self._show(issues + git_issues))

    def _all_logs(self) -> list[tuple[str, R.Log]]:
        out = []
        for d in R.log_dirs(self.ws.root):
            for path in R.logs_in(d):
                doc = self.ws.docs.get(path)
                try:
                    text = doc.text() if doc is not None and doc.loaded_ok else open(path, encoding="utf-8",
                                                                                     errors="replace").read()
                except OSError:
                    continue
                out.append((path, R.parse(text)))
        return out

    def _git_checks(self, log: R.Log, done) -> None:
        repo = self.ws.git
        logs = self._all_logs()
        written = sorted({c.hash for _p, lg in logs for c in lg.commits} | {c.hash for c in log.commits})

        def got_history(res):
            hist = [R.CommitInfo(c.hash, c.time, c.subject, c.body, True) for c in G.parse_log(res.out)] \
                if res.ok else []
            self._head = hist
            if not written:
                self._recorded = set()
                done([])
                return
            repo.run(["cat-file", "--batch-check=%(objectname) %(objecttype)"],
                     lambda r: got_resolved(r, hist), input_text="\n".join(written) + "\n")

        def got_resolved(res, hist):
            by = {c.hash: c for c in hist}
            resolved: dict[str, R.CommitInfo | None] = {}
            off_head = []
            for w, line in zip(written, res.out.splitlines() if res.ok else []):
                parts = line.split()
                if len(parts) == 2 and parts[1] == "commit":
                    full = parts[0]
                    if full in by:
                        resolved[w] = by[full]
                    else:
                        resolved[w] = R.CommitInfo(full, 0, "", "", False)
                        off_head.append(full)
                else:
                    resolved[w] = None
            self._recorded = {i.hash for i in resolved.values() if i is not None}
            if not off_head:
                done(R.check_git(log, resolved, hist, self._recorded))
                return

            def got_off(r):
                info = {c.hash: c for c in G.parse_log(r.out)} if r.ok else {}
                for w, ci in list(resolved.items()):
                    if ci is not None and not ci.on_head and ci.hash in info:
                        c = info[ci.hash]
                        resolved[w] = R.CommitInfo(c.hash, c.time, c.subject, c.body, False)
                done(R.check_git(log, resolved, hist, self._recorded))
            repo.run(["log", "--no-walk=unsorted", "-z", f"--format={G.LOG_FORMAT}", *off_head], got_off)

        repo.run(G.log_args(5000), got_history)

    # ------------------------------------------------------------------ showing problems

    def _show(self, issues: list[R.Issue], pending_git: bool = False) -> None:
        order = {"error": 0, "warning": 1, "info": 2}
        self.issues = sorted(issues, key=lambda i: (order.get(i.severity, 3), i.line))
        errors = sum(1 for i in issues if i.severity == "error")
        warnings = sum(1 for i in issues if i.severity == "warning")
        infos = sum(1 for i in issues if i.severity == "info")
        for c in ("cz-log-ok", "cz-log-warn", "cz-log-bad"):
            self.summary.remove_css_class(c)
        if errors or warnings:
            parts = []
            if errors:
                parts.append(f"{errors} error{'s' if errors != 1 else ''}")
            if warnings:
                parts.append(f"{warnings} warning{'s' if warnings != 1 else ''}")
            self.summary.set_label(", ".join(parts) + ("…" if pending_git else ""))
            self.summary.add_css_class("cz-log-bad" if errors else "cz-log-warn")
        else:
            self.summary.set_label(("Checking commits…" if pending_git else "✓ Follows the specification")
                                   + (f" ({infos} note{'s' if infos != 1 else ''})" if infos and not pending_git
                                      else ""))
            self.summary.add_css_class("cz-log-ok")
        child = self.issue_list.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.issue_list.remove(child)
            child = nxt
        if not self.issues:
            self.issue_list.append(label("No problems found.", "dim-label", margin_top=6, margin_bottom=6,
                                         margin_start=8))
        for i in self.issues:
            row = Gtk.ListBoxRow()
            box = hbox(8)
            box.set_margin_start(6)
            box.set_margin_end(6)
            box.set_margin_top(3)
            box.set_margin_bottom(3)
            img = Gtk.Image(icon_name=SEVERITY_ICON.get(i.severity, "dialog-information-symbolic"), pixel_size=14)
            img.add_css_class("cz-sev-" + i.severity)
            img.set_valign(Gtk.Align.START)
            box.append(img)
            where = f"Line {i.line + 1}" if i.line >= 0 else "File"
            text = label(f"<b>{esc(where)}</b> · {esc(i.message)} <span alpha='60%'>Rule {esc(i.rule)}</span>",
                         markup=True, wrap=True, hexpand=True)
            text.set_max_width_chars(60)
            box.append(text)
            row.set_child(box)
            row._issue = i
            self.issue_list.append(row)
        self._mark_lines()

    def _clear_marks(self) -> None:
        b = self.doc.buffer
        for tag in self.tags.values():
            b.remove_tag(tag, b.get_start_iter(), b.get_end_iter())

    def _mark_lines(self) -> None:
        self._clear_marks()
        b = self.doc.buffer
        for i in self.issues:
            if i.line < 0 or i.severity not in self.tags or i.line >= b.get_line_count():
                continue
            ok, start = b.get_iter_at_line(i.line)
            if not ok:
                continue
            end = start.copy()
            if not end.ends_line():
                end.forward_to_line_end()
            b.apply_tag(self.tags[i.severity], start, end)

    def _go_to_issue(self, _list, row) -> None:
        i = getattr(row, "_issue", None)
        self.summary.popdown()
        if i is not None and i.line >= 0:
            self.editor.go_to(i.line, 0)
            self.editor.focus()

    # ------------------------------------------------------------------ inserting the commit line

    def _fill_commits(self) -> None:
        lst = self.commit_list
        child = lst.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            lst.remove(child)
            child = nxt
        repo = self.ws.git
        if not repo.is_repo:
            lst.append(label("This folder isn't in a Git repository.", "dim-label", margin_top=6, margin_bottom=6,
                             margin_start=8))
            return

        def got(res):
            commits = G.parse_log(res.out) if res.ok else []
            pending = R.unrecorded_ai_commits([R.CommitInfo(c.hash, c.time, c.subject, c.body, True)
                                               for c in self._head] or
                                              [R.CommitInfo(c.hash, c.time, c.subject, c.body, True) for c in commits],
                                              self._recorded, limit=5)
            pending_hashes = {c.hash for c in pending}
            if pending:
                lst.append(self._heading("Not recorded in any log yet"))
                by = {c.hash: c for c in commits}
                for p in pending:
                    c = by.get(p.hash)
                    lst.append(self._commit_row(c.hash if c else p.hash, c.short if c else p.hash[:7],
                                                p.subject, p.time, recorded=False))
            lst.append(self._heading("Recent commits"))
            for c in commits:
                if c.hash in pending_hashes:
                    continue
                lst.append(self._commit_row(c.hash, c.short, c.subject, c.time, recorded=c.hash in self._recorded))
            if not commits:
                lst.append(label("No commits yet.", "dim-label", margin_top=4, margin_bottom=6, margin_start=8))
        repo.run(G.log_args(40), got)

    def _heading(self, text: str) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow(activatable=False, selectable=False)
        lab = label(text.upper(), "cz-section-header-label")
        lab.set_margin_start(8)
        lab.set_margin_top(6)
        lab.set_margin_bottom(2)
        row.set_child(lab)
        return row

    def _commit_row(self, full: str, short: str, subject: str, t: int, recorded: bool) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        box = hbox(8)
        box.set_margin_start(8)
        box.set_margin_end(8)
        box.set_margin_top(2)
        box.set_margin_bottom(2)
        h = label(short, "cz-hash")
        box.append(h)
        s = label(subject, ellipsize=True, hexpand=True)
        s.set_max_width_chars(50)
        box.append(s)
        box.append(label(("✓ " if recorded else "") + G.short_time(t), "cz-file-dir"))
        row.set_child(box)
        row.set_tooltip_text(full + ("\nAlready recorded in a log" if recorded else ""))
        row._hash = full
        return row

    def _pick_commit(self, row) -> None:
        full = getattr(row, "_hash", None)
        if full:
            self.insert_popover.popdown()
            self.insert_commit(full)

    def insert_commit(self, full: str) -> None:
        """Insert ``_Committed as <full>_`` at the cursor's line."""
        b = self.doc.buffer
        line, _col = self.editor.cursor()
        lines = self.doc.text().split("\n")
        start, end, block, at = R.commit_line_edit(lines, line, full)
        count = b.get_line_count()

        def line_start(n):
            ok, it = b.get_iter_at_line(n)
            return it if ok else b.get_end_iter()

        b.begin_user_action()
        if end > start:                       # replace the blank line ``start``
            s_it = line_start(start)
            e_it = line_start(end) if end < count else b.get_end_iter()
            b.delete(s_it, e_it)
            b.insert(line_start(start) if start < b.get_line_count() else b.get_end_iter(),
                     "\n".join(block) + ("\n" if end < count else ""))
        elif start < count:                   # new lines before line ``start``
            b.insert(line_start(start), "\n".join(block) + "\n")
        else:                                 # after the last line
            b.insert(b.get_end_iter(), "\n" + "\n".join(block))
        b.end_user_action()
        self.editor.go_to(at, 0)
        self.editor.focus()
        self.window.toast(f"Inserted the record of {full[:10]}")


    # ------------------------------------------------------------------ clarifying questions

    def paste_clarifying(self) -> None:
        """Read the clipboard and insert it as a clarifying-questions exchange."""
        clipboard = self.window.get_clipboard()

        def got(cb, res):
            try:
                text = cb.read_text_finish(res)
            except GLib.Error:
                text = None
            if not text or not text.strip():
                self.window.toast("The clipboard has no text to paste.")
                return
            self.insert_clarifying(text)
        clipboard.read_text_async(None, got)

    def insert_clarifying(self, pasted: str) -> None:
        line, _col = self.editor.cursor()
        plan = R.plan_clarifying(self.doc.text(), line, pasted)
        if plan is None:
            self.window.toast("The clipboard has no questions to paste.")
            return
        b = self.doc.buffer
        b.begin_user_action()
        for e in plan.edits:                       # bottom to top
            replace_lines(b, e.start, e.end, e.lines)
        b.end_user_action()
        self.editor.go_to(plan.focus_line, 0)
        self.editor.focus()
        n = plan.renumbered
        self.window.toast("Pasted the clarifying questions" +
                          (f" and renumbered the {n} turn{'s' if n != 1 else ''} after them" if n else ""))


def replace_lines(b: Gtk.TextBuffer, start: int, end: int, lines: list[str]) -> None:
    """Replace lines ``start`` up to (not including) ``end`` of the buffer
    with ``lines``, as qdvc.recordkeeping's LineEdit describes."""
    count = b.get_line_count()

    def line_start(n):
        ok, it = b.get_iter_at_line(n)
        return it if ok else b.get_end_iter()
    if end < count:
        s_it, e_it, text = line_start(start), line_start(end), "".join(ln + "\n" for ln in lines)
    elif start < count:
        s_it, e_it, text = line_start(start), b.get_end_iter(), "\n".join(lines)
    else:
        s_it, e_it, text = b.get_end_iter(), b.get_end_iter(), "".join("\n" + ln for ln in lines)
    offset = s_it.get_offset()
    b.delete(s_it, e_it)
    b.insert(b.get_iter_at_offset(offset), text)


# ---------------------------------------------------------------------------
# A new log

def new_log_dialog(window, ws) -> None:
    """Ask which AI tool (and model) the session is with, then create
    today's log for it in the workspace's chat-log folder and open it."""
    folder = R.default_log_dir(ws.root)
    today = datetime.date.today()
    cfg = window.config
    names = [t for t, _s in R.TOOLS] + ["Other…"]
    last = cfg.get("ai_log_tool") or "Claude"

    d = Adw.AlertDialog(heading="New AI Assistance Log",
                        body="Starts today's chat log, as the Vibecoding Recordkeeping Specification names it.")
    grid = Gtk.Grid(column_spacing=10, row_spacing=8)
    tool = Gtk.DropDown.new_from_strings(names)
    other = Gtk.Entry(placeholder_text="Tool name, e.g. Google AI Mode", hexpand=True)
    model = Gtk.Entry(placeholder_text="e.g. Opus 5.5 High (optional)", hexpand=True, activates_default=True)
    where = label("", "dim-label", wrap=True, xalign=0.0)
    where.set_selectable(True)
    for row, (title, widget) in enumerate((("Tool", tool), ("", other), ("Model", model))):
        grid.attach(label(title, xalign=1.0), 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)
    grid.attach(where, 0, 3, 2, 1)
    d.set_extra_child(grid)
    d.add_response("cancel", "Cancel")
    d.add_response("create", "Create")
    d.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
    d.set_default_response("create")
    d.set_close_response("cancel")

    state = {"model_auto": True}

    def tool_name() -> str:
        i = tool.get_selected()
        return other.get_text().strip() if i >= len(R.TOOLS) else R.TOOLS[i][0]

    def file_name() -> str:
        existing = set(os.listdir(folder)) if os.path.isdir(folder) else set()
        return R.new_log_name(existing, today, R.tool_slug(tool_name()))

    def update(*_a):
        is_other = tool.get_selected() >= len(R.TOOLS)
        other.set_visible(is_other)
        grid.get_child_at(0, 1).set_visible(is_other)
        if state["model_auto"]:
            state["setting"] = True
            model.set_text(R.last_model(folder, R.tool_slug(tool_name())) if tool_name() else "")
            state["setting"] = False
        rel = os.path.relpath(os.path.join(folder, file_name()), ws.root)
        title = f"# {today.isoformat()} Conversation with {tool_name() or '…'}"
        where.set_markup(f"<tt>{esc(rel)}</tt>\n<tt>{esc(title)}</tt>")
        d.set_response_enabled("create", bool(tool_name()))

    def model_edited(*_a):
        if not state.get("setting"):
            state["model_auto"] = False

    if last in [t for t, _s in R.TOOLS]:
        tool.set_selected([t for t, _s in R.TOOLS].index(last))
    else:
        tool.set_selected(len(R.TOOLS))
        other.set_text(last)
    tool.connect("notify::selected", update)
    other.connect("changed", update)
    model.connect("changed", model_edited)
    update()

    def respond(_d, r):
        if r == "create" and tool_name():
            create_new_log(ws, tool_name(), model.get_text(), folder, today)
    d.connect("response", respond)
    d.present(window)
    idle_once(model.grab_focus)


def create_new_log(ws, tool: str, model: str = "", folder: str | None = None,
                   today: datetime.date | None = None):
    """Create today's log for ``tool`` (never over an existing file), open
    it with the cursor where the first request goes, and remember the tool
    for next time. Returns the editor, or None if it couldn't be created."""
    window = ws.window
    folder = folder or R.default_log_dir(ws.root)
    today = today or datetime.date.today()
    text, line = R.new_log_text(today, tool, model)
    for _attempt in range(20):
        existing = set(os.listdir(folder)) if os.path.isdir(folder) else set()
        path = os.path.join(folder, R.new_log_name(existing, today, R.tool_slug(tool)))
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "x", encoding="utf-8") as f:     # "x": never over an existing log
                f.write(text)
            break
        except FileExistsError:
            continue                                         # created meanwhile: take the next number
        except OSError as e:
            window.show_error("Couldn't Create the Log", f"{path}: {e.strerror or e}")
            return None
    else:
        return None
    window.config.set("ai_log_tool", tool.strip())
    ws.explorer.refresh()
    view = ws.open_file(path, line=line)
    if view is not None:
        idle_once(view.focus)
    return view


def _rgba(color: str):
    c = Gdk.RGBA()
    c.parse(color)
    return c

