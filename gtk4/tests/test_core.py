"""Tests of the pure core (no GTK needed)."""

import os
import re
import shutil
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from qdvc import (config, fileindex, fuzzy, gitcore, markdown, naming, outline, recordkeeping, search,  # noqa: E402
                  session, textutil, ui_prefs)
from qdvc.ignore import IgnoreRules, compile_rule, matches_any  # noqa: E402
from qdvc.platform_utils import HOST_RELAY, terminal_command  # noqa: E402


class IgnoreTests(unittest.TestCase):
    """Cases taken from the examples in the gitignore manual's PATTERN
    FORMAT section, not from typical .gitignore files."""

    def ign(self, lines, rel, is_dir=False):
        return IgnoreRules(lines).is_ignored(rel, is_dir)

    def test_blank_and_comment(self):
        self.assertIsNone(compile_rule(""))
        self.assertIsNone(compile_rule("# comment"))
        self.assertTrue(self.ign(["\\#file"], "#file"))

    def test_trailing_spaces(self):
        self.assertTrue(self.ign(["foo   "], "foo"))
        self.assertTrue(self.ign(["foo\\ "], "foo "))
        self.assertFalse(self.ign(["foo\\ "], "foo"))

    def test_unanchored_matches_any_depth(self):
        self.assertTrue(self.ign(["frotz"], "a/b/frotz"))
        self.assertTrue(self.ign(["*.o"], "src/x/main.o"))

    def test_dir_only(self):
        # "frotz/" matches frotz and a/frotz that are directories
        self.assertTrue(self.ign(["frotz/"], "a/frotz", True))
        self.assertFalse(self.ign(["frotz/"], "a/frotz", False))
        self.assertTrue(self.ign(["frotz/"], "a/frotz/file.txt"))

    def test_anchored(self):
        # "doc/frotz/" matches doc/frotz but not a/doc/frotz
        self.assertTrue(self.ign(["doc/frotz/"], "doc/frotz", True))
        self.assertFalse(self.ign(["doc/frotz/"], "a/doc/frotz", True))
        self.assertTrue(self.ign(["/build"], "build", True))
        self.assertFalse(self.ign(["/build"], "src/build", True))

    def test_star_does_not_cross_slash(self):
        # "foo/*" matches foo/test.json, not foo/bar/hello.c (directly)
        r = IgnoreRules(["foo/*"])
        self.assertTrue(r.match("foo/test.json", False))
        self.assertFalse(r.match("foo/bar/hello.c", False))

    def test_double_star(self):
        self.assertTrue(self.ign(["**/foo"], "foo"))
        self.assertTrue(self.ign(["**/foo"], "a/b/foo"))
        self.assertTrue(self.ign(["**/foo/bar"], "x/foo/bar"))
        self.assertTrue(self.ign(["abc/**"], "abc/x/y"))
        self.assertFalse(IgnoreRules(["abc/**"]).match("abc", True))
        for p in ("a/b", "a/x/b", "a/x/y/b"):
            self.assertTrue(self.ign(["a/**/b"], p), p)
        self.assertTrue(self.ign(["**"], "anything/at/all"))

    def test_negation_and_parent_rule(self):
        self.assertFalse(self.ign(["*.log", "!keep.log"], "keep.log"))
        self.assertTrue(self.ign(["*.log", "!keep.log"], "other.log"))
        # It is not possible to re-include a file if a parent directory is excluded
        self.assertTrue(self.ign(["logs/", "!logs/keep.log"], "logs/keep.log"))
        # The manual's example: exclude everything except foo/bar
        rules = ["/*", "!/foo", "/foo/*", "!/foo/bar"]
        self.assertFalse(self.ign(rules, "foo/bar", True))
        self.assertTrue(self.ign(rules, "foo/baz", True))
        self.assertTrue(self.ign(rules, "other", True))

    def test_ranges_and_question(self):
        self.assertTrue(self.ign(["file[0-9].txt"], "file3.txt"))
        self.assertFalse(self.ign(["file[!0-9].txt"], "file3.txt"))
        self.assertTrue(self.ign(["?.c"], "a.c"))
        self.assertFalse(self.ign(["?.c"], "ab.c"))

    def test_nested_base(self):
        r = IgnoreRules()
        r.add_lines(["*.tmp"], "sub")
        self.assertTrue(r.is_ignored("sub/x.tmp", False))
        self.assertFalse(r.is_ignored("x.tmp", False))

    def test_include_filter(self):
        inc = IgnoreRules(["*.py", "docs"])
        self.assertTrue(matches_any(inc, "a/b.py"))
        self.assertTrue(matches_any(inc, "docs/x.md"))
        self.assertFalse(matches_any(inc, "a/b.txt"))
        self.assertTrue(matches_any(IgnoreRules([]), "anything"))


class TreeTestCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cz-test-")
        files = {
            "README.md": "# Hello\n",
            "src/main.py": "def main():\n    print('hello world')\n",
            "src/util/helpers.py": "def helper():\n\treturn 42\n",
            "src/file2.txt": "two\n", "src/file10.txt": "ten\n",
            "build/out.o": "x", "node_modules/pkg/index.js": "hello\n",
            ".gitignore": "build/\n*.log\n", "debug.log": "hello\n",
            "src/.gitignore": "*.gen.py\n", "src/x.gen.py": "hello\n",
            "bin.dat": b"\x00\x01hello",
            "crlf.txt": b"hello there\r\nsecond hello\r\n",
        }
        for rel, data in files.items():
            p = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(data if isinstance(data, bytes) else data.encode())
        os.makedirs(os.path.join(self.root, ".git"))
        with open(os.path.join(self.root, ".git", "HEAD"), "w") as f:
            f.write("ref: refs/heads/main\n")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)


class FileIndexTests(TreeTestCase):
    def test_walk_respects_gitignore_and_excludes(self):
        ex = IgnoreRules([".git", "node_modules"])
        files, truncated = fileindex.walk_files(self.root, ex, True)
        self.assertFalse(truncated)
        self.assertIn("src/main.py", files)
        self.assertIn("src/util/helpers.py", files)
        for gone in ("build/out.o", "debug.log", "node_modules/pkg/index.js", ".git/HEAD", "src/x.gen.py"):
            self.assertNotIn(gone, files)

    def test_walk_without_gitignore(self):
        files, _ = fileindex.walk_files(self.root, IgnoreRules([".git"]), False)
        self.assertIn("build/out.o", files)
        self.assertIn("debug.log", files)

    def test_scan_dir_sorting(self):
        entries = fileindex.scan_dir(os.path.join(self.root, "src"), self.root, IgnoreRules([]), True)
        names = [e.name for e in entries]
        self.assertEqual(names[0], "util")                   # folders first
        self.assertLess(names.index("file2.txt"), names.index("file10.txt"))

    def test_scan_dir_hidden_and_excludes(self):
        names = [e.name for e in fileindex.scan_dir(self.root, self.root, IgnoreRules([".git"]), False)]
        self.assertNotIn(".gitignore", names)
        self.assertNotIn(".git", names)
        names = [e.name for e in fileindex.scan_dir(self.root, self.root, IgnoreRules([".git"]), True)]
        self.assertIn(".gitignore", names)
        self.assertNotIn(".git", names)

    def test_max_files(self):
        files, truncated = fileindex.walk_files(self.root, IgnoreRules([]), False, max_files=3)
        self.assertEqual(len(files), 3)
        self.assertTrue(truncated)


class SearchTests(TreeTestCase):
    def run_search(self, **kw):
        q = search.SearchQuery(**kw)
        results = []
        n, total, limited = search.search_workspace(self.root, q, IgnoreRules([".git", "node_modules"]), True,
                                                    threading.Event(), results.append)
        return {r.rel: r for r in results}, total

    def test_literal_case_insensitive(self):
        res, total = self.run_search(text="HELLO")
        self.assertIn("README.md", res)
        self.assertIn("src/main.py", res)
        self.assertIn("crlf.txt", res)
        self.assertNotIn("bin.dat", res)                     # binary skipped
        self.assertNotIn("debug.log", res)                   # gitignored
        self.assertEqual(len(res["crlf.txt"].matches), 2)

    def test_case_and_word_and_regex(self):
        res, _ = self.run_search(text="Hello", case=True)
        self.assertEqual(set(res), {"README.md"})
        res, _ = self.run_search(text="help", word=True)
        self.assertEqual(res, {})
        res, _ = self.run_search(text=r"def \w+\(", regex=True)
        self.assertEqual(set(res), {"src/main.py", "src/util/helpers.py"})

    def test_include_exclude(self):
        res, _ = self.run_search(text="hello", include="*.py")
        self.assertEqual(set(res), {"src/main.py"})
        res, _ = self.run_search(text="hello", exclude="src")
        self.assertNotIn("src/main.py", res)

    def test_spans(self):
        m = search.search_text("a foo b foo\n", search.compile_query(search.SearchQuery("foo")))
        self.assertEqual(m[0].spans, [(2, 5), (8, 11)])
        self.assertEqual(m[0].line_no, 1)

    def test_line_numbers_ignore_form_feeds(self):
        text = "a\x0cb\nfoo\r\nbar\rfoo\u2028x"
        m = search.search_text(text, search.compile_query(search.SearchQuery("foo")))
        self.assertEqual([x.line_no for x in m], [2, 4])
        out, n = search.replace_lines(text, search.compile_query(search.SearchQuery("foo")), "F", False)
        self.assertEqual((out, n), ("a\x0cb\nF\r\nbar\rF\u2028x", 2))
        self.assertEqual(search.split_lines("a\n"), ["a"])
        self.assertEqual(search.split_lines("a\nb", keepends=True), ["a\n", "b"])

    def test_bad_regex_raises(self):
        with self.assertRaises(re.error):
            search.compile_query(search.SearchQuery("(", regex=True))

    def test_replace_keeps_crlf(self):
        p = os.path.join(self.root, "crlf.txt")
        pat = search.compile_query(search.SearchQuery("hello"))
        self.assertEqual(search.replace_in_file(p, pat, "bye", False), 2)
        with open(p, "rb") as f:
            self.assertEqual(f.read(), b"bye there\r\nsecond bye\r\n")

    def test_replace_regex_templates(self):
        pat = search.compile_query(search.SearchQuery(r"(\w+)@(\w+)", regex=True))
        self.assertEqual(search.replace_text("a@b", pat, "$2 at $1", True), ("b at a", 1))
        self.assertEqual(search.replace_text("a@b", pat, "[$&]", True), ("[a@b]", 1))
        self.assertEqual(search.replace_text("a@b", pat, "\\1$$", True), ("\\1$", 1))
        lit = search.compile_query(search.SearchQuery("a@b"))
        self.assertEqual(search.replace_text("a@b", lit, "$1\\n", False), ("$1\\n", 1))

    def test_replace_skips_non_utf8(self):
        p = os.path.join(self.root, "latin1.txt")
        with open(p, "wb") as f:
            f.write("caf\xe9 hello".encode("latin-1"))
        pat = search.compile_query(search.SearchQuery("hello"))
        self.assertEqual(search.replace_in_file(p, pat, "x", False), 0)

    def test_replace_keeps_mode(self):
        p = os.path.join(self.root, "src", "main.py")
        os.chmod(p, 0o755)
        search.replace_in_file(p, search.compile_query(search.SearchQuery("hello")), "bye", False)
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o755)


class FuzzyTests(unittest.TestCase):
    def test_subsequence_required(self):
        self.assertIsNone(fuzzy.score("xyz", "src/main.py"))
        self.assertIsNotNone(fuzzy.score("mnp", "src/main.py"))

    def test_basename_preferred(self):
        files = ["main/widgets/other.py", "src/main.py", "docs/maintenance.md"]
        best = [c for c, _ in fuzzy.filter_sorted("main", files)]
        self.assertEqual(best[0], "src/main.py")

    def test_word_starts(self):
        files = ["src/gtk4_window.py", "src/growth_window_tool.py", "src/gtk4/gtk4_window_actions.py"]
        best = [c for c, _ in fuzzy.filter_sorted("gw", files)]
        self.assertIn(best[0], ("src/gtk4_window.py", "src/growth_window_tool.py"))

    def test_positions_and_markup(self):
        s, pos = fuzzy.score("mp", "src/main.py")
        self.assertEqual(len(pos), 2)
        self.assertEqual("src/main.py"[pos[0]], "m")
        markup = fuzzy.highlight_markup("a<b", [1], lambda t: t.replace("<", "&lt;"))
        self.assertEqual(markup, "a<b>&lt;</b>b")

    def test_empty_query_keeps_order(self):
        self.assertEqual([c for c, _ in fuzzy.filter_sorted("", ["b", "a"])], ["b", "a"])

    def test_path_query(self):
        self.assertIsNotNone(fuzzy.score("src/m", "src/main.py"))


class TextUtilTests(unittest.TestCase):
    def test_detect_spaces(self):
        text = "def f():\n    if x:\n        y()\n    return 1\n"
        self.assertEqual(textutil.detect_indentation(text), (True, 4))
        text2 = "a:\n  b:\n    c: 1\n  d: 2\n"
        self.assertEqual(textutil.detect_indentation(text2), (True, 2))

    def test_detect_tabs_and_none(self):
        self.assertEqual(textutil.detect_indentation("a\n\tb\n\t\tc\n"), (False, None))
        self.assertEqual(textutil.detect_indentation("a\nb\n"), (None, None))

    def test_toggle_line_comment(self):
        lines = ["    a = 1", "", "    if b:", "        c()"]
        on = textutil.toggle_line_comment(lines, "#")
        self.assertEqual(on, ["    # a = 1", "", "    # if b:", "    #     c()"])
        self.assertEqual(textutil.toggle_line_comment(on, "#"), lines)

    def test_toggle_block_comment(self):
        self.assertEqual(textutil.toggle_block_comment("a: b;", "/*", "*/"), "/* a: b; */")
        self.assertEqual(textutil.toggle_block_comment("/* a: b; */", "/*", "*/"), "a: b;")

    def test_trailing_whitespace(self):
        self.assertEqual(textutil.strip_trailing_whitespace("a  \nb\t\r\nc "), "a\nb\r\nc")
        self.assertEqual(textutil.trailing_whitespace_spans("a  \nb"), [(1, 3)])


class NamingTests(unittest.TestCase):
    def test_tab_labels(self):
        labels = naming.tab_labels(["/p/src/a/util.py", "/p/src/b/util.py", "/p/main.py"])
        self.assertEqual(labels["/p/main.py"], "")
        self.assertTrue(labels["/p/src/a/util.py"].endswith("a"))
        self.assertTrue(labels["/p/src/b/util.py"].endswith("b"))

    def test_display_path(self):
        self.assertEqual(naming.display_path("/w/src/x.py", "/w"), "src/x.py")
        home = os.path.expanduser("~")
        self.assertEqual(naming.display_path(os.path.join(home, "x"), "/elsewhere"), "~/x")

    def test_valid_names(self):
        self.assertIsNone(naming.valid_file_name("a/b.txt"))
        self.assertIsNotNone(naming.valid_file_name("../x"))
        self.assertIsNotNone(naming.valid_file_name("/abs"))
        self.assertIsNotNone(naming.valid_file_name("  "))

    def test_unique_child(self):
        d = tempfile.mkdtemp()
        try:
            open(os.path.join(d, "a.txt"), "w").close()
            self.assertEqual(naming.unique_child_name(d, "a.txt"), "a 2.txt")
            self.assertEqual(naming.unique_child_name(d, "b.txt"), "b.txt")
        finally:
            shutil.rmtree(d)


class ConfigAndSessionTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "config.yml")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_roundtrip_types(self):
        from pathlib import Path
        c = config.Config(Path(self.path))
        c.set("tab_width", 2)
        c.set("word_wrap", True)
        c.set("density", "standard")
        c.add_recent("/tmp/a b")
        c2 = config.Config(Path(self.path))
        self.assertEqual(c2.get("tab_width"), 2)
        self.assertIs(c2.get("word_wrap"), True)
        self.assertEqual(c2.get("density"), "standard")
        self.assertEqual(c2.recent, [os.path.abspath("/tmp/a b")])

    def test_invalid_values_fall_back(self):
        with open(self.path, "w") as f:
            f.write("density: roomy\ntab_width: lots\nword_wrap: perhaps\n")
        from pathlib import Path
        c = config.Config(Path(self.path))
        self.assertEqual(c.get("density"), "compact")
        self.assertEqual(c.get("tab_width"), 4)
        self.assertIs(c.get("word_wrap"), False)

    def test_session_roundtrip_through_config(self):
        from pathlib import Path
        s = session.SessionState([
            session.WorkspaceState("/w/one", [session.GroupState([session.FileState("/w/one/a.py", 12, 3)], 0),
                                              session.GroupState([], 0)], 1, "search", ["src", "src/x"]),
            session.WorkspaceState(None, [session.GroupState([session.FileState("/tmp/loose.txt")])]),
        ], 1)
        c = config.Config(Path(self.path))
        c.set("session", s.to_plain())
        back = session.SessionState.from_plain(config.Config(Path(self.path)).get("session"))
        self.assertEqual(back.active, 1)
        self.assertEqual(back.workspaces[0].root, "/w/one")
        self.assertEqual(back.workspaces[0].groups[0].files[0].line, 12)
        self.assertEqual(back.workspaces[0].active_group, 1)
        self.assertEqual(back.workspaces[0].sidebar, "search")
        self.assertEqual(back.workspaces[0].expanded, ["src", "src/x"])
        self.assertIsNone(back.workspaces[1].root)

    def test_session_garbage(self):
        self.assertEqual(session.SessionState.from_plain("nonsense").workspaces, [])
        s = session.SessionState.from_plain({"workspaces": [{"groups": [{"files": [{"line": "x"}]}]}],
                                             "active": "9"})
        self.assertEqual(s.workspaces[0].groups[0].files, [])
        self.assertEqual(s.active, 0)


class TablesTests(unittest.TestCase):
    def test_no_duplicate_accels(self):
        seen = {}
        for c in ui_prefs.COMMANDS:
            for a in c.accels:
                self.assertNotIn(a, seen, f"{a} used by {seen.get(a)} and {c.title}")
                seen[a] = c.title

    def test_palette_titles_unique(self):
        titles = [c.title for c in ui_prefs.PALETTE]
        self.assertEqual(len(titles), len(set(titles)))

    def test_terminal_command(self):
        argv = terminal_command("/w", "host", "", flatpak=True)
        self.assertEqual(argv[:2], ["flatpak-spawn", "--host"])
        self.assertIn("--directory=/w", argv)
        i = argv.index("-c")
        self.assertIn("script -qfc", argv[i + 1])     # a host terminal, so ttyname() works
        self.assertIn('python3 -c "$1"', argv[i + 1])  # …or the relay, where the host has no script
        self.assertEqual(argv[i + 2:], ["sh", HOST_RELAY])
        argv = terminal_command("/w", "sandbox", "", flatpak=True)
        self.assertNotIn("flatpak-spawn", argv)
        self.assertEqual(terminal_command("/w", "host", "zsh -i", flatpak=False), ["zsh", "-i"])


class HostRelayTests(unittest.TestCase):
    """The relay that stands in for `script` on hosts without it, driven
    through a real terminal as flatpak-spawn would start it: as the leader
    of a session whose controlling terminal is ours."""

    def test_shell_gets_a_terminal_of_its_own(self):
        import fcntl
        import select
        import struct
        import subprocess
        import termios
        master, slave = os.openpty()
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
        home = tempfile.mkdtemp()
        try:
            proc = subprocess.Popen(
                [sys.executable, "-c", HOST_RELAY, "/bin/sh"], stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True, preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
                env={"HOME": home, "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "ENV": ""}, close_fds=True)
            os.close(slave)
            os.write(master, b"echo T=$(tty) S=$(stty size) X=$SHELL; exit 7\r")
            out = b""
            while proc.poll() is None or select.select([master], [], [], 0)[0]:
                if select.select([master], [], [], 5)[0]:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out += chunk
                elif proc.poll() is None:
                    proc.kill()
                    self.fail("the relay didn't finish: " + out.decode(errors="replace"))
            self.assertEqual(proc.wait(5), 7)          # the shell's exit status comes back
            text = out.decode(errors="replace")
            m = re.search(r"T=(\S+) S=(\d+ \d+) X=(\S+)", text)
            self.assertIsNotNone(m, text)
            self.assertTrue(m.group(1).startswith("/dev/"), text)   # a terminal with a name
            self.assertEqual(m.group(2), "30 100")                   # the window size came along
            self.assertEqual(m.group(3), "/bin/sh")
        finally:
            os.close(master)
            shutil.rmtree(home)


class MarkdownTests(unittest.TestCase):
    def inl(self, text):
        out = []

        def r(nodes):
            for n in nodes:
                if n.kind == "text":
                    out.append(n.text)
                elif n.kind == "code":
                    out.append(f"<code>{n.text}</code>")
                elif n.kind == "break":
                    out.append("<br>")
                elif n.kind == "softbreak":
                    out.append(" ")
                elif n.kind == "link":
                    out.append(f"<a {n.url}>")
                    r(n.children)
                    out.append("</a>")
                elif n.kind == "image":
                    out.append(f"<img {n.url} {n.text}>")
                else:
                    out.append(f"<{n.kind}>")
                    r(n.children)
                    out.append(f"</{n.kind}>")
        r(markdown.parse(text)[0].inlines)
        return "".join(out)

    def test_emphasis(self):
        self.assertEqual(self.inl("*a **b** c*"), "<emph>a <strong>b</strong> c</emph>")
        self.assertEqual(self.inl("***x***"), "<emph><strong>x</strong></emph>")
        self.assertEqual(self.inl("snake_case_name"), "snake_case_name")
        self.assertEqual(self.inl("a * b * c"), "a * b * c")
        self.assertEqual(self.inl("~~s~~ ~t~"), "<strike>s</strike> ~t~")

    def test_code_links_breaks(self):
        self.assertEqual(self.inl("`` a ` b ``"), "<code>a ` b</code>")
        self.assertEqual(self.inl("[t](u \"x\")"), "<a u>t</a>")
        self.assertEqual(self.inl("![alt](p.png)"), "<img p.png alt>")
        self.assertEqual(self.inl("a  \nb"), "a<br>b")
        self.assertEqual(self.inl("\\*no\\*"), "*no*")
        self.assertEqual(self.inl("see https://x.org/a."), "see <a https://x.org/a>https://x.org/a</a>.")
        self.assertEqual(self.inl("[r]\n\n[r]: /dest"), "<a /dest>r</a>")

    def test_blocks(self):
        src = "# T\n\nPara\nmore\n\n- a\n- [x] b\n  - c\n\n1) one\n\n> q\n\n```py\nx\n```\n\n---\n\n| a | b |\n|---|:-:|\n| 1 | 2 |\n"
        kinds = [(b.kind, b.line) for b in markdown.parse(src)]
        self.assertEqual(kinds, [("heading", 0), ("paragraph", 2), ("list", 5), ("list", 9), ("quote", 11),
                                 ("code", 13), ("hr", 17), ("table", 19)])
        blocks = markdown.parse(src)
        self.assertEqual(blocks[2].children[1].checked, True)
        self.assertEqual(blocks[2].children[1].children[1].kind, "list")
        self.assertTrue(blocks[3].ordered)
        self.assertEqual(blocks[5].info, "py")
        self.assertEqual(blocks[7].aligns, ["", "center"])

    def test_setext_and_slugs(self):
        b = markdown.parse("Hello World!\n===\n\n## Hello World!\n")
        self.assertEqual([(x.level, x.anchor) for x in b], [(1, "hello-world"), (2, "hello-world-1")])

    def test_code_fence_hides_headings(self):
        self.assertEqual(len(markdown.headings(markdown.parse("```\n# no\n```\n# yes\n"))), 1)


class OutlineTests(unittest.TestCase):
    def names(self, syms):
        return [(s.kind, s.name, [c.name for c in s.children]) for s in syms]

    def test_python(self):
        src = "X = 1\nclass A:\n    def m(self, a):\n        y = 2\n\ndef f():\n    pass\n"
        syms = outline.outline(src, "python3")
        self.assertEqual(self.names(syms), [("constant", "X", []), ("class", "A", ["m"]), ("function", "f", [])])
        self.assertEqual([s.name for s in outline.symbol_at(syms, 3)], ["A", "m"])

    def test_rust_js_css_markdown(self):
        rs = "struct S {}\nimpl S {\n    fn new() {}\n}\nfn main() {}\n"
        self.assertEqual(self.names(outline.outline(rs, "rust")),
                         [("struct", "S", []), ("impl", "S", ["new"]), ("function", "main", [])])
        js = "export class A {\n  run(x) {\n  }\n}\nconst f = (a) => 1;\n"
        self.assertEqual(self.names(outline.outline(js, "js")), [("class", "A", ["run"]), ("function", "f", [])])
        self.assertEqual([s.name for s in outline.outline("#id { a: b }\n.c {\n}\n", "css")], ["#id", ".c"])
        md = "# A\n## B\n```\n# no\n```\n# C\n"
        self.assertEqual(self.names(outline.outline(md, "markdown")), [("heading", "A", ["B"]), ("heading", "C", [])])

    def test_bad_python_falls_back(self):
        self.assertEqual([s.name for s in outline.outline("def ok():\n  pass\ndef broken(:\n", "python3")],
                         ["ok", "broken"])


@unittest.skipUnless(shutil.which("git"), "git not installed")
class GitTests(unittest.TestCase):
    def setUp(self):
        self.repo = tempfile.mkdtemp(prefix="cz-git-")
        self.env = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_NAME="T",
                        GIT_COMMITTER_EMAIL="t@e", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.git(["init", "-q", "-b", "main"])

    def tearDown(self):
        shutil.rmtree(self.repo, ignore_errors=True)

    def git(self, args, inp=None):
        import subprocess
        r = subprocess.run(gitcore.command(args), cwd=self.repo, env=self.env, input=inp,
                           capture_output=True, text=True)
        return r.stdout

    def write(self, rel, text):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def test_status_and_log(self):
        self.write("a.txt", "a\n")
        st = gitcore.parse_status(self.git(gitcore.status_args()))
        self.assertEqual((st.branch, st.oid), ("main", ""))
        self.assertEqual([(e.path, e.kind) for e in st.entries], [("a.txt", "untracked")])
        self.git(gitcore.stage_all_args())
        self.git(gitcore.commit_args(), "[AI-assisted] [feat] First\n\nCo-authored-by: C <c@x>\n")
        self.write("a.txt", "b\n")
        self.write("dir/new file.txt", "n\n")
        self.git(gitcore.stage_args(["dir/new file.txt"]))
        st = gitcore.parse_status(self.git(gitcore.status_args()))
        by = {e.path: e for e in st.entries}
        self.assertTrue(by["a.txt"].unstaged and not by["a.txt"].staged)
        self.assertTrue(by["dir/new file.txt"].staged)
        self.assertEqual(by["dir/new file.txt"].letter(True), "A")
        self.assertEqual(st.decorations(), {"a.txt": "M", "dir/new file.txt": "A"})
        self.git(gitcore.unstage_args(["dir/new file.txt"]))
        self.git(gitcore.discard_args(["a.txt"]))
        st = gitcore.parse_status(self.git(gitcore.status_args()))
        self.assertEqual([(e.path, e.kind) for e in st.entries], [("dir/new file.txt", "untracked")])
        commits = gitcore.parse_log(self.git(gitcore.log_args()))
        self.assertEqual(len(commits), 1)
        self.assertTrue(commits[0].ai_assisted)
        self.assertIn("Co-authored-by", commits[0].body)
        self.assertEqual(len(commits[0].hash), 40)

    def test_rename_parsing(self):
        data = "# branch.oid abc\0# branch.head main\0# branch.ab +2 -1\0" \
               "2 R. N... 100644 100644 100644 h1 h2 R100 new name.txt\0old.txt\0" \
               "u UU N... 100644 100644 100644 100644 h1 h2 h3 conflict.txt\0? un tracked.txt\0"
        st = gitcore.parse_status(data)
        self.assertEqual((st.ahead, st.behind), (2, 1))
        self.assertEqual([(e.path, e.orig, e.kind) for e in st.entries],
                         [("new name.txt", "old.txt", "renamed"), ("conflict.txt", "", "unmerged"),
                          ("un tracked.txt", "", "untracked")])
        self.assertEqual(len(st.conflicts), 1)

    def test_forbidden_commands(self):
        for sub in ("fetch", "pull", "push", "clone", "remote", "ls-remote", "submodule"):
            with self.assertRaises(gitcore.ForbiddenCommand):
                gitcore.command([sub])

    def test_recordkeeping_against_git(self):
        R = recordkeeping
        self.write("x", "1")
        self.git(gitcore.stage_all_args())
        self.git(gitcore.commit_args(), "[AI-assisted] [feat] One\n\nCo-authored-by: C <c@x>\n")
        self.write("x", "2")
        self.git(gitcore.stage_all_args())
        self.git(gitcore.commit_args(), "Two, not tagged\n")
        self.write("x", "3")
        self.git(gitcore.stage_all_args())
        self.git(gitcore.commit_args(), "[AI-assisted] [fix] Three\n\nCo-authored-by: C <c@x>\n")
        hist = [R.CommitInfo(c.hash, c.time, c.subject, c.body, True)
                for c in gitcore.parse_log(self.git(gitcore.log_args()))]
        three, two, one = hist
        text = (f"# 2026-01-01 Conversation\n\nModel\n\n## 1. User request\n\nx\n\n## 2. LLM response\n\ny\n\n"
                f"_Committed as {three.hash}_\n\n## 3. User request\n\n## 4. LLM response\n\n"
                f"_Committed as `{one.hash[:10]}`_\n\n_Committed as {'f' * 40}_\n")
        log = R.parse(text)
        resolved = {three.hash: three, one.hash[:10]: one, "f" * 40: None}
        issues = R.check_git(log, resolved, hist, {three.hash, one.hash})
        msgs = [(i.rule, i.severity, i.message[:30]) for i in issues]
        self.assertTrue(any(r == "B4" and s == "error" for r, s, _m in msgs))          # missing commit
        self.assertTrue(any("older than" in i.message for i in issues))                # out of order
        self.assertTrue(any(i.severity == "info" and "Abbreviated" in i.message for i in issues))
        # The untagged commit is in the range but isn't AI-assisted, so it's not "unrecorded".
        self.assertFalse(any("no log records" in i.message for i in issues))
        self.assertEqual([c.hash for c in R.unrecorded_ai_commits(hist, {three.hash})], [one.hash])


class RecordkeepingTextTests(unittest.TestCase):
    R = recordkeeping

    def check(self, text, name="2026-07-14-claude.md"):
        return [(i.line, i.severity, i.rule) for i in self.R.check_text(name, text)]

    def test_good_log(self):
        text = ("# 2026-07-14 Conversation with Claude\n\nOpus 4.8 High\n\n## 1. User request\n\nHi\n\n"
                "## 2. LLM response\n\n```\n## not a heading\n```\n\n_Committed as abcdef1234567_\n")
        self.assertEqual(self.check(text), [])

    def test_problems(self):
        text = ("# 2026-07-15 Chat\n\n## 1. User request\n\n## 3. LLM responce\n\n## Heading\n\n"
                "## 4. LLM response\n\n_Committed as abcdefa_\n\n*Committed as abc*\n")
        got = self.check(text, "2026-07-14-x.md")
        rules = [(line, rule) for line, _s, rule in got]
        self.assertIn((0, "A2"), rules)          # title date differs; no model information
        self.assertIn((4, "A3"), rules)          # numbering skips 2, and a typo
        self.assertIn((6, "A3"), rules)          # unnumbered level-2 heading
        self.assertIn((12, "B4"), rules)         # malformed commit line
        self.assertIn((-1, "error", "A2"), self.check("# T\n\nm\n", "notes.md"))

    def test_detection(self):
        root = tempfile.mkdtemp()
        try:
            os.makedirs(os.path.join(root, "vibe-coding", "vibe-coding-logs"))
            p = os.path.join(root, "vibe-coding", "vibe-coding-logs", "2026-01-02-claude.md")
            open(p, "w").close()
            self.assertEqual([os.path.basename(d) for d in self.R.log_dirs(root)], ["vibe-coding", "vibe-coding-logs"])
            self.assertTrue(self.R.is_log_path(p, root))
            self.assertFalse(self.R.is_log_path(os.path.join(root, "README.md"), root))
            self.assertFalse(self.R.is_log_path(os.path.join(root, "vibe-coding", "README.md"), root))
        finally:
            shutil.rmtree(root)

    def test_insert_commit_line(self):
        text = "## 2. LLM response\n\nDone.\n## 3. User request"
        new, at = self.R.insert_commit_line(text, 2, "a" * 40)
        self.assertEqual(new, "## 2. LLM response\n\nDone.\n\n_Committed as " + "a" * 40 + "_\n\n## 3. User request")
        self.assertEqual(new.split("\n")[at], "_Committed as " + "a" * 40 + "_")
        new, at = self.R.insert_commit_line("Done.\n\n\n## 3. X", 2, "b" * 40)
        self.assertEqual(new, "Done.\n\n_Committed as " + "b" * 40 + "_\n\n## 3. X")

    # The exchange as the user pasted it (UR.1 of the 2026-12-31 log), and the
    # form QDVC Empirics' 2026-11-11-claude-1.md log has it in.
    PASTED = ("Should the workspace YAML store the text of each selection (the quote), or only its position?\n"
              "Store quotes (Recommended)\n\nHow should PDF empirical files be coded?\nNative PDF pages\r\n\r\n"
              "Which extras should go into this first version? (Code colours are already planned.)\n"
              "Interpretation memos, File coding status\n")
    FORMATTED = ("**Should the workspace YAML store the text of each selection (the quote), or only its "
                 "position?**  \nStore quotes (Recommended)\n\n**How should PDF empirical files be coded?**  \n"
                 "Native PDF pages\n\n**Which extras should go into this first version? (Code colours are "
                 "already planned.)**  \nInterpretation memos, File coding status")

    def test_format_clarifying(self):
        self.assertEqual(self.R.format_clarifying(self.PASTED), self.FORMATTED)
        self.assertEqual(self.R.format_clarifying("**Already bold?**\nYes"), "**Already bold?**  \nYes")
        self.assertEqual(self.R.format_clarifying("  \n\n"), "")

    def test_clarifying_starts_a_turn_and_renumbers(self):
        log = ("# 2026-12-31 Conversation with Claude\n\nOpus 5.5 High\n\n## 1. User request\n\nDo it.\n\n\n"
               "## 2. LLM response\n\nDone.\n\n## 3. User request\n\nMore.\n")
        plan = self.R.plan_clarifying(log, 5, self.PASTED)     # the cursor on the request's heading
        new = self.R.apply_line_edits(log, plan.edits)
        self.assertEqual(new, "# 2026-12-31 Conversation with Claude\n\nOpus 5.5 High\n\n## 1. User request\n\n"
                              "Do it.\n\n## 2. Clarifying questions\n\n" + self.FORMATTED + "\n\n"
                              "## 3. LLM response\n\nDone.\n\n## 4. User request\n\nMore.\n")
        self.assertTrue(plan.heading)
        self.assertEqual(plan.renumbered, 2)
        self.assertEqual(new.split("\n")[plan.focus_line], "## 2. Clarifying questions")
        # Only that the last request has no response and no commit is recorded: no A3 numbering
        # problem, and no A4 note for the bold form.
        self.assertEqual(self.check(new, "2026-12-31-claude.md"), [(23, "info", "A3"), (19, "info", "B4")])

    def test_clarifying_at_the_end_and_into_a_clarifying_turn(self):
        log = "# T\n\nm\n\n## 1. User request\n\nDo it.\n"
        new = self.R.apply_line_edits(log, self.R.plan_clarifying(log, 6, "Q one?\nA one").edits)
        self.assertEqual(new, "# T\n\nm\n\n## 1. User request\n\nDo it.\n\n## 2. Clarifying questions\n\n"
                              "**Q one?**  \nA one\n")
        plan = self.R.plan_clarifying(new, 9, "Q two?\nA two")
        self.assertFalse(plan.heading)
        self.assertEqual(self.R.apply_line_edits(new, plan.edits),
                         "# T\n\nm\n\n## 1. User request\n\nDo it.\n\n## 2. Clarifying questions\n\n"
                         "**Q one?**  \nA one\n\n**Q two?**  \nA two\n")
        self.assertIsNone(self.R.plan_clarifying(log, 6, "\n\n"))

    def test_new_log(self):
        import datetime
        d = datetime.date(2026, 12, 31)
        self.assertEqual(self.R.tool_slug("ChatGPT"), "chatgpt")
        self.assertEqual(self.R.tool_slug("Google AI Mode"), "google-ai-mode")
        self.assertEqual(self.R.new_log_name([], d, "claude"), "2026-12-31-claude.md")
        self.assertEqual(self.R.new_log_name(["2026-12-31-claude.md"], d, "claude"), "2026-12-31-claude-1.md")
        self.assertEqual(self.R.new_log_name(["2026-12-31-claude.md", "2026-12-31-claude-1.md"], d, "claude"),
                         "2026-12-31-claude-2.md")
        text, line = self.R.new_log_text(d, "Claude", "Opus 5.5 High")
        self.assertEqual(text, "# 2026-12-31 Conversation with Claude\n\nOpus 5.5 High\n\n## 1. User request\n\n\n")
        self.assertEqual(line, 6)
        self.assertEqual([i.rule for i in self.R.check_text("2026-12-31-claude.md", text)], ["A3"])  # no response yet
        root = tempfile.mkdtemp()
        try:
            self.assertEqual(self.R.default_log_dir(root), os.path.join(root, "ai-assistance-logs"))
            os.makedirs(os.path.join(root, "gtk4", "ai-assistance-logs"))
            os.makedirs(os.path.join(root, "vibe-coding"))
            self.assertEqual(self.R.default_log_dir(root), os.path.join(root, "vibe-coding"))
            folder = os.path.join(root, "vibe-coding")
            for name, model in (("2026-12-29-claude.md", "Opus 5.5 High"), ("2026-12-30-claude-1.md", "Opus 5.6"),
                                ("2026-12-30-claude.md", "Old"), ("2026-12-31-gemini.md", "Gemini 3")):
                with open(os.path.join(folder, name), "w") as f:
                    f.write(f"# {name[:10]} Conversation\n\n{model}\n\n## 1. User request\n")
            self.assertEqual(self.R.last_model(folder, "claude"), "Opus 5.6")
            self.assertEqual(self.R.last_model(folder, "chatgpt"), "")
        finally:
            shutil.rmtree(root)


class NoNetworkTests(unittest.TestCase):
    def test_no_network_git_commands_in_sources(self):
        """No module builds a git command that could reach a remote."""
        bad = re.compile(r'["\'](fetch|pull|push|clone|ls-remote|submodule)["\']')
        for folder in ("qdvc", os.path.join("qdvc", "gtk4")):
            for name in os.listdir(os.path.join(ROOT, folder)):
                if not name.endswith(".py") or name == "gitcore.py":
                    continue
                with open(os.path.join(ROOT, folder, name), encoding="utf-8") as f:
                    self.assertIsNone(bad.search(f.read()), name)

    def test_manifest(self):
        with open(os.path.join(ROOT, "flatpak", "qdvc.codezeug.gtk4app.yml"), encoding="utf-8") as f:
            text = f.read()
        self.assertNotRegex(text, r"(?m)^[^#]*--share=network")
        self.assertNotIn("-Dgnutls=false", text)


class PureCoreTests(unittest.TestCase):
    def test_no_gi_in_pure_modules(self):
        core = os.path.join(ROOT, "qdvc")
        for name in os.listdir(core):
            if name.endswith(".py"):
                with open(os.path.join(core, name), encoding="utf-8") as f:
                    src = f.read()
                self.assertNotRegex(src, r"(?m)^\s*(import gi|from gi)", name)


if __name__ == "__main__":
    unittest.main()
