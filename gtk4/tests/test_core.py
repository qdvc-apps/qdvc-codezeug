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

from qdvc import config, fileindex, fuzzy, naming, search, session, textutil, ui_prefs  # noqa: E402
from qdvc.ignore import IgnoreRules, compile_rule, matches_any  # noqa: E402
from qdvc.platform_utils import terminal_command  # noqa: E402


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
        argv = terminal_command("/w", "sandbox", "", flatpak=True)
        self.assertNotIn("flatpak-spawn", argv)
        self.assertEqual(terminal_command("/w", "host", "zsh -i", flatpak=False), ["zsh", "-i"])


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
