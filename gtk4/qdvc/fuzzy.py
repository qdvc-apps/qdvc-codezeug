"""Fuzzy matching for Quick Open and the Command Palette.

The query's characters must appear in the candidate in order (ignoring
case and spaces). Among the ways they can appear, the score prefers
matches at the start of words (after ``/ _ - . space`` or at a lower-to-
upper case change), consecutive runs, and matches in the file name rather
than its folders. It is a heuristic in the spirit of VS Code's and fzf's,
built to stay fast in Python over tens of thousands of paths: a cheap
subsequence test discards most candidates before any scoring.
"""

from __future__ import annotations

import heapq

_SEPARATORS = "/\\_-. :"

BONUS_BOUNDARY = 8
BONUS_FIRST = 12
BONUS_CONSECUTIVE = 6
PENALTY_GAP = 1
BASENAME_BONUS = 20


def _is_subsequence(q: str, s: str) -> bool:
    pos = 0
    find = s.find
    for ch in q:
        pos = find(ch, pos)
        if pos < 0:
            return False
        pos += 1
    return True


def _boundary(text: str, i: int) -> bool:
    if i == 0:
        return True
    prev = text[i - 1]
    if prev in _SEPARATORS:
        return True
    return prev.islower() and text[i].isupper()


def _score_positions(query: str, text: str, low: str) -> tuple[int, list[int]] | None:
    """Greedy match that prefers word boundaries: for each query character,
    take the next boundary occurrence if one comes before the next plain
    occurrence's run would, else the next occurrence. Then score."""
    positions: list[int] = []
    pos = 0
    n = len(low)
    for qi, ch in enumerate(query):
        first = low.find(ch, pos)
        if first < 0:
            return None
        chosen = first
        if not (positions and first == positions[-1] + 1):
            # Look ahead for a boundary occurrence of this character, but only
            # if the rest of the query can still be matched after it.
            j = first
            while j >= 0 and j < n:
                if _boundary(text, j):
                    if _is_subsequence(query[qi + 1:], low[j + 1:]):
                        chosen = j
                    break
                j = low.find(ch, j + 1)
        positions.append(chosen)
        pos = chosen + 1
    score = 0
    prev = -2
    for p in positions:
        score += 1
        if p == prev + 1:
            score += BONUS_CONSECUTIVE
        elif prev >= 0:
            score -= min(PENALTY_GAP * (p - prev - 1), 6)
        if _boundary(text, p):
            score += BONUS_FIRST if p == 0 else BONUS_BOUNDARY
        prev = p
    return score, positions


def score(query: str, candidate: str) -> tuple[int, list[int]] | None:
    """(score, matched character positions in ``candidate``) or None.
    Queries containing ``/`` match the whole path; others prefer the part
    after the last ``/``."""
    q = query.replace(" ", "").lower()
    if not q:
        return 0, []
    low = candidate.lower()
    if not _is_subsequence(q, low):
        return None
    cut = candidate.rfind("/") + 1
    if "/" not in q and cut > 0:
        base_low = low[cut:]
        if _is_subsequence(q, base_low):
            r = _score_positions(q, candidate[cut:], base_low)
            if r is not None:
                s, pos = r
                bonus = BASENAME_BONUS
                if base_low.startswith(q):
                    bonus += 10
                if base_low == q or base_low.rsplit(".", 1)[0] == q:
                    bonus += 15
                return s + bonus - len(candidate) // 40, [p + cut for p in pos]
    r = _score_positions(q, candidate, low)
    if r is None:
        return None
    s, pos = r
    return s - len(candidate) // 20, pos


def filter_sorted(query: str, candidates, key=lambda c: c, limit: int = 200) -> list[tuple[object, list[int]]]:
    """The best ``limit`` candidates for ``query``, best first, each with
    its matched positions. An empty query keeps the given order."""
    if not query.strip():
        out = []
        for c in candidates:
            out.append((c, []))
            if len(out) >= limit:
                break
        return out
    scored = []
    for idx, c in enumerate(candidates):
        r = score(query, key(c))
        if r is not None:
            scored.append((r[0], -idx, c, r[1]))
    best = heapq.nlargest(limit, scored, key=lambda t: (t[0], t[1]))
    return [(c, pos) for _s, _i, c, pos in best]


def highlight_markup(text: str, positions: list[int], escape) -> str:
    """Pango markup for ``text`` with the matched positions in bold.
    ``escape`` is GLib.markup_escape_text (passed in to keep this module
    free of GTK)."""
    if not positions:
        return escape(text)
    pset = set(positions)
    out = []
    run = []
    bold = None
    for i, ch in enumerate(text):
        b = i in pset
        if bold is None:
            bold = b
        if b != bold:
            chunk = escape("".join(run))
            out.append(f"<b>{chunk}</b>" if bold else chunk)
            run = []
            bold = b
        run.append(ch)
    if run:
        chunk = escape("".join(run))
        out.append(f"<b>{chunk}</b>" if bold else chunk)
    return "".join(out)
