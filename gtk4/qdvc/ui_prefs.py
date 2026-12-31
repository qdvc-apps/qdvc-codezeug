"""Toolkit-independent UI tables (spec §10): every command the app has,
with its title, section, accelerators and whether the Command Palette lists
it. The GTK 4 front-end registers the accelerators, builds the Keyboard
Shortcuts dialog and fills the Command Palette from this one table.

Accelerators use GTK's syntax. A command whose action is None is listed for
reference only: the shortcut belongs to a widget (the text view's own undo,
for example).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    action: str | None            # "win.save", "app.quit"…
    title: str
    section: str
    accels: tuple[str, ...] = ()
    palette: bool = True
    keywords: str = ""


def _c(action, title, section, *accels, palette=True, keywords=""):
    return Command(action, title, section, tuple(accels), palette, keywords)


COMMANDS: list[Command] = [
    # File
    _c("win.new-file", "New File", "File", "<Control>n"),
    _c("win.open-file", "Open File…", "File", "<Control>o"),
    _c("win.open-folder", "Open Folder…", "File", "<Control><Shift>o", keywords="workspace project add"),
    _c("win.save", "Save", "File", "<Control>s"),
    _c("win.save-as", "Save As…", "File", "<Control><Shift>s"),
    _c("win.save-all", "Save All", "File", "<Control><Alt>s"),
    _c("win.revert", "Revert File", "File", keywords="reload discard"),
    _c("win.close-tab", "Close Editor", "File", "<Control>w", keywords="tab"),
    _c("win.close-all-tabs", "Close All Editors", "File", keywords="tabs"),
    _c("win.close-saved-tabs", "Close Saved Editors", "File", keywords="tabs"),
    _c("win.reopen-closed", "Reopen Closed Editor", "File", "<Control><Shift>t", keywords="tab"),
    _c("win.close-workspace", "Close Folder", "File", "<Control><Shift>w", keywords="workspace"),
    # Edit
    _c(None, "Undo", "Edit", "<Control>z", palette=False),
    _c(None, "Redo", "Edit", "<Control><Shift>z", palette=False),
    _c("win.undo", "Undo", "Edit", palette=True),
    _c("win.redo", "Redo", "Edit", palette=True),
    _c("win.find", "Find", "Edit", "<Control>f"),
    _c("win.replace", "Replace", "Edit", "<Control>h"),
    _c("win.find-next", "Find Next", "Edit", "F3"),
    _c("win.find-previous", "Find Previous", "Edit", "<Shift>F3"),
    _c("win.find-in-files", "Find in Files", "Edit", "<Control><Shift>f", keywords="search grep"),
    _c("win.replace-in-files", "Replace in Files", "Edit", "<Control><Shift>h", keywords="search"),
    _c("win.toggle-comment", "Toggle Line Comment", "Edit", "<Control>slash"),
    _c("win.toggle-block-comment", "Toggle Block Comment", "Edit", "<Control><Shift>a"),
    _c("win.duplicate-line", "Duplicate Line", "Edit", "<Shift><Alt>Down", keywords="copy line down"),
    _c("win.delete-line", "Delete Line", "Edit", "<Control><Shift>k"),
    _c("win.move-line-up", "Move Line Up", "Edit", "<Alt>Up"),
    _c("win.move-line-down", "Move Line Down", "Edit", "<Alt>Down"),
    _c("win.indent", "Indent Line", "Edit", "<Control>bracketright"),
    _c("win.outdent", "Outdent Line", "Edit", "<Control>bracketleft"),
    _c("win.select-line", "Select Line", "Edit", "<Control>l"),
    _c("win.join-lines", "Join Lines", "Edit"),
    _c("win.sort-lines", "Sort Lines Ascending", "Edit"),
    _c("win.uppercase", "Transform to Uppercase", "Edit"),
    _c("win.lowercase", "Transform to Lowercase", "Edit"),
    _c("win.trim-whitespace", "Trim Trailing Whitespace", "Edit"),
    _c("win.go-to-line", "Go to Line…", "Go", "<Control>g"),
    # Go
    _c("win.quick-open", "Go to File…", "Go", "<Control>p", keywords="quick open"),
    _c("win.command-palette", "Show All Commands", "Go", "<Control><Shift>p", "F1", palette=False,
       keywords="command palette"),
    _c("win.next-tab", "Next Editor", "Go", "<Control>Page_Down", "<Control>Tab"),
    _c("win.previous-tab", "Previous Editor", "Go", "<Control>Page_Up", "<Control><Shift>Tab",
       "<Control><Shift>ISO_Left_Tab"),
    _c("win.next-workspace", "Next Folder", "Go", "<Control><Alt>Page_Down", keywords="workspace"),
    _c("win.previous-workspace", "Previous Folder", "Go", "<Control><Alt>Page_Up", keywords="workspace"),
    *[_c(f"win.workspace-{n}", f"Folder {n}", "Go", f"<Alt>{n}", palette=False) for n in range(1, 10)],
    *[_c(f"win.focus-group-{n}", f"Focus Editor Group {n}", "Go", f"<Control>{n}") for n in range(1, 4)],
    _c("win.reveal-in-explorer", "Reveal Active File in Explorer", "Go"),
    # View
    _c("win.toggle-sidebar", "Toggle Side Bar", "View", "<Control>b"),
    _c("win.toggle-rightbar", "Toggle Secondary Side Bar (Outline and History)", "View", "<Control><Alt>b",
       keywords="outline history right"),
    _c("win.show-scm", "Show Source Control", "View", "<Control><Shift>g", keywords="git changes commit"),
    _c("win.show-explorer", "Show Explorer", "View", "<Control><Shift>e"),
    _c("win.toggle-panel", "Toggle Panel", "View", "<Control>j"),
    _c("win.toggle-terminal", "Toggle Terminal", "View", "<Control>grave"),
    _c("win.new-terminal", "New Terminal", "View", "<Control><Shift>grave", "<Control>asciitilde"),
    _c("win.split-editor", "Split Editor Right", "View", "<Control>backslash"),
    _c("win.close-group", "Close Editor Group", "View"),
    _c("win.toggle-word-wrap", "Toggle Word Wrap", "View", "<Alt>z"),
    _c("win.toggle-minimap", "Toggle Minimap", "View"),
    _c("win.toggle-whitespace", "Toggle Render Whitespace", "View"),
    _c("win.zoom-in", "Zoom In", "View", "<Control>plus", "<Control>equal", "<Control>KP_Add"),
    _c("win.zoom-out", "Zoom Out", "View", "<Control>minus", "<Control>KP_Subtract"),
    _c("win.zoom-reset", "Reset Zoom", "View", "<Control>0", "<Control>KP_0"),
    _c("win.toggle-density", "Toggle Compact Layout", "View", keywords="density padding"),
    _c("win.change-language", "Change Language Mode…", "View", keywords="syntax highlighting"),
    _c("win.change-indentation", "Indent Using Spaces / Tabs…", "View", keywords="tab size"),
    # Markdown
    _c("win.markdown-preview-side", "Markdown: Open Preview to the Side", "Markdown", "<Control><Shift>v"),
    _c("win.markdown-preview", "Markdown: Open Preview", "Markdown"),
    # Git (local only: nothing here fetches, pulls or pushes)
    _c("win.git-commit", "Git: Commit", "Git", keywords="scm"),
    _c("win.git-commit-amend", "Git: Commit (Amend)", "Git", keywords="scm"),
    _c("win.git-stage-file", "Git: Stage Changes of the Active File", "Git", keywords="add"),
    _c("win.git-unstage-file", "Git: Unstage Changes of the Active File", "Git", keywords="reset"),
    _c("win.git-stage-all", "Git: Stage All Changes", "Git", keywords="add"),
    _c("win.git-unstage-all", "Git: Unstage All Changes", "Git", keywords="reset"),
    _c("win.git-open-changes", "Git: Open Changes of the Active File", "Git", keywords="diff"),
    _c("win.git-file-history", "Git: Show History of the Active File", "Git", keywords="log timeline"),
    _c("win.git-refresh", "Git: Refresh", "Git"),
    _c("win.git-init", "Git: Initialize Repository", "Git"),
    # Recordkeeping
    _c("win.log-validate", "Recordkeeping: Validate AI Assistance Log", "Recordkeeping",
       keywords="vibecoding chat log check"),
    _c("win.log-insert-commit", "Recordkeeping: Insert “Committed as” Line…", "Recordkeeping",
       keywords="vibecoding chat log hash"),
    _c("win.log-paste-questions", "Recordkeeping: Paste Clarifying Questions", "Recordkeeping",
       keywords="vibecoding chat log q&a answers clipboard"),
    _c("win.new-ai-log", "Recordkeeping: New AI Assistance Log…", "Recordkeeping",
       keywords="vibecoding chat log start today conversation"),
    # Explorer (reference only: these act on the explorer's selection)
    _c(None, "Rename (explorer)", "Explorer", "F2", palette=False),
    _c(None, "Delete (explorer)", "Explorer", "Delete", palette=False),
    _c("win.new-folder", "New Folder…", "Explorer"),
    _c("win.collapse-explorer", "Collapse Folders in Explorer", "Explorer"),
    _c("win.refresh-explorer", "Refresh Explorer", "Explorer"),
    # Application
    _c("app.preferences", "Preferences", "Application", "<Control>comma", keywords="settings"),
    _c("app.shortcuts", "Keyboard Shortcuts", "Application", "<Control>question"),
    _c("app.about", "About QDVC Codezeug", "Application"),
    _c("app.quit", "Quit", "Application", "<Control>q"),
]

#: (section, title, action, accels) for every command with a shortcut, in
#: the spec's SHORTCUTS form. Commands listed twice (once for the palette,
#: once for reference) appear once here.
SHORTCUTS: list[tuple[str, str, str | None, list[str]]] = [
    (c.section, c.title, c.action, list(c.accels)) for c in COMMANDS if c.accels
]

PALETTE: list[Command] = [c for c in COMMANDS if c.action and c.palette]


def accels_for(action: str) -> tuple[str, ...]:
    for c in COMMANDS:
        if c.action == action and c.accels:
            return c.accels
    return ()


def window_actions() -> list[str]:
    """Names (without ``win.``) of every window action in the table."""
    out = []
    for c in COMMANDS:
        if c.action and c.action.startswith("win.") and c.action[4:] not in out:
            out.append(c.action[4:])
    return out
