"""Find and replace across a workspace (Find in Files).

Runs on a background thread in the front-end; everything here is plain
Python with a cancellation event. Text files are read as UTF-8 (with
undecodable bytes replaced for searching); files that look binary (a NUL
byte in the first 8 KB) or are larger than ``MAX_FILE_BYTES`` are skipped.
Replacing only touches files that decode as UTF-8 exactly, writes them
atomically, and keeps their line endings byte for byte.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field

from .fileindex import walk_files
from .fsutil import atomic_write
from .ignore import IgnoreRules, matches_any

MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_LINE_PREVIEW = 400
MAX_MATCHES = 20_000

# Line breaks as GTK's text buffer counts them (Pango's paragraph
# boundaries: \n, \r\n, \r and U+2029). Python's
# str.splitlines() also splits on form feeds, vertical tabs, \x1c-\x1e,
# \x85 and U+2028, which would put matches on the wrong line in files that
# contain them (form feeds are common in older C and Lisp sources).
_EOL = re.compile("\r\n|\r|\n|\u2029")


def split_lines(text: str, keepends: bool = False) -> list[str]:
    """``text`` split at the line breaks GTK counts (see _EOL)."""
    out = []
    pos = 0
    for m in _EOL.finditer(text):
        out.append(text[pos:m.end() if keepends else m.start()])
        pos = m.end()
    if pos < len(text):
        out.append(text[pos:])
    return out


@dataclass
class SearchQuery:
    text: str
    regex: bool = False
    case: bool = False
    word: bool = False
    include: str = ""
    exclude: str = ""


@dataclass
class LineMatch:
    line_no: int                      # 1-based
    text: str                         # the line (shortened around the match if very long)
    spans: list[tuple[int, int]]      # character offsets within ``text``
    col: int = 0                      # 0-based column of the first match in the full line


@dataclass
class FileResult:
    rel: str
    path: str
    matches: list[LineMatch] = field(default_factory=list)


def compile_query(q: SearchQuery) -> re.Pattern:
    """The query as a compiled pattern. Raises re.error for a bad regex."""
    body = q.text if q.regex else re.escape(q.text)
    if q.word:
        body = r"(?<!\w)(?:" + body + r")(?!\w)"
    flags = re.MULTILINE
    if not q.case:
        flags |= re.IGNORECASE
    return re.compile(body, flags)


def _preview(line: str, spans: list[tuple[int, int]]) -> tuple[str, list[tuple[int, int]]]:
    """Shorten a very long line around its first match, shifting the spans."""
    if len(line) <= MAX_LINE_PREVIEW:
        return line, spans
    start = max(0, spans[0][0] - 60)
    end = min(len(line), start + MAX_LINE_PREVIEW)
    text = ("…" if start else "") + line[start:end] + ("…" if end < len(line) else "")
    shift = 1 if start else 0
    out = []
    for a, b in spans:
        if a >= start and b <= end:
            out.append((a - start + shift, b - start + shift))
    return text, out


def read_text(path: str) -> str | None:
    """The file's text for searching, or None if it should be skipped."""
    try:
        st = os.stat(path)
        if st.st_size > MAX_FILE_BYTES:
            return None
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", errors="replace")


def search_text(text: str, pattern: re.Pattern, limit: int = MAX_MATCHES) -> list[LineMatch]:
    out: list[LineMatch] = []
    count = 0
    for i, line in enumerate(split_lines(text)):
        spans = []
        for m in pattern.finditer(line):
            if m.end() == m.start():
                continue                     # zero-width matches (e.g. ^) aren't useful here
            spans.append((m.start(), m.end()))
            count += 1
            if count >= limit:
                break
        if spans:
            preview, shown = _preview(line, spans)
            out.append(LineMatch(i + 1, preview, shown or [(0, 0)], spans[0][0]))
        if count >= limit:
            break
    return out


def search_workspace(root: str, q: SearchQuery, excludes: IgnoreRules, use_gitignore: bool,
                     cancel: threading.Event, on_result, max_matches: int = MAX_MATCHES) -> tuple[int, int, bool]:
    """Search every file under ``root``, calling ``on_result(FileResult)``
    for each file with matches (from this thread). Returns (files with
    matches, total matches, whether the search stopped at the limit)."""
    pattern = compile_query(q)
    include = IgnoreRules(_split(q.include))
    extra = IgnoreRules(_split(q.exclude))
    files, _ = walk_files(root, excludes, use_gitignore, cancel)
    files.sort(key=lambda r: r.lower())
    nfiles = total = 0
    for rel in files:
        if cancel.is_set():
            break
        if include and not matches_any(include, rel):
            continue
        if extra and extra.is_ignored(rel, False):
            continue
        path = os.path.join(root, rel)
        text = read_text(path)
        if text is None:
            continue
        matches = search_text(text, pattern, max_matches - total)
        if matches:
            nfiles += 1
            total += sum(len(m.spans) for m in matches)
            on_result(FileResult(rel, path, matches))
            if total >= max_matches:
                return nfiles, total, True
    return nfiles, total, False


def _split(text: str) -> list[str]:
    return [p.strip() for p in text.split(",") if p.strip()]


_DOLLAR = re.compile(r"\$(\d+|\{\w+\}|<\w+>|&|\$)")


def expand_template(template: str) -> str:
    """Convert VS Code-style ``$1``, ``${name}``, ``$<name>`` and ``$&`` in a
    regex replacement to Python's ``\\g<…>`` form, escaping other
    backslashes as literal text."""
    out = []
    pos = 0
    for m in _DOLLAR.finditer(template):
        out.append(template[pos:m.start()].replace("\\", "\\\\"))
        tok = m.group(1)
        if tok == "$":
            out.append("$")
        elif tok == "&":
            out.append("\\g<0>")
        else:
            out.append("\\g<" + tok.strip("{}<>") + ">")
        pos = m.end()
    out.append(template[pos:].replace("\\", "\\\\"))
    return "".join(out)


def replace_text(text: str, pattern: re.Pattern, replacement: str, regex: bool) -> tuple[str, int]:
    """(new text, number of replacements). Literal replacements are taken
    as written; regex replacements understand ``$1`` and ``\\1``-free
    templates (see expand_template)."""
    if regex:
        repl = expand_template(replacement)
        return pattern.subn(lambda m: m.expand(repl), text)
    return pattern.subn(lambda _m: replacement, text)


def replace_in_file(path: str, pattern: re.Pattern, replacement: str, regex: bool) -> int:
    """Replace in one file on disk. Returns the number of replacements;
    0 if the file isn't valid UTF-8 or can't be read. Line endings and a
    byte-order mark are kept."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return 0
    bom = data.startswith(b"\xef\xbb\xbf")
    try:
        text = data.decode("utf-8-sig" if bom else "utf-8")
    except UnicodeDecodeError:
        return 0
    out, count = replace_lines(text, pattern, replacement, regex)
    if count:
        atomic_write(path, (b"\xef\xbb\xbf" if bom else b"") + out.encode("utf-8"))
    return count


def replace_lines(text: str, pattern: re.Pattern, replacement: str, regex: bool) -> tuple[str, int]:
    """Replace within each line separately, so that patterns behave as in
    the search (which matches within lines) and the \\r of CRLF endings is
    never touched. Used for files on disk and for open buffers alike."""
    count = 0
    out = []
    for line in split_lines(text, keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        new, n = replace_text(body, pattern, replacement, regex)
        count += n
        out.append(new + ending)
    return "".join(out), count
