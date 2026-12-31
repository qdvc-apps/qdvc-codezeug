"""Support for the Vibecoding Recordkeeping Specification
(https://github.com/blairwang-online/vibecoding-recordkeeping-specification).

A workspace follows it when it has a chat-log folder (Rule A1:
``ai-assistance-logs/``, or ``ai-assistance/``, ``vibe-coding/`` or
``vibe-coding-logs/``). A Markdown file in such a folder is a log. This
module checks a log against the rules that concern its text and its
commits, and builds the line Rule B4 asks for.

The checks come from the specification's wording, each tagged with its
rule. Its MUSTs are errors: the file name, the level-1 title, level-2
headings numbered 1, 2, 3… in "N. Title" form, and a recorded hash that
doesn't exist. What it recommends, and departures that are probably
mistakes, are warnings: missing model information, a title other than
"User request" or "LLM response", turns that don't alternate, commit titles
without the ``[AI-assisted] [type]`` tags, a missing ``Co-authored-by``
trailer, hashes not on the current branch or out of order, and AI-assisted
commits that no log records. Variations seen in real logs are accepted
where the specification allows them: a "Clarifying questions" turn
between a request and its response (Rule A4), and the hash written with or
without backticks.
"""

from __future__ import annotations

import datetime
import difflib
import os
import re
from dataclasses import dataclass, field

LOG_DIR_NAMES = ("ai-assistance-logs", "ai-assistance", "vibe-coding", "vibe-coding-logs")
SPEC_URL = "https://github.com/blairwang-online/vibecoding-recordkeeping-specification"

COMMIT_TYPES = ("feat", "fix", "refactor", "docs", "chore")
_NAME = re.compile(r"^(\d{4})-(\d{2})-(\d{2})-([A-Za-z0-9][A-Za-z0-9._-]*)\.md$")
_H1 = re.compile(r"^ {0,3}# +(.+?)\s*#*\s*$")
_H2 = re.compile(r"^ {0,3}## (?!#)(.*?)\s*#*\s*$")
_H2_FORM = re.compile(r"^(\d+)\.\s+(.+?)\s*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_COMMITTED = re.compile(r"^\s*_Committed as `?([0-9a-fA-F]{7,64})`?_\s*$")
_COMMITTED_LOOSE = re.compile(r"committed as", re.IGNORECASE)
_DATE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_AI_TITLE = re.compile(r"^\[AI-assisted\] \[(" + "|".join(COMMIT_TYPES) + r")\] \S")
_COAUTHOR = re.compile(r"^Co-authored-by:\s*\S.*<[^>]+>\s*$", re.MULTILINE | re.IGNORECASE)

KIND_TITLES = {"user request": "request", "llm response": "response", "clarifying questions": "clarify",
               "clarifying question": "clarify"}


@dataclass
class Issue:
    line: int                    # 0-based; -1 for the file as a whole
    severity: str                # error warning info
    rule: str                    # "A2", "B4"…
    message: str


@dataclass
class Turn:
    number: int | None
    title: str
    kind: str                    # request response clarify other
    line: int
    guess: str = ""              # for "other": the kind a near-miss title was probably meant to be


@dataclass
class CommitLine:
    hash: str
    line: int
    turn: int                    # index into Log.turns, -1 before the first turn


@dataclass
class Log:
    title_line: int = -1
    title: str = ""
    model: str = ""
    turns: list[Turn] = field(default_factory=list)
    commits: list[CommitLine] = field(default_factory=list)
    loose_commits: list[int] = field(default_factory=list)   # lines that look like a commit line but aren't one
    bad_h2: list[tuple[int, str]] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Detection

def log_dirs(root: str, depth: int = 2) -> list[str]:
    """Chat-log folders under ``root`` (down to ``depth`` levels)."""
    out = []

    def walk(folder: str, d: int):
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            return
        for e in entries:
            if not e.is_dir(follow_symlinks=False) or e.name.startswith(".") or e.name in ("node_modules",):
                continue
            if e.name in LOG_DIR_NAMES:
                out.append(e.path)
            if d > 1:
                walk(e.path, d - 1)
    if root:
        walk(root, depth)
    return out


def is_log_path(path: str | None, root: str | None) -> bool:
    """Whether ``path`` is a chat log: a Markdown file in a chat-log folder
    inside ``root`` (READMEs excepted)."""
    if not path or not root or not path.lower().endswith(".md"):
        return False
    if os.path.basename(path).lower() in ("readme.md", "index.md"):
        return False
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        return False
    if rel.startswith(".."):
        return False
    parts = rel.split(os.sep)[:-1]
    return any(p in LOG_DIR_NAMES for p in parts)


def logs_in(folder: str) -> list[str]:
    try:
        return sorted(os.path.join(folder, n) for n in os.listdir(folder)
                      if n.lower().endswith(".md") and n.lower() not in ("readme.md", "index.md"))
    except OSError:
        return []


# ---------------------------------------------------------------------------
# Parsing

def parse(text: str) -> Log:
    log = Log()
    lines = text.split("\n")
    fence = None
    first_content = None
    for i, raw in enumerate(lines):
        line = raw.rstrip("\r")
        fm = _FENCE.match(line)
        if fence is not None:
            if fm and fm.group(1)[0] == fence[0] and len(fm.group(1)) >= len(fence):
                fence = None
            continue
        if fm:
            fence = fm.group(1)
            continue
        if first_content is None and line.strip():
            first_content = i
        m = _H1.match(line)
        if m and log.title_line < 0 and not line.lstrip().startswith("##"):
            log.title_line = i
            log.title = m.group(1)
            continue
        m = _H2.match(line)
        if m:
            heading = m.group(1)
            hm = _H2_FORM.match(heading)
            if hm:
                title = hm.group(2)
                key = title.strip().rstrip(".:").casefold()
                kind = KIND_TITLES.get(key, "other")
                turn = Turn(int(hm.group(1)), title, kind, i)
                if kind == "other":
                    # A near miss ("User requesst") is flagged as a typo but still
                    # counts as what it was meant to be when checking alternation.
                    close = difflib.get_close_matches(key, list(KIND_TITLES), n=1, cutoff=0.8)
                    turn.guess = KIND_TITLES[close[0]] if close else ""
                log.turns.append(turn)
            else:
                log.bad_h2.append((i, heading))
                log.turns.append(Turn(None, heading, "other", i))
            continue
        m = _COMMITTED.match(line)
        if m:
            log.commits.append(CommitLine(m.group(1).lower(), i, len(log.turns) - 1))
            continue
        if _COMMITTED_LOOSE.search(line) and line.strip().startswith(("_", "*", "Committed")):
            log.loose_commits.append(i)
    # Model information: the first paragraph after the title, before any heading.
    if log.title_line >= 0:
        for line in lines[log.title_line + 1:]:
            s = line.strip()
            if not s:
                continue
            if not s.startswith("#"):
                log.model = s
            break
    log._first_content = first_content
    return log


# ---------------------------------------------------------------------------
# Checks on the text

def check_text(path: str, text: str, log: Log | None = None) -> list[Issue]:
    log = log or parse(text)
    issues: list[Issue] = []
    name = os.path.basename(path)
    nm = _NAME.match(name)
    file_date = None
    if not nm:
        issues.append(Issue(-1, "error", "A2", f"The file name “{name}” isn't YYYY-MM-DD-toolname.md "
                                               "(e.g. 2026-07-14-claude.md, or 2026-07-06-claude-1.md)."))
    else:
        try:
            file_date = datetime.date(int(nm.group(1)), int(nm.group(2)), int(nm.group(3)))
        except ValueError:
            issues.append(Issue(-1, "error", "A2", f"The file name's date {nm.group(1)}-{nm.group(2)}-"
                                                   f"{nm.group(3)} isn't a real date."))

    first = getattr(log, "_first_content", None)
    if log.title_line < 0:
        issues.append(Issue(0, "error", "A2", "The log doesn't start with a level-1 heading "
                                              "(e.g. “# 2026-07-14 Conversation with Claude”)."))
    else:
        if first is not None and first != log.title_line:
            issues.append(Issue(first, "warning", "A2", "Text before the level-1 heading; the log should start "
                                                        "with it."))
        dm = _DATE.search(log.title)
        if dm and file_date is not None and dm.group(1) != file_date.isoformat():
            issues.append(Issue(log.title_line, "warning", "A2",
                                f"The title's date {dm.group(1)} differs from the file name's {file_date}."))
        if not log.model:
            issues.append(Issue(log.title_line, "warning", "A2",
                                "No model information under the title (e.g. “Opus 4.8 High”), where available."))

    for line, heading in log.bad_h2:
        issues.append(Issue(line, "error", "A3",
                            f"“## {heading}” isn't a numbered turn heading (“## N. User request” or "
                            "“## N. LLM response”). Inside a response, demote level-2 headings to level 3."))

    expected = 1
    prev_kind = None
    for t in log.turns:
        if t.number is not None:
            if t.number != expected:
                issues.append(Issue(t.line, "error", "A3",
                                    f"Turn number {t.number}, expected {expected}: number the turns 1, 2, 3… "
                                    "through the whole log."))
            expected = t.number + 1
        else:
            expected += 1
        if t.number is not None and t.kind == "other":
            issues.append(Issue(t.line, "warning", "A3",
                                f"“{t.title}” isn't “User request” or “LLM response” (or “Clarifying "
                                "questions”, Rule A4); a typo?"))
        kind = t.kind if t.kind != "other" else t.guess
        if kind in ("request", "response", "clarify"):
            if prev_kind is None and kind != "request":
                issues.append(Issue(t.line, "warning", "A3", "The first turn should be a user request."))
            elif kind == "request" and prev_kind == "request":
                issues.append(Issue(t.line, "warning", "A3", "Two user requests in a row: is a response missing?"))
            elif kind == "response" and prev_kind == "response":
                issues.append(Issue(t.line, "warning", "A3",
                                    "Two LLM responses in a row: is a user request missing?"))
            elif kind == "clarify" and prev_kind != "request":
                issues.append(Issue(t.line, "warning", "A4",
                                    "Clarifying questions usually follow the user request they are about."))
            prev_kind = kind

    lines = text.split("\n")
    for i, t in enumerate(log.turns):
        if t.kind != "clarify":
            continue
        end = log.turns[i + 1].line if i + 1 < len(log.turns) else len(lines)
        body = "\n".join(lines[t.line + 1:end])
        q_and_a = re.search(r"(^|\s|\*\*|_)Q\s*:", body) and re.search(r"(^|\s|\*\*|_)A\s*:", body)
        # The form the QDVC logs use, and the specification is moving to: each question
        # in bold, ending in a line break, with the answer on the next line.
        bold = re.search(r"(?m)^\*\*.+\*\*(  |\\)$\n\S", body)
        if not q_and_a and not bold:
            issues.append(Issue(t.line, "info", "A4",
                                "Mark each question (“Q:”, or in bold with the answer on the next line) and "
                                "its answer (“A:”)."))

    for line in log.loose_commits:
        issues.append(Issue(line, "warning", "B4",
                            "This looks like a commit record but isn't in the form “_Committed as <hash>_”."))
    seen: dict[str, int] = {}
    for c in log.commits:
        if c.turn < 0 or log.turns[c.turn].kind != "response":
            issues.append(Issue(c.line, "warning", "B4",
                                "A commit record belongs at the end of the LLM response whose work it commits."))
        if c.hash in seen:
            issues.append(Issue(c.line, "warning", "B4",
                                f"Commit {c.hash[:12]} is already recorded on line {seen[c.hash] + 1}."))
        seen.setdefault(c.hash, c.line)

    if log.turns:
        last = log.turns[-1]
        if last.kind == "request":
            issues.append(Issue(last.line, "info", "A3", "The last user request has no response logged yet."))
        responses = [i for i, t in enumerate(log.turns) if t.kind == "response"]
        if responses and not any(c.turn == responses[-1] for c in log.commits):
            issues.append(Issue(log.turns[responses[-1]].line, "info", "B4",
                                "The latest response has no commit recorded yet."))
    return issues


# ---------------------------------------------------------------------------
# Checks against Git

@dataclass
class CommitInfo:
    hash: str
    time: int
    subject: str
    body: str
    on_head: bool


def check_git(log: Log, resolved: dict[str, CommitInfo | None], head_history: list[CommitInfo],
              recorded_anywhere: set[str]) -> list[Issue]:
    """``resolved``: hash as written → its commit (None if it doesn't exist).
    ``head_history``: commits reachable from HEAD, newest first.
    ``recorded_anywhere``: full hashes recorded in any log of the workspace."""
    issues: list[Issue] = []
    prev: tuple[CommitLine, CommitInfo] | None = None
    order = {c.hash: i for i, c in enumerate(head_history)}
    for cl in log.commits:
        info = resolved.get(cl.hash)
        if info is None:
            issues.append(Issue(cl.line, "error", "B4",
                                f"Commit {cl.hash[:12]} isn't in this repository (a typo, not committed yet, or on "
                                "a branch that isn't here)."))
            continue
        if len(cl.hash) < 40 and len(info.hash) >= 40:
            issues.append(Issue(cl.line, "info", "B4", f"Abbreviated hash; the full one is {info.hash}."))
        if not info.on_head:
            issues.append(Issue(cl.line, "warning", "B4",
                                f"Commit {info.hash[:12]} isn't on the current branch."))
        if not _AI_TITLE.match(info.subject):
            issues.append(Issue(cl.line, "warning", "B1",
                                f"Commit {info.hash[:12]} (“{_short(info.subject)}”) doesn't start with "
                                "“[AI-assisted] [type]”, where type is feat, fix, refactor, docs or chore."))
        if not _COAUTHOR.search(info.body):
            issues.append(Issue(cl.line, "warning", "B3",
                                f"Commit {info.hash[:12]} has no “Co-authored-by:” trailer naming the AI tool."))
        if prev is not None:
            p_line, p_info = prev
            a, b = order.get(p_info.hash), order.get(info.hash)
            later = (b < a) if (a is not None and b is not None) else info.time >= p_info.time
            if not later and p_info.hash != info.hash:
                issues.append(Issue(cl.line, "warning", "B4",
                                    f"Commit {info.hash[:12]} is older than the one recorded on line "
                                    f"{p_line.line + 1}; records should follow the history."))
        prev = (cl, info)

    # AI-assisted commits between this log's first and last records that no log records.
    infos = [resolved.get(c.hash) for c in log.commits]
    idx = sorted(order[i.hash] for i in infos if i is not None and i.hash in order)
    if idx:
        newest, oldest = idx[0], idx[-1]
        missing = [c for c in head_history[newest:oldest + 1]
                   if _AI_TITLE.match(c.subject) and c.hash not in recorded_anywhere]
        for c in missing[:10]:
            issues.append(Issue(-1, "warning", "B4",
                                f"AI-assisted commit {c.hash[:12]} (“{_short(c.subject)}”) falls within this log's "
                                "commits but no log records it."))
    return issues


def unrecorded_ai_commits(head_history: list[CommitInfo], recorded_anywhere: set[str],
                          limit: int = 20) -> list[CommitInfo]:
    """The newest AI-assisted commits on HEAD that no log records: likely
    candidates for the next "Committed as" line."""
    out = []
    for c in head_history:
        if _AI_TITLE.match(c.subject) and c.hash not in recorded_anywhere:
            out.append(c)
            if len(out) >= limit:
                break
    return out


def _short(s: str, n: int = 60) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


# ---------------------------------------------------------------------------
# The commit line

def commit_line(full_hash: str) -> str:
    """Rule B4's record, as the specification's own logs write it."""
    return f"_Committed as {full_hash}_"


def commit_line_edit(lines: list[str], line: int, full_hash: str) -> tuple[int, int, list[str], int]:
    """Where and what to change to put the record at 0-based ``line``: on
    that line if it is blank, else on a new line after it, with a blank line
    on either side as the logs have it. Returns (first line to replace, line
    after the last one replaced, the replacement lines, the line the record
    ends up on)."""
    line = max(0, min(line, len(lines) - 1))
    record = commit_line(full_hash)
    if not lines[line].strip():
        start, end = line, line + 1
    else:
        start, end = line + 1, line + 1
    block = []
    if start > 0 and lines[start - 1].strip():
        block.append("")
    at = start + len(block)
    block.append(record)
    if end >= len(lines) or lines[end].strip():
        block.append("")
    return start, end, block, at


def insert_commit_line(text: str, line: int, full_hash: str) -> tuple[str, int]:
    """The text with the record inserted (see commit_line_edit), and the
    line the record is on."""
    lines = text.split("\n")
    start, end, block, at = commit_line_edit(lines, line, full_hash)
    return "\n".join(lines[:start] + block + lines[end:]), at


# ---------------------------------------------------------------------------
# Clarifying questions (Rule A4)

_TURN_NUMBER = re.compile(r"^( {0,3}##\s+)(\d+)(\.)")


def format_clarifying(pasted: str) -> str:
    """A clarifying-questions exchange as an AI tool copies it (blocks
    separated by blank lines, each a question line followed by the answer)
    in the form the QDVC logs use: the question in bold with two trailing
    spaces (a Markdown line break), the answer on the next line as it was."""
    text = pasted.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    out = []
    for block in re.split(r"\n[ \t]*\n", text):
        lines = [ln.rstrip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        q = lines[0].strip()
        if not (len(q) > 4 and q.startswith("**") and q.endswith("**")):
            q = f"**{q}**"
        out.append("\n".join([q + "  "] + lines[1:]))
    return "\n\n".join(out)


@dataclass
class LineEdit:
    start: int                   # first line replaced (0-based)
    end: int                     # line after the last one replaced (start == end: insert)
    lines: list[str]


@dataclass
class ClarifyingPlan:
    edits: list[LineEdit]        # bottom to top, so applying them in order keeps line numbers valid
    focus_line: int              # where the inserted text starts, after the edits
    heading: bool                # whether a new "N. Clarifying questions" turn was started
    renumbered: int              # later turns whose numbers went up by one


def plan_clarifying(text: str, cursor_line: int, pasted: str) -> ClarifyingPlan | None:
    """Where and how to put a pasted exchange: at the end of the turn the
    cursor is in. In a "Clarifying questions" turn the questions are added
    to it; anywhere else a new turn starts, numbered after the current one,
    and the turns after it are renumbered so the numbering stays 1, 2, 3…
    (Rule A3). None if there is nothing to insert."""
    body = format_clarifying(pasted)
    if not body:
        return None
    lines = text.split("\n")
    log = parse(text)
    idx = -1
    for i, t in enumerate(log.turns):
        if t.line <= cursor_line:
            idx = i
    cur = log.turns[idx] if idx >= 0 else None
    end = log.turns[idx + 1].line if idx + 1 < len(log.turns) else len(lines)
    floor = cur.line + 1 if cur is not None else (log.title_line + 1 if log.title_line >= 0 else 0)
    stop = end
    while stop > floor and not lines[stop - 1].strip():
        stop -= 1
    block = body.split("\n")
    heading = cur is None or cur.kind != "clarify"
    number = None
    if heading:
        number = (cur.number if cur is not None and cur.number is not None else 0) + 1
        block = [f"## {number}. Clarifying questions", ""] + block
    lead = [""] if stop > 0 else []
    insert = LineEdit(stop, end, lead + block + [""])
    renumber = []
    if number is not None:
        for t in log.turns[idx + 1:]:
            if t.number is None:
                continue
            m = _TURN_NUMBER.match(lines[t.line])
            if m:
                new = m.group(1) + str(t.number + 1) + m.group(3) + lines[t.line][m.end():]
                renumber.append(LineEdit(t.line, t.line + 1, [new]))
    edits = sorted(renumber + [insert], key=lambda e: e.start, reverse=True)
    return ClarifyingPlan(edits, stop + len(lead), heading, len(renumber))


def apply_line_edits(text: str, edits: list[LineEdit]) -> str:
    lines = text.split("\n")
    for e in edits:
        lines[e.start:e.end] = e.lines
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Starting a new log (Rules A1 and A2)

# Tools offered when starting a log: (name used in the title, file-name tool).
TOOLS = (("Claude", "claude"), ("ChatGPT", "chatgpt"), ("Gemini", "gemini"), ("Copilot", "copilot"),
         ("Le Chat", "lechat"), ("DeepSeek", "deepseek"), ("Grok", "grok"), ("Perplexity", "perplexity"))
DEFAULT_LOG_DIR = "ai-assistance-logs"


def tool_slug(name: str) -> str:
    """The file name's tool part (Rule A2: YYYY-MM-DD-toolname.md)."""
    for title, slug in TOOLS:
        if name.strip().casefold() == title.casefold():
            return slug
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return s or "ai"


def new_log_name(existing: set[str] | list[str], date: datetime.date, slug: str) -> str:
    """``YYYY-MM-DD-slug.md``, or ``-1``, ``-2``… for a further session with
    the same tool that day (Rule A2), the first name not in ``existing``."""
    names = {n.lower() for n in existing}
    base = f"{date.isoformat()}-{slug}"
    if f"{base}.md".lower() not in names:
        return f"{base}.md"
    n = 1
    while f"{base}-{n}.md".lower() in names:
        n += 1
    return f"{base}-{n}.md"


def new_log_text(date: datetime.date, tool: str, model: str = "") -> tuple[str, int]:
    """A new log's text (the level-1 title, model information when given,
    and the first turn's heading), and the line to start typing on."""
    lines = [f"# {date.isoformat()} Conversation with {tool.strip() or 'AI'}", ""]
    if model.strip():
        lines += [model.strip(), ""]
    lines += ["## 1. User request", "", "", ""]   # a blank line, the line to type on, the final newline
    return "\n".join(lines), len(lines) - 2


def default_log_dir(root: str) -> str:
    """Where a new log goes: the workspace's chat-log folder nearest the
    top (the first by name among equals), else ``ai-assistance-logs/``."""
    dirs = log_dirs(root)
    if not dirs:
        return os.path.join(root, DEFAULT_LOG_DIR)
    return min(dirs, key=lambda d: (os.path.relpath(d, root).count(os.sep), d))


def last_model(folder: str, slug: str) -> str:
    """The model information of the newest log in ``folder`` for this tool,
    to suggest for the next one."""
    pat = re.compile(r"^\d{4}-\d{2}-\d{2}-" + re.escape(slug) + r"(-\d+)?\.md$", re.IGNORECASE)

    def key(path):
        m = re.match(r"^(\d{4}-\d{2}-\d{2})-.*?(?:-(\d+))?\.md$", os.path.basename(path))
        return (m.group(1), int(m.group(2) or 0)) if m else ("", 0)
    for path in sorted((p for p in logs_in(folder) if pat.match(os.path.basename(p))), key=key, reverse=True):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                model = parse(f.read(4096)).model
        except OSError:
            continue
        if model and not model.startswith(("##", "_Committed")):
            return model
    return ""
