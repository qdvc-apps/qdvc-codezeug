"""Listing a workspace folder: one directory for the explorer, or every file
for Quick Open and Find in Files."""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass

from .ignore import IgnoreRules, gitignore_for

MAX_FILES = 200_000

_DIGITS = re.compile(r"(\d+)")


def sort_key(name: str):
    """Case-insensitive, numbers compared by value ("file2" before
    "file10"), as the explorers of VS Code and Nova sort."""
    parts = _DIGITS.split(name.casefold())
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts if p != ""], name


@dataclass
class Entry:
    name: str
    path: str
    is_dir: bool
    is_link: bool = False


def scan_dir(path: str, root: str, excludes: IgnoreRules, show_hidden: bool) -> list[Entry]:
    """The visible entries of one folder, folders first. Raises OSError if
    the folder can't be read."""
    out: list[Entry] = []
    rel_dir = os.path.relpath(path, root) if path != root else ""
    rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
    with os.scandir(path) as it:
        for e in it:
            if not show_hidden and e.name.startswith("."):
                continue
            try:
                is_dir = e.is_dir()          # follows symlinks: a link to a folder shows as a folder
            except OSError:
                is_dir = False
            rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
            if excludes and excludes.is_ignored(rel, is_dir):
                continue
            out.append(Entry(e.name, e.path, is_dir, e.is_symlink()))
    out.sort(key=lambda x: (not x.is_dir, sort_key(x.name)))
    return out


def walk_files(root: str, excludes: IgnoreRules, use_gitignore: bool = True,
               cancel: threading.Event | None = None, max_files: int = MAX_FILES,
               show_hidden: bool = True) -> tuple[list[str], bool]:
    """Every file under ``root`` that isn't excluded, as ``/``-separated
    paths relative to it, and whether the list was cut short at
    ``max_files``. Folders that are symbolic links are not followed (they
    can loop); files that are links are listed."""
    files: list[str] = []
    rules = IgnoreRules()
    if use_gitignore:
        gitignore_for(root, "", rules)
    stack = [""]
    truncated = False
    while stack:
        if cancel is not None and cancel.is_set():
            break
        rel_dir = stack.pop()
        folder = os.path.join(root, rel_dir) if rel_dir else root
        try:
            it = os.scandir(folder)
        except OSError:
            continue
        subdirs = []
        with it:
            for e in it:
                if not show_hidden and e.name.startswith("."):
                    continue
                rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
                try:
                    is_dir = e.is_dir(follow_symlinks=False)
                    is_file = not is_dir and e.is_file()
                except OSError:
                    continue
                if not is_dir and not is_file:
                    continue
                if excludes and excludes.match(rel, is_dir):
                    continue
                if rules and rules.match(rel, is_dir):
                    continue
                if is_dir:
                    subdirs.append(rel)
                else:
                    files.append(rel)
                    if len(files) >= max_files:
                        truncated = True
                        break
        if truncated:
            break
        if use_gitignore:
            for d in subdirs:
                gitignore_for(root, d, rules)
        stack.extend(reversed(subdirs))
    return files, truncated
