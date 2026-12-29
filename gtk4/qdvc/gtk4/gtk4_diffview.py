"""A read-only tab showing a diff (a file's working-tree or staged changes,
or a commit), highlighted with GtkSourceView's diff language. It reloads
itself when the repository's status changes, so the diff of a file being
edited stays current."""

from __future__ import annotations

import os

from gi.repository import Gtk, GtkSource

from .gtk4_editor import TabContent
from .gtk4_util import hbox, icon_button, label


class DiffView(TabContent):
    icon_name = "cz-diff-symbolic"

    def __init__(self, group, identity: str, title: str, loader, path: str | None = None,
                 live: bool = False, description: str = ""):
        """``loader(callback)`` produces the diff text: it calls
        ``callback(text, error)``. ``live`` reloads on status changes."""
        super().__init__(group, None)
        self._identity = identity
        self._title = title
        self._desc = description
        self._path = path
        self.loader = loader
        self.repo = group.area.ws.git

        bar = hbox(4, "cz-infobar", "cz-diffbar")
        self.info = label("", ellipsize=True, hexpand=True)
        bar.append(self.info)
        if path:
            open_btn = Gtk.Button(label="Open File")
            open_btn.add_css_class("flat")
            open_btn.connect("clicked", lambda *_a: group.area.ws.open_file(path))
            bar.append(open_btn)
        bar.append(icon_button("view-refresh-symbolic", "Reload", on_click=self.reload))
        self.append(bar)

        self.buffer = GtkSource.Buffer()
        self.buffer.set_language(GtkSource.LanguageManager.get_default().get_language("diff"))
        self.window.style_buffer(self.buffer)
        self.view = GtkSource.View.new_with_buffer(self.buffer)
        self.view.set_editable(False)
        self.view.set_monospace(True)
        self.view.add_css_class("cz-editor")
        self.view.set_left_margin(6)
        self.append(Gtk.ScrolledWindow(child=self.view, vexpand=True, hexpand=True))
        self._handler = self.repo.connect("changed", lambda *_a: self.reload()) if live else 0
        self.reload()

    @property
    def identity(self) -> str:
        return self._identity

    @property
    def path(self) -> str | None:
        return self._path

    def tab_title(self) -> str:
        return self._title

    def tab_description(self) -> str:
        return self._desc

    def focus(self) -> None:
        self.view.grab_focus()

    def reload(self) -> None:
        def got(text: str, error: str | None):
            if error:
                self.info.set_text(error)
                return
            if not text.strip():
                self.info.set_text("No changes.")
            else:
                adds = sum(1 for ln in text.splitlines() if ln.startswith("+") and not ln.startswith("+++"))
                dels = sum(1 for ln in text.splitlines() if ln.startswith("-") and not ln.startswith("---"))
                self.info.set_text(f"{adds} line{'s' if adds != 1 else ''} added, "
                                   f"{dels} line{'s' if dels != 1 else ''} removed")
            vadj = self.view.get_vadjustment()
            pos = vadj.get_value() if vadj else 0
            self.buffer.set_text(text)
            if vadj:
                vadj.set_value(pos)
        self.loader(got)

    def destroy_view(self) -> None:
        if self._handler:
            self.repo.disconnect(self._handler)
            self._handler = 0


# ---------------------------------------------------------------------------
# Opening diffs

def open_file_changes(ws, rel: str, staged: bool, untracked: bool = False, preview: bool = True,
                      group=None, focus: bool = True):
    repo = ws.git
    path = repo.abs(rel)
    kind = "Index" if staged else "Working Tree"
    identity = f"diff:{'staged' if staged else 'work'}:{rel}"

    def loader(cb):
        repo.diff(rel, staged, untracked, lambda res: cb(res.out, None if res.ok else res.message()))

    return ws.area.open_content(identity, lambda g: DiffView(g, identity, f"{os.path.basename(rel)} ({kind})",
                                                              loader, path, live=True,
                                                              description=os.path.dirname(rel)),
                                group, preview=preview, focus=focus)


def open_commit(ws, commit, path: str | None = None, preview: bool = True):
    repo = ws.git
    identity = f"commit:{commit.hash}:{path or ''}"
    title = f"{commit.short} {os.path.basename(path)}" if path else commit.short

    def loader(cb):
        repo.show(commit.hash, lambda res: cb(res.out, None if res.ok else res.message()), path)

    return ws.area.open_content(identity, lambda g: DiffView(g, identity, title, loader, path,
                                                              description=commit.subject[:40]),
                                preview=preview)
