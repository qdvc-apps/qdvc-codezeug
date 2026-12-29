"""Display names: tab labels that tell apart files with the same name, and
paths shown relative to a workspace or the home folder."""

from __future__ import annotations

import os


def tab_labels(paths: list[str]) -> dict[str, str]:
    """For each path, the extra text to show after its file name so that
    tabs with the same file name can be told apart, as VS Code does: the
    shortest run of parent folders that differs. Unique names get ``""``."""
    by_name: dict[str, list[str]] = {}
    for p in paths:
        by_name.setdefault(os.path.basename(p), []).append(p)
    out = {p: "" for p in paths}
    for name, group in by_name.items():
        uniq = sorted(set(group))
        if len(uniq) < 2:
            continue
        parts = {p: os.path.dirname(p).split(os.sep) for p in uniq}
        depth = 1
        while depth < 64:
            labels = {p: os.sep.join(parts[p][-depth:]) for p in uniq}
            if len(set(labels.values())) == len(uniq):
                break
            depth += 1
        for p in uniq:
            label = os.sep.join(parts[p][-depth:]).lstrip(os.sep)
            if len(parts[p]) > depth and label:
                label = "…" + os.sep + label
            out[p] = label
    return out


def display_path(path: str, root: str | None = None) -> str:
    """``path`` relative to ``root`` if it is inside it, else with the home
    folder abbreviated to ``~``."""
    if root:
        try:
            rel = os.path.relpath(path, root)
        except ValueError:
            rel = None
        if rel is not None and not rel.startswith(".." + os.sep) and rel != "..":
            return "" if rel == "." else rel
    home = os.path.expanduser("~")
    if path == home:
        return "~"
    if path.startswith(home + os.sep):
        return "~" + path[len(home):]
    return path


def is_inside(path: str, root: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(root)]) == os.path.abspath(root)
    except ValueError:
        return False


def unique_child_name(folder: str, name: str) -> str:
    """``name``, or ``name 2``, ``name 3``… (before the extension) if taken."""
    if not os.path.exists(os.path.join(folder, name)):
        return name
    stem, ext = os.path.splitext(name)
    n = 2
    while os.path.exists(os.path.join(folder, f"{stem} {n}{ext}")):
        n += 1
    return f"{stem} {n}{ext}"


def valid_file_name(name: str) -> str | None:
    """None if ``name`` can be used for a new file or folder (it may contain
    ``/`` to create subfolders), else the reason it can't."""
    if not name or not name.strip():
        return "Enter a name."
    if name.startswith("/"):
        return "Enter a name relative to the folder, not an absolute path."
    parts = name.split("/")
    for p in parts:
        if p in ("", ".", ".."):
            return "A name can't be empty, “.” or “..”."
        if "\0" in p:
            return "A name can't contain a NUL character."
    return None
