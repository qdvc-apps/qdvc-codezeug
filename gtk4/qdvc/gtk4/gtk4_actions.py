"""The window's ``win.*`` actions (spec §9): one Gio.SimpleAction per
command in ui_prefs.COMMANDS, each calling a MainWindow method, enabled
according to what the command needs.

An enabled application accelerator takes its key even while a VTE terminal
has the focus: the shell never receives it (measured with GTK 4.14 and VTE
0.76: with Ctrl+P bound, Ctrl+P in bash ran the action and did not recall
history; with the action disabled, bash got Ctrl+P). So a terminal would
lose Ctrl+W, Ctrl+L, Ctrl+P and the other readline keys to the app. While a
terminal has the focus, only the commands in TERMINAL_KEYS keep their
accelerators (set_terminal_keys); without one, the key reaches the shell.
The actions themselves stay enabled, so buttons and menus don't grey out. Likewise the line-editing commands bound to keys
that lists and entries also use (Alt+Up, Ctrl+], Ctrl+L…) are enabled only
while an editor has the focus. The Command Palette ignores both rules and
runs any command that has something to act on.
"""

from __future__ import annotations

from gi.repository import Gio, GLib

from .. import ui_prefs as U

# What each action needs: "none", "ws" (an open workspace), "folder" (a
# workspace with a folder), "view" (an active editor), "file" (an active
# editor whose document has a path), "editor" (an editor with the focus),
# "markdown" (an active editor on a Markdown file), "repo" (a workspace in a
# Git repository), "norepo" (a folder that isn't), "repo-file" (an active
# editor on a file in the repository), "log" (an active editor on an AI
# assistance log).
NEEDS: dict[str, str] = {
    "new-file": "none", "open-file": "none", "open-folder": "none",
    "save": "view", "save-as": "view", "save-all": "ws", "revert": "file",
    "close-tab": "view", "close-all-tabs": "ws", "close-saved-tabs": "ws", "reopen-closed": "ws",
    "close-workspace": "ws",
    "undo": "view", "redo": "view", "find": "view", "replace": "view", "find-next": "view",
    "find-previous": "view", "find-in-files": "folder", "replace-in-files": "folder",
    "toggle-comment": "editor", "toggle-block-comment": "editor", "duplicate-line": "editor",
    "delete-line": "editor", "move-line-up": "editor", "move-line-down": "editor", "indent": "editor",
    "outdent": "editor", "select-line": "editor", "join-lines": "view", "sort-lines": "view",
    "uppercase": "view", "lowercase": "view", "trim-whitespace": "view", "go-to-line": "view",
    "quick-open": "folder", "command-palette": "none", "next-tab": "ws", "previous-tab": "ws",
    "next-workspace": "ws", "previous-workspace": "ws", "reveal-in-explorer": "file",
    "toggle-sidebar": "ws", "show-explorer": "ws", "toggle-panel": "ws", "toggle-terminal": "ws",
    "new-terminal": "ws", "split-editor": "ws", "close-group": "ws", "toggle-word-wrap": "none",
    "toggle-minimap": "none", "toggle-whitespace": "none", "zoom-in": "none", "zoom-out": "none",
    "zoom-reset": "none", "toggle-density": "none", "change-language": "view",
    "change-indentation": "view", "new-folder": "folder", "collapse-explorer": "folder",
    "refresh-explorer": "folder", "detect-indentation": "view",
    "toggle-rightbar": "ws", "show-scm": "folder",
    "markdown-preview-side": "markdown", "markdown-preview": "markdown",
    "git-commit": "repo", "git-commit-amend": "repo", "git-stage-all": "repo", "git-unstage-all": "repo",
    "git-refresh": "repo", "git-init": "norepo", "git-stage-file": "repo-file", "git-unstage-file": "repo-file",
    "git-open-changes": "repo-file", "git-file-history": "repo-file",
    "log-validate": "log", "log-insert-commit": "log", "log-paste-questions": "log", "new-ai-log": "folder",
    **{f"workspace-{n}": "ws" for n in range(1, 10)},
    **{f"focus-group-{n}": "ws" for n in range(1, 4)},
}

TERMINAL_KEYS = {
    "toggle-terminal", "new-terminal", "toggle-panel", "command-palette", "quick-open", "find-in-files",
    "show-explorer", "next-workspace", "previous-workspace", "zoom-in", "zoom-out", "zoom-reset",
    *{f"workspace-{n}" for n in range(1, 10)}, *{f"focus-group-{n}" for n in range(1, 4)},
}

STATEFUL = {
    # name: (initial state, handler)
    "indent-style": "spaces",
    "tab-width": "4",
    "newline": "lf",
}


def handler_name(action: str) -> str:
    return "act_" + action.replace("-", "_")


def install(window) -> dict[str, Gio.SimpleAction]:
    actions: dict[str, Gio.SimpleAction] = {}
    for name in U.window_actions() + ["detect-indentation"]:
        if name in actions:
            continue
        fn = getattr(window, handler_name(name), None)
        if fn is None and name.startswith("workspace-"):
            n = int(name.rsplit("-", 1)[1])
            fn = (lambda n=n: window.switch_workspace_index(n - 1))
        elif fn is None and name.startswith("focus-group-"):
            n = int(name.rsplit("-", 1)[1])
            fn = (lambda n=n: window.focus_group(n - 1))
        if fn is None:
            raise AttributeError(f"MainWindow has no handler for win.{name}")
        a = Gio.SimpleAction.new(name, None)
        a.connect("activate", lambda _a, _p, fn=fn: fn())
        window.add_action(a)
        actions[name] = a
    for name, initial in STATEFUL.items():
        a = Gio.SimpleAction.new_stateful(name, GLib.VariantType.new("s"), GLib.Variant("s", initial))
        fn = getattr(window, handler_name(name))
        a.connect("activate", lambda act, param, fn=fn: fn(param.get_string()))
        window.add_action(a)
        actions[name] = a
    return actions


def call(window, name: str) -> bool:
    """Run a window command directly (for the Command Palette), bypassing
    the focus rules but not what the command needs."""
    if name.startswith("app."):
        app = window.get_application()
        act = app.lookup_action(name[4:]) if app else None
        if act is not None and act.get_enabled():
            act.activate(None)
            return True
        return False
    short = name[4:] if name.startswith("win.") else name
    if not available(window, short, palette=True):
        return False
    act = window.lookup_action(short)
    if act is None:
        return False
    # Call the handler itself: the action may be disabled by a focus rule.
    fn = getattr(window, handler_name(short), None)
    if fn is not None:
        fn()
    else:
        was = act.get_enabled()
        act.set_enabled(True)
        act.activate(None)
        act.set_enabled(was)
    return True


def available(window, name: str, palette: bool = False) -> bool:
    need = NEEDS.get(name, "none")
    ws = window.active_workspace()
    view = window.active_view()
    if need == "none":
        ok = True
    elif need == "ws":
        ok = ws is not None
    elif need == "folder":
        ok = ws is not None and ws.root is not None
    elif need == "view":
        ok = view is not None
    elif need == "file":
        ok = view is not None and view.doc.path is not None
    elif need == "editor":
        ok = view is not None and (palette or window.editor_focused)
    elif need == "markdown":
        from ..markdown import is_markdown_path
        ok = view is not None and is_markdown_path(view.doc.path)
    elif need == "repo":
        ok = ws is not None and ws.git.is_repo
    elif need == "norepo":
        ok = ws is not None and ws.root is not None and ws.git.detected and not ws.git.is_repo
    elif need == "repo-file":
        ok = ws is not None and ws.git.is_repo and view is not None and bool(view.doc.path) \
            and view.doc.path.startswith(ws.git.top + "/")
    elif need == "log":
        ok = view is not None and getattr(view, "logbar", None) is not None
    else:
        ok = True
    return ok


def set_terminal_keys(app, terminal_focused: bool) -> None:
    """Remove the accelerators of window commands not in TERMINAL_KEYS while
    a terminal has the focus, and put them back afterwards."""
    for c in U.COMMANDS:
        if not c.action or not c.accels or not c.action.startswith("win."):
            continue
        if c.action[4:] in TERMINAL_KEYS:
            continue
        app.set_accels_for_action(c.action, [] if terminal_focused else list(c.accels))


def update(window, actions: dict[str, Gio.SimpleAction]) -> None:
    for name, a in actions.items():
        if name in STATEFUL:
            a.set_enabled(available(window, "change-indentation"))
            continue
        a.set_enabled(available(window, name))
