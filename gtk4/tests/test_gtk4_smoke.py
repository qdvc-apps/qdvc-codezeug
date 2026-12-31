"""Smoke tests of the GTK 4 front-end.

* With a stub ``gi`` (tests/stubs), every qdvc.gtk4 module must import: this
  runs anywhere, with or without GTK (spec §13).
* With GTK 4, libadwaita, GtkSourceView 5 and a display (``xvfb-run -a`` is
  enough), a driver runs the real app in a subprocess: it opens two
  folders, opens, edits and saves files through GtkSourceView's loader and
  saver (checking line endings survive), splits the editor, checks preview
  tabs, runs Find in Files and Replace All (an open buffer and a file on
  disk), builds the Quick Open index, creates and renames a file through the
  explorer, and restores the session in a second app.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULES = sorted(f"qdvc.gtk4.{n[:-3]}" for n in os.listdir(os.path.join(ROOT, "qdvc", "gtk4"))
                 if n.startswith("gtk4_") and n.endswith(".py"))

DRIVER = r'''
import os, sys, time
sys.path.insert(0, ROOT)
os.environ["GSK_RENDERER"] = "cairo"
os.environ["XDG_CONFIG_HOME"] = os.path.join(TMP, "config")
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("GtkSource", "5")
from gi.repository import GLib, GtkSource
GtkSource.init()
from qdvc.config import Config
from qdvc.gtk4 import gtk4_app

errors = []

def check(cond, what):
    if not cond:
        errors.append(what)
        print("FAIL:", what, flush=True)

def spin(seconds=0.3):
    end = time.time() + seconds
    ctx = GLib.MainContext.default()
    while time.time() < end:
        ctx.iteration(False)
        time.sleep(0.003)

def wait_for(pred, seconds=5.0):
    end = time.time() + seconds
    while time.time() < end:
        if pred():
            return True
        spin(0.05)
    return pred()

A = os.path.join(TMP, "alpha"); B = os.path.join(TMP, "beta")
os.environ.update(GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_NAME="T", GIT_COMMITTER_EMAIL="t@e",
                  GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

def git_out(*args):
    import subprocess
    return subprocess.run(["git", *args], cwd=A, capture_output=True, text=True).stdout.strip()

def first_run():
    app.window.open_folder(A)
    app.window.open_folder(B)
    win = app.window
    check(len(win.workspaces) == 2, "two workspaces")
    check(win.active_workspace().root == B, "second folder active")
    win.switch_workspace(win.workspaces[0])
    ws = win.active_workspace()
    v = ws.open_file(os.path.join(A, "crlf.txt"))
    check(wait_for(lambda: v.doc.loaded_ok), "crlf.txt loaded")
    check(v.doc.newline == "crlf", "CRLF detected")
    v.doc.buffer.insert(v.doc.buffer.get_end_iter(), "third\n")
    saved = []
    v.doc.save(lambda ok: saved.append(ok))
    check(wait_for(lambda: saved), "save finished")
    with open(os.path.join(A, "crlf.txt"), "rb") as f:
        data = f.read()
    check(data == b"one\r\ntwo\r\nthird\r\n", f"CRLF kept on save: {data!r}")
    check(not v.doc.modified, "not modified after save")

    # A file without a final newline keeps it that way unless the
    # preference asks for one.
    nf = ws.open_file(os.path.join(A, "nofinal.txt"))
    check(wait_for(lambda: nf.doc.loaded_ok), "nofinal.txt loaded")
    nf.doc.buffer.insert(nf.doc.buffer.get_end_iter(), "y")
    saved.clear(); nf.doc.save(lambda ok: saved.append(ok)); wait_for(lambda: saved)
    check(open(os.path.join(A, "nofinal.txt"), "rb").read() == b"xy", "no final newline added")
    win.config.set("insert_final_newline", True)
    saved.clear(); nf.doc.save(lambda ok: saved.append(ok)); wait_for(lambda: saved)
    check(open(os.path.join(A, "nofinal.txt"), "rb").read() == b"xy\n", "final newline added on request")
    win.config.set("insert_final_newline", False)

    # Preview tabs: a single-click preview is replaced by the next one.
    p1 = ws.open_file(os.path.join(A, "src", "main.py"), preview=True)
    wait_for(lambda: p1.doc.loaded_ok)
    p2 = ws.open_file(os.path.join(A, "src", "util.py"), preview=True)
    wait_for(lambda: p2.doc.loaded_ok)
    titles = [x.doc.title for x in ws.area.active_group.views]
    check("main.py" not in titles and "util.py" in titles, f"preview replaced: {titles}")
    check(p2.preview, "util.py is a preview")
    p2.doc.buffer.insert(p2.doc.buffer.get_start_iter(), "# edited\n")
    spin()
    check(not p2.preview, "editing pins a preview tab")

    # Indentation detected from content (util.py uses 2 spaces).
    check(p2.doc.use_spaces and p2.doc.indent_width == 2, f"indent detected: {p2.doc.indent_width}")

    # Split: the same document in a second group.
    g2 = ws.area.split()
    spin()
    check(len(ws.area.groups) == 2, "two groups after split")
    check(g2.active is not None and g2.active.doc is p2.doc, "split shows same document")
    check(ws.view_count(p2.doc) == 2, "document shown twice")

    # Toggle comment through the window command (the focus rule is bypassed
    # by run_action, as for the Command Palette), on and off again.
    p2.doc.place_cursor(1, 0)
    win.run_action("win.toggle-comment")
    spin()
    lines = p2.doc.text().split("\n")
    check(lines[1] == "# def helper():", f"comment toggled on: {lines[1]!r}")
    win.run_action("win.toggle-comment")
    spin()
    check(p2.doc.text().split("\n")[1] == "def helper():", "comment toggled off")

    # Find in Files and Replace All: one file open (changed in its buffer),
    # one only on disk.
    ws.show_search()
    spin()
    ws.search.entry.set_text("needle")
    ws.search.run()
    check(wait_for(lambda: not ws.search._running and ws.search.root_store.get_n_items() > 0), "search results")
    rels = sorted(ws.search.root_store.get_item(i).fr.rel for i in range(ws.search.root_store.get_n_items()))
    check(rels == ["notes.md", "src/util.py"], f"search files: {rels}")
    ws.search.set_replace(True)
    ws.search.replace_entry.set_text("thread")
    # Answer the confirmation directly.
    orig_confirm = win.confirm
    win.confirm = lambda h, b, a, cb, destructive=False: cb(True)
    ws.search.replace_all()
    win.confirm = orig_confirm
    spin(0.5)
    with open(os.path.join(A, "notes.md"), encoding="utf-8") as f:
        check("thread" in f.read(), "replaced on disk")
    with open(os.path.join(A, "src", "util.py"), encoding="utf-8") as f:
        check("needle" in f.read(), "open file untouched on disk")
    check("thread" in p2.doc.text() and p2.doc.modified, "open file changed in its buffer")

    # Quick Open's index ignores .gitignore'd files.
    done = []
    ws.ensure_file_index(lambda: done.append(True))
    check(wait_for(lambda: done), "file index built")
    check("src/main.py" in ws.file_index and "build/out.txt" not in ws.file_index,
          f"index content: {ws.file_index}")

    # Explorer: create and rename a file, following the open document.
    p = os.path.join(A, "src", "new.txt")
    with open(p, "w") as f:
        f.write("new\n")
    check(wait_for(lambda: ws.explorer.reveal(p), 3), "new file appears in explorer")
    v3 = ws.open_file(p)
    wait_for(lambda: v3.doc.loaded_ok)
    os.rename(p, p + ".bak")
    ws.path_renamed(p, p + ".bak")
    check(v3.doc.path == p + ".bak", "document follows rename")

    # External change reloads an unmodified document quietly.
    with open(p + ".bak", "w") as f:
        f.write("changed outside\n")
    check(wait_for(lambda: "changed outside" in v3.doc.text(), 4), "external change reloaded")

    # Git: the folder is a repository (made by the test); stage and commit
    # through Source Control, with "stage everything?" answered yes.
    check(wait_for(lambda: ws.git.is_repo and ws.git.status is not None, 6), "repository detected")
    if ws.git.status is not None:
        changed = {e.path for e in ws.git.status.entries}
        check("notes.md" in changed, f"status lists changes: {sorted(changed)}")
    ws.scm.message.get_buffer().set_text("[AI-assisted] [fix] Replace needles\n\nCo-authored-by: C <c@x>")
    win.confirm = lambda h, b, a, cb, destructive=False: cb(True)
    ws.scm.commit()
    win.confirm = orig_confirm
    check(wait_for(lambda: git_out("log", "-1", "--format=%s") == "[AI-assisted] [fix] Replace needles", 8),
          "commit made through Source Control")
    check(wait_for(lambda: ws.git.status is not None and not ws.git.status.staged, 5), "nothing staged after commit")

    # Markdown preview to the side, and the outline.
    md = ws.open_file(os.path.join(A, "notes.md"))
    wait_for(lambda: md.doc.loaded_ok)
    win.act_markdown_preview_side()
    spin(0.6)
    pv = [v for v in ws.area.all_views() if type(v).__name__ == "MarkdownPreview"]
    check(len(pv) == 1, "preview opened")
    if pv:
        text = pv[0].buffer.get_text(pv[0].buffer.get_start_iter(), pv[0].buffer.get_end_iter(), True)
        check(text.startswith("Notes"), f"preview rendered: {text[:40]!r}")
        check(pv[0].group is not md.group, "preview in another group")
    py = ws.open_file(os.path.join(A, "src", "util.py"))
    spin(0.8)
    names = [s.name for s in ws.rightbar.outline._symbols]
    check(names == ["helper"], f"outline: {names}")

    # An AI assistance log that records the first commit.
    first = git_out("rev-list", "--max-parents=0", "HEAD")
    logp = os.path.join(A, "ai-assistance-logs", "2026-01-01-claude.md")
    os.makedirs(os.path.dirname(logp))
    with open(logp, "w") as f:
        f.write("# 2026-01-01 Conversation with Claude\n\nOpus\n\n## 1. User request\n\nGo.\n\n"
                "## 2. LLM response\n\nDone.\n\n_Committed as " + first + "_\n\n## 3. User request\n\n"
                "Replace.\n\n## 4. LLM response\n\nDone.\n")
    lv = ws.open_file(logp)
    check(wait_for(lambda: lv.logbar is not None and "Checking" not in lv.logbar.summary.get_label(), 6),
          "log validated")
    if lv.logbar is not None:
        problems = [(i.severity, i.message) for i in lv.logbar.issues if i.severity != "info"]
        check(problems == [], f"log problems: {problems}")
        lv.go_to(18, 0)
        newest = git_out("rev-parse", "HEAD")
        lv.logbar.insert_commit(newest)
        check(("_Committed as " + newest + "_") in lv.doc.text(), "commit line inserted")
        check(wait_for(lambda: not any(i.message.startswith("The latest response") for i in lv.logbar.issues), 6),
              "inserted record satisfies the latest response")

        # A pasted clarifying-questions exchange, at the cursor's turn ("Replace.", turn 3).
        lv.go_to(lv.doc.text().split("\n").index("Replace."), 0)
        lv.logbar.insert_clarifying("Which needles?\nAll of them\n\nAnd the haystack?\nLeave it\n")
        t = lv.doc.text()
        check("## 3. User request\n\nReplace.\n\n## 4. Clarifying questions\n\n**Which needles?**  \nAll of them\n\n"
              "**And the haystack?**  \nLeave it\n\n## 5. LLM response" in t, f"clarifying questions pasted: {t!r}")
        lv.doc.buffer.undo()
        check("Clarifying" not in lv.doc.text() and "## 4. LLM response" in lv.doc.text(),
              "pasting is one undo step")

    # The preview to the side follows the active Markdown editor (it followed the log).
    if pv:
        check(pv[0].doc is lv.doc, "preview follows the active Markdown editor")
        md = ws.open_file(os.path.join(A, "notes.md"))
        check(wait_for(lambda: pv[0].doc is md.doc, 2), "preview follows back")
        check(pv[0].tab_title() == "Preview notes.md", f"preview tab title: {pv[0].tab_title()}")

        # Scrolling the preview scrolls the editor, and the other way round.
        md.doc.buffer.set_text("".join(f"## Section {i}\n\nParagraph {i} " + "words " * 30 + "\n\n"
                                       for i in range(120)))
        check(wait_for(lambda: pv[0].scroller.get_vadjustment().get_upper() > 3000, 4), "long preview rendered")
        spin(0.4)
        padj, eadj = pv[0].scroller.get_vadjustment(), md.scrolled.get_vadjustment()
        pv[0]._lead = "preview"
        line_y = {line: y for line, y in pv[0]._marks()}
        padj.set_value(line_y[240])                       # "## Section 60"
        spin(0.2)
        top = md.view.get_line_at_y(int(eadj.get_value()))[0].get_line()
        check(abs(top - 240) <= 2, f"editor follows the preview: top line {top}")
        pv[0]._lead = "editor"
        ok, it = md.doc.buffer.get_iter_at_line(120)       # "## Section 30"
        eadj.set_value(md.view.get_line_yrange(it)[0])
        spin(0.2)
        check(abs(padj.get_value() - line_y[120]) < 30, f"preview follows the editor: {padj.get_value()} "
                                                         f"vs {line_y[120]}")

    # The explorer selects the active tab's file.
    up = ws.open_file(os.path.join(A, "src", "util.py"))
    check(wait_for(lambda: ws.explorer.selected() is not None and ws.explorer.selected().path == up.doc.path, 3),
          "explorer follows the active tab")

    # Typing over a selection wraps it: * in Markdown (twice for bold), ( everywhere, * not in Python.
    from gi.repository import Gdk
    b = md.doc.buffer
    b.set_text("make this bold\n")
    b.select_range(b.get_iter_at_offset(5), b.get_iter_at_offset(9))
    check(md._on_key(None, Gdk.KEY_asterisk, 0, 0) and md._on_key(None, Gdk.KEY_asterisk, 0, 0), "* wraps")
    check(md.doc.text() == "make **this** bold\n", f"wrapped: {md.doc.text()!r}")
    sel = b.get_selection_bounds()
    check(bool(sel) and b.get_text(sel[0], sel[1], True) == "this", "the wrapped text stays selected")
    b.undo()
    check(md.doc.text() == "make *this* bold\n", f"each wrap is one undo step: {md.doc.text()!r}")
    ub = up.doc.buffer
    at = up.doc.text().index("def helper") + 4
    ub.select_range(ub.get_iter_at_offset(at), ub.get_iter_at_offset(at + 6))   # "helper"
    check(not up._on_key(None, Gdk.KEY_asterisk, 0, 0), "* doesn't wrap outside Markdown")
    check(up._on_key(None, Gdk.KEY_parenleft, 0, 0) and "def (helper)" in up.doc.text(),
          f"( wraps: {up.doc.text()[:40]!r}")
    check(not up._on_key(None, Gdk.KEY_parenleft, 0, Gdk.ModifierType.CONTROL_MASK), "not with Ctrl")

    # A new AI assistance log for today, then a second one the same day.
    import datetime
    from qdvc.gtk4.gtk4_recordkeeping import create_new_log
    today = datetime.date.today().isoformat()
    n1 = create_new_log(ws, "ChatGPT", "GPT-5")
    check(n1 is not None and os.path.basename(n1.doc.path) == f"{today}-chatgpt.md", "new log named")
    if n1 is not None:
        check(wait_for(lambda: n1.doc.loaded_ok), "new log loaded")
        check(n1.doc.text().startswith(f"# {today} Conversation with ChatGPT\n\nGPT-5\n\n## 1. User request\n"),
              f"new log text: {n1.doc.text()!r}")
        check(n1.logbar is not None and n1.cursor()[0] == 6, f"new log is a log, cursor {n1.cursor()}")
    n2 = create_new_log(ws, "ChatGPT")
    check(n2 is not None and os.path.basename(n2.doc.path) == f"{today}-chatgpt-1.md", "second log numbered")
    check(win.config.get("ai_log_tool") == "ChatGPT", "tool remembered")

    # Leave without questions; keep the session.
    for w in win.workspaces:
        for d in w.all_docs():
            d.buffer.set_modified(False)
    win.close()
    app.quit()
    return False

def second_run():
    win = app.window
    check(len(win.workspaces) == 2, f"session restored {len(win.workspaces)} workspaces")
    ws = win.find_workspace(A)
    check(ws is not None and len(ws.area.groups) == 2, "groups restored")
    titles = sorted(v.doc.title for v in ws.area.all_views()) if ws else []
    check("crlf.txt" in titles, f"files restored: {titles}")
    win.close()
    app.quit()
    return False

app = gtk4_app.App()
app.connect("activate", lambda _a: GLib.timeout_add(400, first_run))
app.run([])
cfg = Config()
cfg.set("reopen_workspaces", True)
app = gtk4_app.App(cfg)
app.connect("activate", lambda _a: GLib.timeout_add(800, second_run))
app.run([])
print("ERRORS:", len(errors), flush=True)
sys.exit(1 if errors else 0)
'''


def _have_gtk() -> bool:
    try:
        r = subprocess.run([sys.executable, "-c",
                            "import gi; gi.require_version('Gtk','4.0'); gi.require_version('Adw','1');"
                            "gi.require_version('GtkSource','5'); from gi.repository import Gtk, Adw, GtkSource"],
                           capture_output=True, timeout=60)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class StubImportTests(unittest.TestCase):
    def test_every_module_imports(self):
        code = ("import sys, importlib; sys.path.insert(0, %r); sys.path.insert(0, %r)\n"
                "for m in %r:\n    importlib.import_module(m)\nprint('ok')"
                % (os.path.join(ROOT, "tests", "stubs"), ROOT, MODULES))
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ok", r.stdout)


@unittest.skipUnless(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"), "no display")
@unittest.skipUnless(_have_gtk(), "GTK 4, libadwaita or GtkSourceView 5 not available")
class WindowTests(unittest.TestCase):
    def test_driver(self):
        tmp = tempfile.mkdtemp(prefix="cz-smoke-")
        try:
            a = os.path.join(tmp, "alpha")
            files = {
                "crlf.txt": b"one\r\ntwo\r\n",
                "nofinal.txt": b"x",
                "src/main.py": b"def main():\n    return 1\n",
                "src/util.py": b"def helper():\n  if True:\n    return 'needle'\n  return None\n",
                "notes.md": b"# Notes\n\nFind the needle here.\n",
                "build/out.txt": b"needle in build\n",
                ".gitignore": b"build/\n",
            }
            for rel, data in files.items():
                p = os.path.join(a, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as f:
                    f.write(data)
            if shutil.which("git"):
                env = dict(os.environ, GIT_AUTHOR_NAME="T", GIT_AUTHOR_EMAIL="t@e", GIT_COMMITTER_NAME="T",
                           GIT_COMMITTER_EMAIL="t@e", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
                for cmd in (["init", "-q", "-b", "main"], ["add", "-A"],
                            ["commit", "-q", "-m", "[AI-assisted] [feat] Start\n\nCo-authored-by: C <c@x>"]):
                    subprocess.run(["git", *cmd], cwd=a, env=env, check=True, capture_output=True)
            os.makedirs(os.path.join(tmp, "beta"))
            with open(os.path.join(tmp, "beta", "readme.txt"), "w") as f:
                f.write("beta\n")
            script = os.path.join(tmp, "driver.py")
            with open(script, "w") as f:
                f.write(f"ROOT = {ROOT!r}\nTMP = {tmp!r}\n" + DRIVER)
            r = subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=240)
            out = r.stdout + r.stderr
            self.assertEqual(r.returncode, 0, out[-4000:])
            self.assertIn("ERRORS: 0", out)
            self.assertNotIn("Traceback", out, out[-4000:])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
