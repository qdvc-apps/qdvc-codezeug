"""Preferences and per-computer state (spec §5).

Kept at ``$XDG_CONFIG_HOME/qdvc-codezeug/config.yml`` (in the Flatpak,
``~/.var/app/qdvc.codezeug.gtk4app/config/qdvc-codezeug/``), written with
the suite's YAML so nothing outside the GNOME runtime is needed. It holds
preferences, recent folders, window geometry and the last session (which
folders were open and which files were open in them). The code being
edited is never written here.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from . import yamlio as Y
from .fsutil import atomic_write

DEFAULTS: dict = {
    # Startup and history
    "recent": [],
    "reopen_workspaces": True,
    "session": {},
    # Window
    "window_width": 1400,
    "window_height": 880,
    "window_maximized": False,
    "sidebar_width": 250,
    "panel_height": 220,
    "sidebar_shown": True,
    "panel_shown": False,
    "rightbar_shown": True,
    "rightbar_width": 240,
    # Appearance
    "density": "compact",            # compact | standard
    "color_scheme": "system",        # system | light | dark
    "editor_font": "Monospace 10",
    "style_scheme_light": "Adwaita",
    "style_scheme_dark": "Adwaita-dark",
    # Editor
    "tab_width": 4,
    "insert_spaces": True,
    "detect_indentation": True,
    "show_line_numbers": True,
    "highlight_current_line": True,
    "show_minimap": True,
    "word_wrap": False,
    "show_right_margin": False,
    "right_margin": 100,
    "draw_whitespace": False,
    "trim_trailing_whitespace": False,
    "insert_final_newline": False,
    "auto_save": "off",              # off | focus
    "zoom": 0,                       # editor font size offset in points
    "line_height": 0,                # percent of the font size; 0: the font's own spacing
    "surround_selection": True,      # typing ( [ { " ' over a selection wraps it (and * _ ` ~ in Markdown)
    # Files
    "show_hidden_files": True,
    "explorer_exclude": ".git, .hg, .svn, CVS, .DS_Store, Thumbs.db, __pycache__",
    "search_exclude": "node_modules, bower_components, .flatpak-builder, *.min.js, *.map",
    "use_gitignore": True,
    # Git
    "git_location": "bundled",       # bundled | host (only matters in the Flatpak)
    # Terminal
    "terminal_location": "host",     # host | sandbox (only matters in the Flatpak)
    "terminal_shell": "",            # empty: the user's login shell
    "terminal_font_follows_editor": True,
    "terminal_font": "Monospace 10",
    # Markdown preview
    "markdown_font_follows_system": True,
    "markdown_font": "Sans 11",
    "markdown_line_height": 0,       # percent of the font size; 0: the font's own spacing
    # AI assistance logs
    "ai_log_tool": "Claude",         # the tool New AI Assistance Log suggests (the last one used)
}

CHOICES = {
    "density": ("compact", "standard"),
    "color_scheme": ("system", "light", "dark"),
    "auto_save": ("off", "focus"),
    "terminal_location": ("host", "sandbox"),
    "git_location": ("bundled", "host"),
}

MAX_RECENT = 15


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "qdvc-codezeug"


def _to_node(v) -> Y.Node:
    if isinstance(v, bool):
        return Y.flag(v)
    if isinstance(v, int):
        return Y.num(v)
    if isinstance(v, (list, tuple)):
        return Y.Sequence([_to_node(x) for x in v])
    if isinstance(v, dict):
        return Y.mapping([(str(k), _to_node(v[k])) for k in sorted(v, key=str)])
    if v is None:
        return Y.s("")
    return Y.s(str(v))


def _from_node(n: Y.Node, like=None):
    if isinstance(n, Y.Mapping):
        return {p.key: _from_node(p.value) for p in n.pairs}
    if isinstance(n, Y.Sequence):
        return [_from_node(x) for x in n.items]
    s = n.string
    if s is None:
        return None
    if isinstance(like, bool):
        return n.bool if n.bool is not None else like
    if isinstance(like, int):
        return n.int if n.int is not None else like
    return s


class Config:
    def __init__(self, path: Optional[Path] = None):
        self.path = path or (config_dir() / "config.yml")
        self._values: dict = {}
        self.load()

    def load(self) -> None:
        self._values = {}
        try:
            doc = Y.parse(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, Y.YAMLError):
            return
        for p in doc.pairs:
            self._values[p.key] = _from_node(p.value, DEFAULTS.get(p.key))

    def get(self, key: str, default=None):
        v = self._values.get(key)
        if v is not None:
            choices = CHOICES.get(key)
            if choices is not None and v not in choices:
                return DEFAULTS[key]
            want = DEFAULTS.get(key)
            if isinstance(want, bool) and not isinstance(v, bool):
                return want
            if isinstance(want, int) and not isinstance(want, bool) and (isinstance(v, bool) or not isinstance(v, int)):
                return want
            return v
        return DEFAULTS.get(key) if default is None else default

    def set(self, key: str, value) -> None:
        if self._values.get(key) == value:
            return
        self._values[key] = value
        self.save()

    def save(self) -> None:
        node = Y.mapping([(k, _to_node(self._values[k])) for k in sorted(self._values)
                          if self._values[k] is not None])
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(self.path, Y.emit(node).encode("utf-8"))
        except OSError:
            pass

    # Recent folders ---------------------------------------------------------------

    @property
    def recent(self) -> list[str]:
        out = []
        for item in self.get("recent") or []:
            if isinstance(item, str) and item and item not in out:
                out.append(item)
        return out[:MAX_RECENT]

    def add_recent(self, path: str) -> None:
        path = os.path.abspath(path)
        rest = [p for p in self.recent if os.path.abspath(p) != path]
        self.set("recent", ([path] + rest)[:MAX_RECENT])

    def remove_recent(self, path: str) -> None:
        self.set("recent", [p for p in self.recent if p != path])

    def clear_recent(self) -> None:
        self.set("recent", [])

    # Validated accessors -----------------------------------------------------------

    def int_in(self, key: str, lo: int, hi: int) -> int:
        v = self.get(key)
        return max(lo, min(hi, v)) if isinstance(v, int) else DEFAULTS[key]

    def patterns(self, key: str) -> list[str]:
        """A comma-separated pattern preference as a list (empty items dropped)."""
        return split_patterns(str(self.get(key) or ""))


def split_patterns(text: str) -> list[str]:
    return [p.strip() for p in text.replace("\n", ",").split(",") if p.strip()]
