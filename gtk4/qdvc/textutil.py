"""Pure text helpers for the editor: indentation detection, comment
toggling, trailing whitespace."""

from __future__ import annotations

import re
from collections import Counter

_LEADING = re.compile(r"[ \t]*")


def detect_indentation(text: str, max_lines: int = 2000) -> tuple[bool | None, int | None]:
    """(insert spaces?, indent width) guessed from the file's leading
    whitespace, or (None, None) when there is too little to tell.

    Counts lines indented with tabs against lines indented with spaces, and
    for spaces takes the most common positive change in indentation between
    consecutive indented lines (VS Code's approach), restricted to 2, 3, 4,
    6 and 8.
    """
    tabs = spaces = 0
    deltas: Counter = Counter()
    prev = 0
    for i, line in enumerate(text.splitlines()):
        if i >= max_lines:
            break
        if not line.strip():
            continue
        lead = _LEADING.match(line).group(0)
        if lead.startswith("\t"):
            tabs += 1
            prev = 0
            continue
        n = len(lead)
        if n and "\t" not in lead:
            spaces += 1
        if n != prev:
            d = abs(n - prev)
            if d in (2, 3, 4, 6, 8):
                deltas[d] += 1
        prev = n
    if tabs == 0 and spaces == 0:
        return None, None
    if tabs > spaces:
        return False, None
    if not deltas:
        return True, None
    best = max(deltas.items(), key=lambda kv: (kv[1], -kv[0]))[0]
    # A file indented by 4 also shows deltas of 8 when blocks close two
    # levels at once; a file indented by 2 shows 4s. Prefer the smaller
    # width when it is nearly as common.
    for smaller in (2, 3, 4):
        if smaller < best and best % smaller == 0 and deltas[smaller] >= deltas[best] * 0.5:
            best = smaller
            break
    return True, best


def toggle_line_comment(lines: list[str], prefix: str) -> list[str]:
    """Comment or uncomment ``lines`` with a line-comment ``prefix`` (``#``,
    ``//``, ``--``). If every non-blank line is already commented, the
    prefix (and one space after it) is removed; otherwise the prefix and a
    space are inserted at the smallest indentation of the non-blank lines,
    so the block stays aligned. Blank lines are left alone."""
    body = [ln for ln in lines if ln.strip()]
    if not body:
        return list(lines)
    if all(ln.lstrip().startswith(prefix) for ln in body):
        out = []
        for ln in lines:
            if not ln.strip():
                out.append(ln)
                continue
            lead = _LEADING.match(ln).group(0)
            rest = ln[len(lead) + len(prefix):]
            if rest.startswith(" "):
                rest = rest[1:]
            out.append(lead + rest)
        return out
    indent = min(len(_LEADING.match(ln).group(0)) for ln in body)
    out = []
    for ln in lines:
        if not ln.strip():
            out.append(ln)
        else:
            out.append(ln[:indent] + prefix + " " + ln[indent:])
    return out


def toggle_block_comment(text: str, start: str, end: str) -> str:
    """Wrap ``text`` in a block comment, or unwrap it if it already is one
    (ignoring surrounding whitespace)."""
    stripped = text.strip()
    if stripped.startswith(start) and stripped.endswith(end) and len(stripped) >= len(start) + len(end):
        lead = text[:len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()):]
        inner = stripped[len(start):len(stripped) - len(end)]
        if inner.startswith(" "):
            inner = inner[1:]
        if inner.endswith(" "):
            inner = inner[:-1]
        return lead + inner + trail
    return f"{start} {text} {end}"


def trailing_whitespace_spans(text: str) -> list[tuple[int, int]]:
    """Character ranges of trailing spaces and tabs at the end of each line,
    in the order they appear (for removing from the end backwards)."""
    out = []
    for m in re.finditer(r"[ \t]+(?=\r?\n|\Z)", text):
        out.append((m.start(), m.end()))
    return out


def strip_trailing_whitespace(text: str) -> str:
    return re.sub(r"[ \t]+(?=\r?\n|\Z)", "", text)


# Typing one of these over a selection wraps the selection (VS Code's
# autoSurround): brackets and quotes in every file, and Markdown's emphasis,
# code and strikethrough marks in Markdown.
SURROUND_PAIRS = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"}
SURROUND_MARKDOWN = {"*": "*", "_": "_", "`": "`", "~": "~"}


def surround_closer(char: str, markdown: bool) -> str | None:
    """What closes ``char`` when it is typed over a selection, or None if
    typing it should replace the selection as usual."""
    if char in SURROUND_PAIRS:
        return SURROUND_PAIRS[char]
    if markdown:
        return SURROUND_MARKDOWN.get(char)
    return None


def surround(text: str, start: int, end: int, char: str, markdown: bool) -> tuple[str, int, int] | None:
    """``text`` with ``text[start:end]`` wrapped in ``char`` and its closer,
    and the new bounds of the wrapped text (still selected, so typing ``*``
    again makes it bold)."""
    close = surround_closer(char, markdown)
    if close is None or start == end:
        return None
    return text[:start] + char + text[start:end] + close + text[end:], start + len(char), end + len(char)
