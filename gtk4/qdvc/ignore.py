"""Ignore rules in gitignore syntax, for Quick Open, Find in Files and the
explorer's exclude list.

Follows the pattern format in the gitignore manual
(https://git-scm.com/docs/gitignore, "PATTERN FORMAT"), not typical samples:

* blank lines match nothing; ``#`` starts a comment; ``\\#`` and ``\\!``
  escape a leading ``#`` or ``!``; trailing spaces are ignored unless
  escaped with a backslash;
* ``!`` negates: a path excluded by an earlier pattern is included again,
  except that nothing inside an excluded directory can be re-included;
* a trailing ``/`` matches directories only;
* a ``/`` at the start or in the middle anchors the pattern to the folder of
  the file it is in; otherwise it matches at any depth;
* ``*`` matches anything but ``/``, ``?`` one character but ``/``, and
  ``[...]`` a range; a leading ``**/`` matches in every folder, a trailing
  ``/**`` everything inside, ``/**/`` zero or more folders, and other runs
  of asterisks are plain asterisks;
* within one file the last matching pattern wins, and the file in a deeper
  folder overrides the one above it.

The preference lists (explorer and search excludes) are the same syntax,
read as if they were a ``.gitignore`` at the root of the workspace.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    base: str            # folder the rule's file is in, relative to the root ("" for the root)
    regex: re.Pattern
    negate: bool
    dir_only: bool
    source: str          # the pattern as written, for diagnostics


def _strip_trailing_spaces(line: str) -> str:
    end = len(line)
    while end > 0 and line[end - 1] == " ":
        # A space preceded by an odd number of backslashes is escaped.
        bs = 0
        i = end - 2
        while i >= 0 and line[i] == "\\":
            bs += 1
            i -= 1
        if bs % 2 == 1:
            break
        end -= 1
    return line[:end]


def _segment_regex(seg: str) -> str:
    out = []
    i, n = 0, len(seg)
    while i < n:
        c = seg[i]
        if c == "*":
            out.append("[^/]*")
            while i + 1 < n and seg[i + 1] == "*":
                i += 1
        elif c == "?":
            out.append("[^/]")
        elif c == "\\" and i + 1 < n:
            i += 1
            out.append(re.escape(seg[i]))
        elif c == "[":
            j = i + 1
            if j < n and seg[j] in "!^":
                j += 1
            if j < n and seg[j] == "]":
                j += 1
            while j < n and seg[j] != "]":
                j += 1
            if j >= n:
                out.append(re.escape(c))          # no closing bracket: a literal "["
            else:
                body = seg[i + 1:j]
                neg = body[:1] in ("!", "^")
                if neg:
                    body = body[1:]
                body = body.replace("\\", "\\\\")
                out.append("[" + ("^" if neg else "") + body + "]")
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def _glob_regex(pattern: str) -> str:
    if pattern == "**":
        return ".*"
    parts = pattern.split("/")
    out = ""
    last = len(parts) - 1
    for i, seg in enumerate(parts):
        if seg == "**":
            if i == 0:
                out += "(?:.*/)?"
            elif i == last:
                out += "/.*"
            else:
                out += "(?:/.*)?"
            continue
        if i > 0 and not (i == 1 and parts[0] == "**"):
            out += "/"
        out += _segment_regex(seg)
    return out


def compile_rule(line: str, base: str = "") -> Rule | None:
    """One line of a gitignore file as a Rule, or None for blanks and comments."""
    source = line.rstrip("\r\n")
    line = _strip_trailing_spaces(source)
    if not line or line.startswith("#"):
        return None
    negate = False
    if line.startswith("!"):
        negate = True
        line = line[1:]
    elif line.startswith("\\!") or line.startswith("\\#"):
        line = line[1:]
    dir_only = line.endswith("/")
    if dir_only:
        line = line[:-1]
    if not line:
        return None
    anchored = "/" in line
    if line.startswith("/"):
        line = line[1:]
    body = _glob_regex(line)
    if not anchored:
        body = "(?:.*/)?" + body
    try:
        regex = re.compile("\\A" + body + "\\Z", re.DOTALL)
    except re.error:
        return None
    return Rule(base.strip("/"), regex, negate, dir_only, source)


class IgnoreRules:
    """An ordered list of rules from one or more gitignore files."""

    def __init__(self, lines: list[str] | None = None, base: str = ""):
        self.rules: list[Rule] = []
        if lines:
            self.add_lines(lines, base)

    def add_lines(self, lines, base: str = "") -> None:
        for line in lines:
            rule = compile_rule(line, base)
            if rule is not None:
                self.rules.append(rule)

    def add_file(self, path: str, base: str = "") -> None:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                self.add_lines(f.read().splitlines(), base)
        except OSError:
            pass

    def __bool__(self) -> bool:
        return bool(self.rules)

    def match(self, rel: str, is_dir: bool) -> bool | None:
        """True if the last matching rule ignores ``rel``, False if it
        re-includes it, None if no rule matches. Parent folders are not
        checked here (see is_ignored)."""
        for rule in reversed(self.rules):
            if rule.dir_only and not is_dir:
                continue
            if rule.base:
                if not rel.startswith(rule.base + "/"):
                    continue
                sub = rel[len(rule.base) + 1:]
            else:
                sub = rel
            if rule.regex.match(sub):
                return not rule.negate
        return None

    def is_ignored(self, rel: str, is_dir: bool) -> bool:
        """Whether ``rel`` (relative to the root, with ``/``) is ignored,
        counting an ignored parent folder (which nothing can undo)."""
        rel = rel.strip("/")
        if not rel:
            return False
        parts = rel.split("/")
        for k in range(1, len(parts)):
            if self.match("/".join(parts[:k]), True):
                return True
        return bool(self.match(rel, is_dir))


def matches_any(patterns: IgnoreRules, rel: str, is_dir: bool = False) -> bool:
    """For include filters: whether any rule matches ``rel`` itself or one
    of its parent folders (a folder in the include list includes what is
    inside it)."""
    if not patterns:
        return True
    rel = rel.strip("/")
    parts = rel.split("/")
    for k in range(1, len(parts)):
        if patterns.match("/".join(parts[:k]), True):
            return True
    return bool(patterns.match(rel, is_dir))


def gitignore_for(root: str, rel_dir: str, rules: IgnoreRules) -> None:
    """Add the ``.gitignore`` of ``root/rel_dir`` (and, at the root, Git's
    ``.git/info/exclude``) to ``rules``."""
    folder = os.path.join(root, rel_dir) if rel_dir else root
    if not rel_dir:
        info = os.path.join(root, ".git", "info", "exclude")
        if os.path.isfile(info):
            rules.add_file(info, "")
    gi = os.path.join(folder, ".gitignore")
    if os.path.isfile(gi):
        rules.add_file(gi, rel_dir)
