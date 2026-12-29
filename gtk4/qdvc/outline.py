"""Document outlines (symbols) for the Outline panel.

There is no language server: Python is read with its own ``ast`` module,
Markdown with qdvc.markdown, and other languages with line patterns whose
nesting follows indentation. The patterns are heuristics (they look for
declarations at the start of a line) and say nothing about code they don't
recognise; they never execute anything. Every symbol has a 0-based start and
end line, so the panel can show the symbol that contains the cursor.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field

from . import markdown


@dataclass
class Symbol:
    name: str
    kind: str                   # class function method struct enum interface trait module constant
                                # variable heading key section selector type impl
    line: int                   # 0-based
    end: int = -1               # 0-based, inclusive
    children: list["Symbol"] = field(default_factory=list)
    detail: str = ""

    def flat(self):
        yield self
        for c in self.children:
            yield from c.flat()


KIND_LETTERS = {
    "class": "C", "function": "f", "method": "m", "struct": "S", "enum": "E", "interface": "I",
    "trait": "T", "module": "M", "constant": "K", "variable": "v", "heading": "#", "key": "k",
    "section": "§", "selector": "s", "type": "t", "impl": "i", "field": "p",
}


# ---------------------------------------------------------------------------

def outline(text: str, language: str | None, filename: str = "") -> list[Symbol]:
    """Symbols of ``text``; ``language`` is a GtkSourceView language id
    (python3, js, rust…) or None, ``filename`` a fallback for guessing."""
    lang = (language or "").lower()
    if not lang:
        lang = _guess(filename)
    lines = text.split("\n")
    try:
        if lang in ("python", "python3"):
            syms = _python(text, lines)
        elif lang in ("markdown", "md"):
            syms = _markdown(text, len(lines))
        elif lang == "json":
            syms = _json(text, lines)
        elif lang in PATTERNS:
            syms = _patterns(lines, PATTERNS[lang], hash_comments=lang not in ("css", "scss", "less"))
        elif lang in ("ini", "toml", "desktop"):
            syms = _sections(lines)
        elif lang == "yaml":
            syms = _yaml(lines)
        else:
            syms = []
    except RecursionError:
        syms = []
    _fill_ends(syms, len(lines) - 1)
    return syms


def _guess(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return {"py": "python3", "md": "markdown", "markdown": "markdown", "js": "js", "mjs": "js", "cjs": "js",
            "jsx": "js", "ts": "typescript", "tsx": "typescript", "rs": "rust", "go": "go", "c": "c", "h": "c",
            "cc": "cpp", "cpp": "cpp", "hpp": "cpp", "cxx": "cpp", "java": "java", "cs": "c-sharp", "css": "css",
            "scss": "scss", "rb": "ruby", "php": "php", "sh": "sh", "bash": "sh", "yml": "yaml", "yaml": "yaml",
            "toml": "toml", "ini": "ini", "json": "json", "swift": "swift", "kt": "kotlin", "lua": "lua",
            "vala": "vala", "desktop": "desktop"}.get(ext, "")


def _fill_ends(syms: list[Symbol], last: int) -> None:
    """Give every symbol without an end the line before its next sibling
    (or the parent's end)."""
    for i, s in enumerate(syms):
        nxt = syms[i + 1].line - 1 if i + 1 < len(syms) else last
        if s.end < 0:
            s.end = max(s.line, nxt)
        _fill_ends(s.children, s.end)


def symbol_at(syms: list[Symbol], line: int) -> list[Symbol]:
    """The chain of symbols containing ``line``, outermost first."""
    chain = []
    level = syms
    while True:
        hit = None
        for s in level:
            if s.line <= line <= s.end:
                hit = s
        if hit is None:
            return chain
        chain.append(hit)
        level = hit.children


# ---------------------------------------------------------------------------
# Python

def _python(text: str, lines: list[str]) -> list[Symbol]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return _patterns(lines, PATTERNS["python-fallback"])

    def visit(body, in_class: bool, top: bool = False) -> list[Symbol]:
        out = []
        for node in body:
            if isinstance(node, ast.ClassDef):
                s = Symbol(node.name, "class", node.lineno - 1, (node.end_lineno or node.lineno) - 1)
                s.children = visit(node.body, True)
                out.append(s)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = [a.arg for a in node.args.args]
                if in_class and args and args[0] in ("self", "cls"):
                    args = args[1:]
                s = Symbol(node.name, "method" if in_class else "function", node.lineno - 1,
                           (node.end_lineno or node.lineno) - 1, detail="(" + ", ".join(args) + ")")
                s.children = visit(node.body, False) if not in_class else []
                out.append(s)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)) and top:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    if isinstance(t, ast.Name):
                        kind = "constant" if t.id.isupper() else "variable"
                        out.append(Symbol(t.id, kind, node.lineno - 1, (node.end_lineno or node.lineno) - 1))
        return out
    return visit(tree.body, False, top=True)


# ---------------------------------------------------------------------------
# Markdown

def _markdown(text: str, nlines: int) -> list[Symbol]:
    root: list[Symbol] = []
    stack: list[tuple[int, Symbol]] = []
    for h in markdown.headings(markdown.parse(text)):
        s = Symbol(markdown.plain_text(h.inlines) or "(empty heading)", "heading", h.line, detail="H" + str(h.level))
        while stack and stack[-1][0] >= h.level:
            stack.pop()
        (stack[-1][1].children if stack else root).append(s)
        stack.append((h.level, s))
    # A heading's section ends before the next heading of the same or a higher level.
    flat = [(int(s.detail[1:]), s) for top in root for s in top.flat()]
    for i, (lvl, s) in enumerate(flat):
        end = nlines - 1
        for lvl2, s2 in flat[i + 1:]:
            if lvl2 <= lvl:
                end = s2.line - 1
                break
        s.end = max(s.line, end)
    return root


# ---------------------------------------------------------------------------
# Line patterns, nested by indentation

def _p(*items):
    return [(re.compile(rx), kind) for rx, kind in items]


_IDENT = r"[A-Za-z_$][\w$]*"

PATTERNS: dict[str, list] = {
    "python-fallback": _p((r"^\s*class\s+(\w+)", "class"), (r"^\s*(?:async\s+)?def\s+(\w+)", "function")),
    "js": _p(
        (rf"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+({_IDENT})", "class"),
        (rf"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*({_IDENT})", "function"),
        (rf"^\s*(?:export\s+)?(?:const|let|var)\s+({_IDENT})\s*=\s*(?:async\s+)?(?:\([^)]*\)|{_IDENT})\s*=>", "function"),
        (rf"^\s*(?:export\s+)?(?:const|let|var)\s+({_IDENT})\s*=\s*(?:async\s+)?function\b", "function"),
        (rf"^\s*(?:export\s+)?interface\s+({_IDENT})", "interface"),
        (rf"^\s*(?:export\s+)?type\s+({_IDENT})\s*=", "type"),
        (rf"^\s*(?:export\s+)?enum\s+({_IDENT})", "enum"),
        (rf"^\s+(?:static\s+|async\s+|get\s+|set\s+|public\s+|private\s+|protected\s+|readonly\s+)*"
         rf"(?!if\b|for\b|while\b|switch\b|catch\b|return\b|function\b)({_IDENT})\s*\([^;]*\)\s*(?::\s*[^{{]+)?\{{\s*$",
         "method"),
    ),
    "rust": _p(
        (r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+|const\s+|unsafe\s+|extern\s+\"[^\"]*\"\s+)*fn\s+(\w+)", "function"),
        (r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+(\w+)", "struct"),
        (r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+(\w+)", "enum"),
        (r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:unsafe\s+)?trait\s+(\w+)", "trait"),
        (r"^\s*(?:unsafe\s+)?impl(?:<[^>]*>)?\s+([^{]+?)\s*\{", "impl"),
        (r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+(\w+)", "module"),
        (r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const|static)\s+(\w+)", "constant"),
        (r"^\s*(?:pub(?:\([^)]*\))?\s+)?type\s+(\w+)", "type"),
        (r"^\s*macro_rules!\s*(\w+)", "function"),
    ),
    "go": _p(
        (r"^func\s+\([^)]*\)\s*(\w+)", "method"),
        (r"^func\s+(\w+)", "function"),
        (r"^type\s+(\w+)\s+struct\b", "struct"),
        (r"^type\s+(\w+)\s+interface\b", "interface"),
        (r"^type\s+(\w+)", "type"),
    ),
    "c": _p(
        (r"^(?:struct|union)\s+(\w+)\s*\{?\s*$", "struct"),
        (r"^(?:typedef\s+)?enum\s+(\w+)", "enum"),
        (r"^(?!(?:if|for|while|switch|return|else)\b)[A-Za-z_][\w\s\*]*?\b(\w+)\s*\([^;]*\)\s*\{?\s*$", "function"),
        (r"^#define\s+(\w+)", "constant"),
    ),
    "java": _p(
        (r"^\s*(?:(?:public|private|protected|static|final|abstract|sealed)\s+)*(?:class|record)\s+(\w+)", "class"),
        (r"^\s*(?:(?:public|private|protected|static)\s+)*interface\s+(\w+)", "interface"),
        (r"^\s*(?:(?:public|private|protected|static)\s+)*enum\s+(\w+)", "enum"),
        (r"^\s+(?:(?:public|private|protected|static|final|abstract|synchronized|override|async|virtual)\s+)+"
         r"[\w<>\[\],\s?]+\s+(\w+)\s*\([^;]*\)\s*(?:throws[^{]*)?\{?\s*$", "method"),
    ),
    "css": _p((r"^\s*([^\s{@/][^{]*?)\s*\{\s*(?:.*\})?\s*$", "selector"), (r"^\s*(@media[^{]*?)\s*\{", "module")),
    "ruby": _p((r"^\s*class\s+([\w:]+)", "class"), (r"^\s*module\s+([\w:]+)", "module"),
               (r"^\s*def\s+((?:self\.)?[\w?!=]+)", "method")),
    "php": _p((r"^\s*(?:abstract\s+|final\s+)?class\s+(\w+)", "class"), (r"^\s*interface\s+(\w+)", "interface"),
              (r"^\s*trait\s+(\w+)", "trait"),
              (r"^\s*(?:(?:public|private|protected|static|abstract|final)\s+)*function\s+(\w+)", "function")),
    "sh": _p((r"^\s*(?:function\s+)?([\w:.-]+)\s*\(\)\s*\{?", "function"), (r"^\s*function\s+([\w:.-]+)", "function")),
    "swift": _p((r"^\s*(?:(?:public|private|internal|open|final|fileprivate)\s+)*(?:class|actor)\s+(\w+)", "class"),
                (r"^\s*(?:(?:public|private|internal|fileprivate)\s+)*struct\s+(\w+)", "struct"),
                (r"^\s*(?:(?:public|private|internal|fileprivate)\s+)*enum\s+(\w+)", "enum"),
                (r"^\s*(?:(?:public|private|internal|fileprivate)\s+)*protocol\s+(\w+)", "interface"),
                (r"^\s*(?:(?:public|private|internal|fileprivate)\s+)*extension\s+(\w+)", "impl"),
                (r"^\s*(?:(?:public|private|internal|open|fileprivate|static|override|mutating|@\w+)\s+)*func\s+(\w+)",
                 "function")),
    "kotlin": _p((r"^\s*(?:(?:public|private|internal|open|abstract|data|sealed|enum)\s+)*class\s+(\w+)", "class"),
                 (r"^\s*(?:(?:public|private)\s+)*object\s+(\w+)", "module"),
                 (r"^\s*(?:(?:public|private)\s+)*interface\s+(\w+)", "interface"),
                 (r"^\s*(?:(?:public|private|internal|override|suspend|inline)\s+)*fun\s+(?:<[^>]*>\s*)?(\w+)",
                  "function")),
    "lua": _p((r"^\s*(?:local\s+)?function\s+([\w.:]+)", "function"),
              (r"^\s*(?:local\s+)?([\w.]+)\s*=\s*function\b", "function")),
}
PATTERNS["typescript"] = PATTERNS["js"]
PATTERNS["javascript"] = PATTERNS["js"]
PATTERNS["typescript-jsx"] = PATTERNS["js"]
PATTERNS["jsx"] = PATTERNS["js"]
PATTERNS["cpp"] = PATTERNS["c"] + _p((r"^\s*(?:class|struct)\s+(\w+)[^;]*$", "class"), (r"^\s*namespace\s+(\w+)", "module"))
PATTERNS["chdr"] = PATTERNS["c"]
PATTERNS["c-sharp"] = PATTERNS["java"] + _p((r"^\s*namespace\s+([\w.]+)", "module"))
PATTERNS["scss"] = PATTERNS["css"]
PATTERNS["less"] = PATTERNS["css"]
PATTERNS["vala"] = PATTERNS["java"] + _p((r"^\s*namespace\s+([\w.]+)", "module"))


def _indent_of(line: str) -> int:
    n = 0
    for ch in line:
        if ch == " ":
            n += 1
        elif ch == "\t":
            n += 4
        else:
            break
    return n


def _patterns(lines: list[str], pats, hash_comments: bool = True) -> list[Symbol]:
    root: list[Symbol] = []
    stack: list[tuple[int, Symbol]] = []
    in_block_comment = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if in_block_comment:
            if "*/" in stripped:
                in_block_comment = False
            continue
        if stripped.startswith("/*"):
            in_block_comment = "*/" not in stripped
            continue
        if not stripped or stripped.startswith(("//", "*", "--")):
            continue
        if hash_comments and stripped.startswith("#") and not stripped.startswith("#define"):
            continue
        for rx, kind in pats:
            m = rx.match(line)
            if m:
                name = m.group(1).strip()
                if not name:
                    continue
                ind = _indent_of(line)
                while stack and stack[-1][0] >= ind:
                    stack.pop()
                parent = stack[-1][1] if stack else None
                if kind == "function" and parent is not None and parent.kind in ("class", "struct", "impl",
                                                                                "interface", "trait"):
                    kind = "method"
                s = Symbol(name, kind, i)
                (parent.children if parent else root).append(s)
                stack.append((ind, s))
                break
    return root


# ---------------------------------------------------------------------------
# Data files

def _sections(lines: list[str]) -> list[Symbol]:
    root: list[Symbol] = []
    cur: Symbol | None = None
    for i, line in enumerate(lines):
        s = line.strip()
        m = re.match(r"^\[\[?([^\]]+)\]\]?\s*(?:#.*)?$", s)
        if m:
            cur = Symbol(m.group(1).strip(), "section", i)
            root.append(cur)
            continue
        m = re.match(r"^([A-Za-z0-9_.\-\"']+)\s*=", s)
        if m:
            sym = Symbol(m.group(1).strip("\"'"), "key", i)
            (cur.children if cur else root).append(sym)
    return root


def _yaml(lines: list[str]) -> list[Symbol]:
    root: list[Symbol] = []
    stack: list[tuple[int, Symbol]] = []
    in_block = None
    for i, line in enumerate(lines):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        ind = _indent_of(line)
        if in_block is not None:
            if ind > in_block:
                continue                  # inside a block scalar
            in_block = None
        m = re.match(r"^(\s*)(?:-\s+)?([^\s#:\"'][^:#]*?|\"[^\"]*\"|'[^']*'):(?:\s+(.*))?$", line)
        if not m:
            continue
        name = m.group(2).strip().strip("\"'")
        rest = (m.group(3) or "").strip()
        if rest[:1] in ("|", ">"):
            in_block = ind
        if ind > 8:
            continue                      # only the upper levels
        while stack and stack[-1][0] >= ind:
            stack.pop()
        s = Symbol(name, "key", i)
        (stack[-1][1].children if stack else root).append(s)
        stack.append((ind, s))
    return root


def _json(text: str, lines: list[str]) -> list[Symbol]:
    try:
        data = json.loads(text)
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    # Find each key's line by scanning for "key": at increasing depth.
    root: list[Symbol] = []
    pos = 0
    for key, value in data.items():
        rx = re.compile(r'^\s*' + re.escape(json.dumps(key)) + r'\s*:')
        line = next((i for i in range(pos, len(lines)) if rx.match(lines[i])), pos)
        pos = line + 1
        s = Symbol(key, "key", line)
        if isinstance(value, dict):
            p2 = pos
            for k2 in value:
                rx2 = re.compile(r'^\s*' + re.escape(json.dumps(k2)) + r'\s*:')
                l2 = next((i for i in range(p2, len(lines)) if rx2.match(lines[i])), None)
                if l2 is not None:
                    s.children.append(Symbol(k2, "key", l2))
                    p2 = l2 + 1
        root.append(s)
    return root
