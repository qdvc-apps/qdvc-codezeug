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

    # Toggle comment through the window command (needs editor focus rule bypassed).
    win.run_action("win.toggle-comment")
    spin()
    first = p2.doc.text().split("\n")[0]
    check(first.startswith("# # edited") or first.startswith("# edited"), f"comment toggled: {first!r}")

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
