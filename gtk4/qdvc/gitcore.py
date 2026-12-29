"""Git, the local parts only: building commands and parsing their output.

The app never fetches, pulls, pushes, clones or talks to a remote. Every git
command it runs is built here and checked against ALLOWED, so a command that
could reach the network can't be run by mistake (a test also scans the
sources). The git bundled in the Flatpak is built without HTTP support as
well, and the Flatpak has no network permission. Parsing uses the
machine-readable formats (``status --porcelain=v2 -z``, ``log -z`` with
explicit separators), which don't depend on the user's locale or config.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field

ALLOWED = frozenset({
    "status", "add", "reset", "restore", "commit", "log", "show", "diff", "rev-parse", "cat-file",
    "init", "rm", "symbolic-ref", "for-each-ref", "check-ignore", "ls-files", "merge-base", "rev-list",
})
FORBIDDEN = frozenset({"fetch", "pull", "push", "clone", "remote", "ls-remote", "submodule", "fetch-pack",
                       "send-pack", "request-pull", "send-email", "archive", "bundle", "daemon"})

BASE_OPTIONS = ["-c", "core.quotepath=off", "-c", "color.ui=false", "-c", "core.pager=cat",
                "-c", "advice.statusHints=false"]


class ForbiddenCommand(ValueError):
    pass


def command(args: list[str]) -> list[str]:
    """``git`` + safe options + args, refusing anything not in ALLOWED."""
    sub = args[0] if args else ""
    if sub not in ALLOWED or sub in FORBIDDEN:
        raise ForbiddenCommand(f"git {sub} is not something this app runs")
    return ["git", *BASE_OPTIONS, *args]


# ---------------------------------------------------------------------------
# Status

@dataclass
class Entry:
    path: str                    # relative to the repository root, with "/"
    x: str = "."                 # index status (staged)
    y: str = "."                 # work-tree status (unstaged)
    orig: str = ""               # for renames and copies: the old path
    kind: str = "changed"        # changed renamed unmerged untracked ignored

    @property
    def staged(self) -> bool:
        return self.kind not in ("untracked", "ignored", "unmerged") and self.x != "."

    @property
    def unstaged(self) -> bool:
        return self.kind == "untracked" or (self.kind in ("changed", "renamed") and self.y != ".")

    @property
    def conflicted(self) -> bool:
        return self.kind == "unmerged"

    def letter(self, staged: bool) -> str:
        """The one-letter badge VS Code shows."""
        if self.kind == "untracked":
            return "U"
        if self.kind == "unmerged":
            return "!"
        code = self.x if staged else self.y
        return {"M": "M", "T": "M", "A": "A", "D": "D", "R": "R", "C": "C"}.get(code, code)


@dataclass
class Status:
    branch: str = ""             # "" when detached
    oid: str = ""                # "" for a repository without commits
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    entries: list[Entry] = field(default_factory=list)

    @property
    def staged(self) -> list[Entry]:
        return [e for e in self.entries if e.staged]

    @property
    def unstaged(self) -> list[Entry]:
        return [e for e in self.entries if e.unstaged]

    @property
    def conflicts(self) -> list[Entry]:
        return [e for e in self.entries if e.conflicted]

    @property
    def count(self) -> int:
        """Number of changed paths (each counted once), for the badge."""
        return len({e.path for e in self.entries if e.kind != "ignored"})

    def decorations(self) -> dict[str, str]:
        """Path → letter for the explorer: conflicts first, then work-tree
        changes, then staged ones."""
        out: dict[str, str] = {}
        for e in self.entries:
            if e.kind == "ignored":
                continue
            if e.conflicted:
                out[e.path] = "!"
            elif e.unstaged:
                out.setdefault(e.path, e.letter(False))
            elif e.staged:
                out.setdefault(e.path, e.letter(True))
        return out


def status_args() -> list[str]:
    return ["status", "--porcelain=v2", "-z", "--branch", "--untracked-files=all"]


def parse_status(data: str) -> Status:
    """Parse ``git status --porcelain=v2 -z --branch`` output."""
    st = Status()
    parts = data.split("\0")
    i = 0
    while i < len(parts):
        rec = parts[i]
        i += 1
        if not rec:
            continue
        if rec.startswith("# "):
            key, _, val = rec[2:].partition(" ")
            if key == "branch.oid":
                st.oid = "" if val == "(initial)" else val
            elif key == "branch.head":
                st.branch = "" if val == "(detached)" else val
            elif key == "branch.upstream":
                st.upstream = val
            elif key == "branch.ab":
                m = re.match(r"\+(\d+) -(\d+)", val)
                if m:
                    st.ahead, st.behind = int(m.group(1)), int(m.group(2))
            continue
        t = rec[0]
        if t == "1":
            f = rec.split(" ", 8)
            if len(f) == 9:
                st.entries.append(Entry(f[8], f[1][0], f[1][1], "", "changed"))
        elif t == "2":
            f = rec.split(" ", 9)
            if len(f) == 10:
                orig = parts[i] if i < len(parts) else ""
                i += 1
                st.entries.append(Entry(f[9], f[1][0], f[1][1], orig, "renamed"))
        elif t == "u":
            f = rec.split(" ", 10)
            if len(f) == 11:
                st.entries.append(Entry(f[10], f[1][0], f[1][1], "", "unmerged"))
        elif t == "?":
            st.entries.append(Entry(rec[2:], "?", "?", "", "untracked"))
        elif t == "!":
            st.entries.append(Entry(rec[2:], "!", "!", "", "ignored"))
    return st


# ---------------------------------------------------------------------------
# Log

_FS = "\x1f"
LOG_FORMAT = _FS.join(["%H", "%h", "%an", "%ae", "%at", "%P", "%s", "%B"])


@dataclass
class Commit:
    hash: str
    short: str
    author: str
    email: str
    time: int
    parents: list[str]
    subject: str
    body: str = ""

    @property
    def ai_assisted(self) -> bool:
        return self.subject.startswith("[AI-assisted]")


def log_args(n: int = 200, path: str | None = None, rev: str = "HEAD") -> list[str]:
    args = ["log", "-z", f"--format={LOG_FORMAT}", f"-n{n}"]
    if path:
        args += ["--follow", rev, "--", path]
    else:
        args.append(rev)
    return args


def parse_log(data: str) -> list[Commit]:
    out = []
    for rec in data.split("\0"):
        rec = rec.lstrip("\n")
        if not rec:
            continue
        f = rec.split(_FS, 7)
        if len(f) < 7:
            continue
        try:
            t = int(f[4])
        except ValueError:
            t = 0
        out.append(Commit(f[0], f[1], f[2], f[3], t, f[5].split(), f[6], f[7] if len(f) > 7 else ""))
    return out


# ---------------------------------------------------------------------------
# Local operations (argument lists; paths are relative to the repository root)

def stage_args(paths: list[str]) -> list[str]:
    return ["add", "-A", "--", *paths]


def stage_all_args() -> list[str]:
    return ["add", "-A"]


def unstage_args(paths: list[str]) -> list[str]:
    # `git reset -- paths` also works before the first commit (an unborn HEAD).
    return ["reset", "-q", "--", *paths]


def unstage_all_args() -> list[str]:
    return ["reset", "-q"]


def discard_args(paths: list[str]) -> list[str]:
    """Discard work-tree changes of tracked files (back to the index)."""
    return ["restore", "--worktree", "--", *paths]


def commit_args(amend: bool = False, message: bool = True) -> list[str]:
    """Commit with the message read from standard input."""
    args = ["commit"]
    if amend:
        args.append("--amend")
    args += ["-F", "-"] if message else ["--no-edit"]
    return args


def diff_args(path: str, staged: bool) -> list[str]:
    args = ["diff", "--no-color", "--no-ext-diff"]
    if staged:
        args.append("--cached")
    return args + ["--", path]


def untracked_diff_args(path: str) -> list[str]:
    return ["diff", "--no-color", "--no-ext-diff", "--no-index", "--", os.devnull, path]


def show_args(rev: str, path: str | None = None) -> list[str]:
    args = ["show", "--no-color", "--no-ext-diff", "--stat", "--patch", "--format=fuller", rev]
    if path:
        args += ["--", path]
    return args


def head_message_args() -> list[str]:
    return ["log", "-1", "--format=%B", "HEAD"]


# ---------------------------------------------------------------------------
# Display

def relative_time(t: int, now: float | None = None) -> str:
    now = time.time() if now is None else now
    d = max(0, int(now - t))
    for limit, unit, size in ((60, "second", 1), (3600, "minute", 60), (86400, "hour", 3600),
                              (86400 * 7, "day", 86400), (86400 * 30, "week", 86400 * 7),
                              (86400 * 365, "month", 86400 * 30)):
        if d < limit:
            n = max(1, d // size) if unit != "second" else d
            if unit == "second":
                return "just now" if d < 45 else "1 minute ago"
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    n = d // (86400 * 365)
    return f"{n} year{'s' if n != 1 else ''} ago"


def short_time(t: int, now: float | None = None) -> str:
    """Compact form for narrow lists: 5m, 3h, 2d, 4w, 6mo, 2y."""
    now = time.time() if now is None else now
    d = max(0, int(now - t))
    for limit, suffix, size in ((3600, "m", 60), (86400, "h", 3600), (86400 * 7, "d", 86400),
                                (86400 * 30, "w", 86400 * 7), (86400 * 365, "mo", 86400 * 30)):
        if d < limit:
            return f"{max(1, d // size)}{suffix}" if d >= 60 else "now"
    return f"{d // (86400 * 365)}y"
