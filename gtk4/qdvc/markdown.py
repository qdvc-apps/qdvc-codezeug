"""A Markdown parser for the preview: CommonMark's common constructs plus
GitHub's tables, task lists, strikethrough and bare-URL autolinks.

It produces a small tree (blocks containing inlines) that the GTK front-end
renders natively; there is no HTML and no web view. It follows the
CommonMark specification (https://spec.commonmark.org/) for structure:
ATX and setext headings, thematic breaks, fenced and indented code, block
quotes, bullet and ordered lists (with continuation by indentation), link
reference definitions, HTML blocks (shown as raw text), and paragraphs; and
inlines: backslash escapes, code spans, emphasis and strong emphasis with
left/right-flanking delimiter runs, links and images (inline and by
reference), autolinks and hard line breaks. It is not a complete
implementation: lazy continuation lines in block quotes and lists, and
some emphasis edge cases (the "rule of 3"), are simplified. Each block
records the source line it starts on, for scroll sync and Go to Line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Tree


@dataclass
class Inline:
    kind: str                       # text code emph strong strike link image break softbreak html
    text: str = ""
    children: list["Inline"] = field(default_factory=list)
    url: str = ""
    title: str = ""


@dataclass
class Block:
    kind: str                       # heading paragraph code quote list item table hr html
    line: int = 0                   # 0-based source line where the block starts
    level: int = 0                  # heading level; list nesting depth
    inlines: list[Inline] = field(default_factory=list)
    children: list["Block"] = field(default_factory=list)
    text: str = ""                  # code and html blocks
    info: str = ""                  # code block info string (language)
    ordered: bool = False
    start: int = 1
    tight: bool = True
    checked: bool | None = None     # task list items
    header: list[list[Inline]] = field(default_factory=list)
    aligns: list[str] = field(default_factory=list)
    rows: list[list[list[Inline]]] = field(default_factory=list)
    anchor: str = ""                # heading slug


# ---------------------------------------------------------------------------
# Block parsing

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_HR = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_BULLET = re.compile(r"^( {0,3})([-+*])(?:([ \t]+)(.*)|$)")
_ORDERED = re.compile(r"^( {0,3})(\d{1,9})([.)])(?:([ \t]+)(.*)|$)")
_QUOTE = re.compile(r"^ {0,3}> ?(.*)$")
_REFDEF = re.compile(r"^ {0,3}\[([^\]]+)\]:[ \t]*<?([^\s>]+)>?(?:[ \t]+(?:\"([^\"]*)\"|'([^']*)'|\(([^)]*)\)))?[ \t]*$")
_HTML_START = re.compile(r"^ {0,3}<(?:/?[A-Za-z][A-Za-z0-9-]*(?:\s|/?>|$)|!--|\?|![A-Z])")
_TABLE_DELIM = re.compile(r"^ {0,3}\|?[ \t]*:?-+:?[ \t]*(\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$")


def _expand_tabs(line: str) -> str:
    if "\t" not in line:
        return line
    out = []
    col = 0
    for ch in line:
        if ch == "\t":
            n = 4 - col % 4
            out.append(" " * n)
            col += n
        else:
            out.append(ch)
            col += 1
    return "".join(out)


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _blank(line: str) -> bool:
    return not line.strip()


def slugify(text: str) -> str:
    """GitHub-style heading anchor: lower case, punctuation removed, spaces
    to hyphens."""
    s = text.strip().lower()
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def _split_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    cells = []
    cur = []
    i = 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur.append("|")
            i += 2
            continue
        if c == "|":
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    cells.append("".join(cur).strip())
    return cells


class _BlockParser:
    def __init__(self, refs: dict):
        self.refs = refs

    def parse(self, lines: list[str], base: int, depth: int = 0) -> list[Block]:
        """Parse ``lines`` (already de-indented for nested containers);
        ``base`` is the source line of lines[0]."""
        blocks: list[Block] = []
        i = 0
        n = len(lines)
        para: list[str] = []
        para_start = 0

        def flush_para():
            nonlocal para
            if para:
                # Keep trailing spaces inside the paragraph: two of them make a hard break.
                text = "\n".join(p.lstrip() for p in para).rstrip()
                blocks.append(Block("paragraph", base + para_start, inlines=[], text=text))
                para = []

        while i < n:
            line = lines[i]
            if _blank(line):
                flush_para()
                i += 1
                continue
            ind = _indent(line)
            # Indented code (not inside a paragraph)
            if ind >= 4 and not para:
                start = i
                code = []
                while i < n and (_indent(lines[i]) >= 4 or _blank(lines[i])):
                    code.append(lines[i][4:] if not _blank(lines[i]) else "")
                    i += 1
                while code and not code[-1]:
                    code.pop()
                blocks.append(Block("code", base + start, text="\n".join(code)))
                continue
            m = _FENCE.match(line)
            if m and not (m.group(2)[0] == "`" and "`" in m.group(3)):
                flush_para()
                fence_ind, fence, info = len(m.group(1)), m.group(2), m.group(3).strip()
                start = i
                i += 1
                code = []
                while i < n:
                    close = re.match(r"^ {0,3}(" + re.escape(fence[0]) + r"{%d,})[ \t]*$" % len(fence), lines[i])
                    if close:
                        i += 1
                        break
                    ln = lines[i]
                    k = min(fence_ind, _indent(ln))
                    code.append(ln[k:])
                    i += 1
                blocks.append(Block("code", base + start, text="\n".join(code), info=info.split()[0] if info else ""))
                continue
            m = _ATX.match(line)
            if m:
                flush_para()
                level = len(m.group(1))
                text = (m.group(2) or "").strip()
                blocks.append(Block("heading", base + i, level=level, text=text))
                i += 1
                continue
            if para and _SETEXT.match(line) and ind < 4:
                level = 1 if line.strip()[0] == "=" else 2
                text = "\n".join(p.strip() for p in para)
                blocks.append(Block("heading", base + para_start, level=level, text=text))
                para = []
                i += 1
                continue
            if _HR.match(line):
                flush_para()
                blocks.append(Block("hr", base + i))
                i += 1
                continue
            m = _QUOTE.match(line)
            if m:
                flush_para()
                start = i
                inner = []
                while i < n:
                    qm = _QUOTE.match(lines[i])
                    if qm:
                        inner.append(qm.group(1))
                    elif not _blank(lines[i]) and inner and not _blank(inner[-1]) and not self._starts_block(lines[i]):
                        inner.append(lines[i])         # lazy continuation of a paragraph
                    else:
                        break
                    i += 1
                blocks.append(Block("quote", base + start, children=self.parse(inner, base + start, depth)))
                continue
            lm = _BULLET.match(line) or _ORDERED.match(line)
            if lm and not (para and lm.re is _ORDERED and lm.group(2) != "1") \
                    and not (para and (lm.lastindex is None or not (lm.group(lm.lastindex) or "").strip())):
                flush_para()
                i = self._list(lines, i, base, depth, blocks)
                continue
            # Tables: a header row followed by a delimiter row
            if not para and "|" in line and i + 1 < n and _TABLE_DELIM.match(lines[i + 1]) and "-" in lines[i + 1]:
                header = _split_row(line)
                delims = _split_row(lines[i + 1])
                if len(delims) == len(header):
                    aligns = []
                    for d in delims:
                        d = d.strip()
                        aligns.append("center" if d.startswith(":") and d.endswith(":") else
                                      "right" if d.endswith(":") else "left" if d.startswith(":") else "")
                    start = i
                    i += 2
                    rows = []
                    while i < n and not _blank(lines[i]) and "|" in lines[i] and not self._starts_block(lines[i]):
                        cells = _split_row(lines[i])
                        cells = (cells + [""] * len(header))[:len(header)]
                        rows.append(cells)
                        i += 1
                    b = Block("table", base + start, aligns=aligns)
                    b._raw_header = header
                    b._raw_rows = rows
                    blocks.append(b)
                    continue
            if not para and _HTML_START.match(line):
                start = i
                html = []
                while i < n and not _blank(lines[i]):
                    html.append(lines[i])
                    i += 1
                blocks.append(Block("html", base + start, text="\n".join(html)))
                continue
            if not para:
                m = _REFDEF.match(line)
                if m:
                    label = _norm_label(m.group(1))
                    if label not in self.refs:
                        self.refs[label] = (m.group(2), m.group(3) or m.group(4) or m.group(5) or "")
                    i += 1
                    continue
                para_start = i
            para.append(line)
            i += 1
        flush_para()
        return blocks

    def _starts_block(self, line: str) -> bool:
        return bool(_ATX.match(line) or _HR.match(line) or _FENCE.match(line) or _QUOTE.match(line)
                    or _BULLET.match(line) or _ORDERED.match(line))

    def _list(self, lines, i, base, depth, blocks) -> int:
        n = len(lines)
        first = _BULLET.match(lines[i]) or _ORDERED.match(lines[i])
        ordered = first.re is _ORDERED
        marker = first.group(3) if ordered else first.group(2)
        lst = Block("list", base + i, level=depth, ordered=ordered,
                    start=int(first.group(2)) if ordered else 1)
        saw_blank_between = False
        while i < n:
            m = _BULLET.match(lines[i]) or _ORDERED.match(lines[i])
            if not m or (m.re is _ORDERED) != ordered or (m.group(3) if ordered else m.group(2)) != marker:
                break
            if _HR.match(lines[i]) and not ordered:
                break
            lead = len(m.group(1))
            if ordered:
                marker_w = len(m.group(2)) + 1
                spaces, rest = m.group(4) or "", m.group(5) or ""
            else:
                marker_w = 1
                spaces, rest = m.group(3) or "", m.group(4) or ""
            pad = len(spaces) if 1 <= len(spaces) <= 4 else 1
            content_ind = lead + marker_w + pad
            if len(spaces) > 4:
                rest = " " * (len(spaces) - 1) + rest
            item_lines = [rest]
            start = i
            i += 1
            while i < n:
                ln = lines[i]
                if _blank(ln):
                    # Part of the item only if more indented content follows.
                    j = i
                    while j < n and _blank(lines[j]):
                        j += 1
                    if j < n and _indent(lines[j]) >= content_ind:
                        item_lines.extend([""] * (j - i))
                        saw_blank_between = True
                        i = j
                        continue
                    break
                if _indent(ln) >= content_ind:
                    item_lines.append(ln[content_ind:])
                    i += 1
                    continue
                if not self._starts_block(ln) and item_lines and not _blank(item_lines[-1]):
                    item_lines.append(ln.strip())       # lazy continuation
                    i += 1
                    continue
                break
            checked = None
            tm = re.match(r"^\[([ xX])\][ \t]+", item_lines[0])
            if tm:
                checked = tm.group(1) != " "
                item_lines[0] = item_lines[0][tm.end():]
            item = Block("item", base + start, level=depth, checked=checked,
                         children=self.parse(item_lines, base + start, depth + 1))
            lst.children.append(item)
            # A blank line between items makes the list loose.
            if i < n and _blank(lines[i]):
                j = i
                while j < n and _blank(lines[j]):
                    j += 1
                nm = j < n and (_BULLET.match(lines[j]) or _ORDERED.match(lines[j]))
                if nm and (nm.re is _ORDERED) == ordered and _indent(lines[j]) < content_ind:
                    saw_blank_between = True
                    i = j
                    continue
                break
        lst.tight = not saw_blank_between
        blocks.append(lst)
        return i


def _norm_label(s: str) -> str:
    return " ".join(s.split()).casefold()


# ---------------------------------------------------------------------------
# Inline parsing

_ESCAPABLE = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
_AUTOLINK = re.compile(r"<([A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*)>")
_EMAIL_AUTOLINK = re.compile(r"<([A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                             r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*)>")
_BARE_URL = re.compile(r"(?<![\w/])(?:https?://|www\.)[^\s<]*[^\s<?!.,:*_~)\]'\"]")
_PUNCT = set("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


class _Delim:
    __slots__ = ("char", "count", "orig", "node_index", "can_open", "can_close", "active")

    def __init__(self, char, count, node_index, can_open, can_close):
        self.char = char
        self.count = count
        self.orig = count
        self.node_index = node_index
        self.can_open = can_open
        self.can_close = can_close
        self.active = True


def parse_inlines(text: str, refs: dict | None = None) -> list[Inline]:
    return _InlineParser(refs or {}).parse(text)


class _InlineParser:
    def __init__(self, refs: dict):
        self.refs = refs

    def parse(self, text: str) -> list[Inline]:
        nodes: list[Inline] = []
        delims: list[_Delim] = []
        buf: list[str] = []
        i = 0
        n = len(text)

        def flush():
            if buf:
                nodes.append(Inline("text", "".join(buf)))
                buf.clear()

        while i < n:
            c = text[i]
            if c == "\\":
                if i + 1 < n and text[i + 1] == "\n":
                    flush()
                    nodes.append(Inline("break"))
                    i += 2
                    continue
                if i + 1 < n and text[i + 1] in _ESCAPABLE:
                    buf.append(text[i + 1])
                    i += 2
                    continue
                buf.append(c)
                i += 1
                continue
            if c == "`":
                run = len(text) - len(text[i:].lstrip("`"))
                run = 0
                while i + run < n and text[i + run] == "`":
                    run += 1
                close = self._find_backticks(text, i + run, run)
                if close >= 0:
                    flush()
                    code = text[i + run:close].replace("\n", " ")
                    if len(code) > 2 and code[0] == " " and code[-1] == " " and code.strip():
                        code = code[1:-1]
                    nodes.append(Inline("code", code))
                    i = close + run
                    continue
                buf.append("`" * run)
                i += run
                continue
            if c == "<":
                m = _AUTOLINK.match(text, i) or _EMAIL_AUTOLINK.match(text, i)
                if m:
                    flush()
                    url = m.group(1)
                    href = url if m.re is _AUTOLINK else "mailto:" + url
                    nodes.append(Inline("link", children=[Inline("text", url)], url=href))
                    i = m.end()
                    continue
                hm = re.match(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>|<!--.*?-->", text[i:], re.DOTALL)
                if hm:
                    flush()
                    nodes.append(Inline("html", hm.group(0)))
                    i += hm.end()
                    continue
            if c == "!" and i + 1 < n and text[i + 1] == "[":
                r = self._link(text, i + 1)
                if r is not None:
                    label, url, title, end = r
                    flush()
                    nodes.append(Inline("image", self._plain(label), url=url, title=title))
                    i = end
                    continue
            if c == "[":
                r = self._link(text, i)
                if r is not None:
                    label, url, title, end = r
                    flush()
                    nodes.append(Inline("link", children=self.parse(label), url=url, title=title))
                    i = end
                    continue
            if c in "*_~":
                j = i
                while j < n and text[j] == c:
                    j += 1
                count = j - i
                if c == "~" and count != 2:
                    buf.append(text[i:j])
                    i = j
                    continue
                before = text[i - 1] if i > 0 else " "
                after = text[j] if j < n else " "
                b_ws, a_ws = before.isspace(), after.isspace()
                b_p, a_p = before in _PUNCT, after in _PUNCT
                left = not a_ws and (not a_p or b_ws or b_p)
                right = not b_ws and (not b_p or a_ws or a_p)
                if c == "_":
                    can_open = left and (not right or b_p)
                    can_close = right and (not left or a_p)
                else:
                    can_open, can_close = left, right
                flush()
                nodes.append(Inline("text", text[i:j]))
                if can_open or can_close:
                    delims.append(_Delim(c, count, len(nodes) - 1, can_open, can_close))
                i = j
                continue
            if c == "\n":
                # Two or more trailing spaces make a hard break.
                trailing = len(buf) and "".join(buf).endswith("  ")
                stripped = "".join(buf).rstrip(" ")
                buf.clear()
                if stripped:
                    buf.append(stripped)
                flush()
                nodes.append(Inline("break" if trailing else "softbreak"))
                i += 1
                while i < n and text[i] == " ":
                    i += 1
                continue
            if c in "hw" and (i == 0 or not (text[i - 1].isalnum() or text[i - 1] in "/:")):
                m = _BARE_URL.match(text, i)
                if m:
                    flush()
                    url = m.group(0)
                    nodes.append(Inline("link", children=[Inline("text", url)],
                                        url=url if "://" in url else "http://" + url))
                    i = m.end()
                    continue
            buf.append(c)
            i += 1
        flush()
        self._emphasis(nodes, delims)
        return _merge_text(nodes)

    @staticmethod
    def _find_backticks(text: str, start: int, run: int) -> int:
        i = start
        n = len(text)
        while i < n:
            if text[i] == "`":
                j = i
                while j < n and text[j] == "`":
                    j += 1
                if j - i == run:
                    return i
                i = j
            else:
                i += 1
        return -1

    def _link(self, text: str, i: int):
        """At "[" in ``text``: (label, url, title, end) or None."""
        depth = 0
        j = i
        n = len(text)
        while j < n:
            ch = text[j]
            if ch == "\\":
                j += 2
                continue
            if ch == "`":
                run = 0
                while j + run < n and text[j + run] == "`":
                    run += 1
                close = self._find_backticks(text, j + run, run)
                j = close + run if close >= 0 else j + run
                continue
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= n:
            return None
        label = text[i + 1:j]
        k = j + 1
        if k < n and text[k] == "(":
            m = re.match(r"\(\s*(<[^>\n]*>|[^\s()]*(?:\([^\s()]*\)[^\s()]*)*)"
                         r"(?:\s+(\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|\((?:[^()\\]|\\.)*\)))?\s*\)", text[k:])
            if m:
                url = m.group(1)
                if url.startswith("<") and url.endswith(">"):
                    url = url[1:-1]
                title = m.group(2)[1:-1] if m.group(2) else ""
                return label, _unescape(url), _unescape(title), k + m.end()
        # Reference links: [text][ref], [text][], [text]
        m = re.match(r"\[([^\]]*)\]", text[k:]) if k < n and text[k] == "[" else None
        ref = (m.group(1) or label) if m else label
        hit = self.refs.get(_norm_label(ref))
        if hit:
            end = k + m.end() if m else k
            return label, hit[0], hit[1], end
        return None

    def _plain(self, text: str) -> str:
        out = []
        for node in self.parse(text):
            out.append(_text_of(node))
        return "".join(out)

    def _emphasis(self, nodes: list[Inline], delims: list[_Delim]) -> None:
        """CommonMark's "process emphasis", simplified: match each closer with
        the nearest earlier opener of the same character, wrapping the nodes
        between them."""
        ci = 0
        while ci < len(delims):
            closer = delims[ci]
            if not (closer.can_close and closer.active and closer.count > 0):
                ci += 1
                continue
            oi = ci - 1
            opener = None
            while oi >= 0:
                o = delims[oi]
                if o.char == closer.char and o.can_open and o.active and o.count > 0:
                    if (o.can_close or closer.can_open) and (o.orig + closer.orig) % 3 == 0 \
                            and not (o.orig % 3 == 0 and closer.orig % 3 == 0):
                        oi -= 1
                        continue
                    opener = o
                    break
                oi -= 1
            if opener is None:
                ci += 1
                continue
            if closer.char == "~":
                use, kind = 2, "strike"
            else:
                use = 2 if opener.count >= 2 and closer.count >= 2 else 1
                kind = "strong" if use == 2 else "emph"
            a, b = opener.node_index, closer.node_index
            inner = [x for x in nodes[a + 1:b] if x is not None]
            wrapper = Inline(kind, children=inner)
            for k in range(a + 1, b):
                nodes[k] = None
            nodes[a + 1] = wrapper
            opener.count -= use
            closer.count -= use
            nodes[a].text = nodes[a].text[:opener.count]
            nodes[b].text = nodes[b].text[:closer.count]
            for d in delims[oi + 1:ci]:
                d.active = False
            if closer.count == 0:
                ci += 1
        # Remove emptied markers and the placeholders.
        nodes[:] = [x for x in nodes if x is not None and not (x.kind == "text" and x.text == "")]


def _unescape(s: str) -> str:
    return re.sub(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])", r"\1", s)


def _merge_text(nodes: list[Inline]) -> list[Inline]:
    out: list[Inline] = []
    for nd in nodes:
        if nd.children:
            nd.children = _merge_text(nd.children)
        if nd.kind == "text" and out and out[-1].kind == "text" and not out[-1].children:
            out[-1] = Inline("text", out[-1].text + nd.text)
        else:
            out.append(nd)
    return out


def _text_of(node: Inline) -> str:
    if node.kind in ("text", "code", "html"):
        return node.text
    if node.kind == "image":
        return node.text
    if node.kind in ("break", "softbreak"):
        return " "
    return "".join(_text_of(c) for c in node.children)


def plain_text(inlines: list[Inline]) -> str:
    return "".join(_text_of(n) for n in inlines)


# ---------------------------------------------------------------------------
# Entry point

def parse(text: str) -> list[Block]:
    """Parse a Markdown document into blocks with their inlines filled in."""
    lines = [_expand_tabs(ln) for ln in re.split(r"\r\n|\r|\n", text)]
    refs: dict = {}
    blocks = _BlockParser(refs).parse(lines, 0)
    _fill_inlines(blocks, refs, {})
    return blocks


def _fill_inlines(blocks: list[Block], refs: dict, slugs: dict) -> None:
    ip = _InlineParser(refs)
    for b in blocks:
        if b.kind in ("paragraph", "heading"):
            b.inlines = ip.parse(b.text)
            if b.kind == "heading":
                base = slugify(plain_text(b.inlines))
                n = slugs.get(base, 0)
                slugs[base] = n + 1
                b.anchor = base if n == 0 else f"{base}-{n}"
        elif b.kind == "table":
            b.header = [ip.parse(c) for c in getattr(b, "_raw_header", [])]
            b.rows = [[ip.parse(c) for c in row] for row in getattr(b, "_raw_rows", [])]
        if b.children:
            _fill_inlines(b.children, refs, slugs)


def headings(blocks: list[Block]) -> list[Block]:
    """Every heading, in order (descending into quotes and lists)."""
    out = []
    for b in blocks:
        if b.kind == "heading":
            out.append(b)
        if b.children:
            out.extend(headings(b.children))
    return out


def is_markdown_path(path: str | None) -> bool:
    return bool(path) and path.lower().endswith((".md", ".markdown", ".mdown", ".mkd", ".mdx"))
