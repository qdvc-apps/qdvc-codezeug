#!/usr/bin/env python3
"""Render the app to PNG files without a desktop, for checking the UI.

    xvfb-run -a python3 tools/snapshot.py OUTDIR [--dark] [--standard] [--width W --height H] [--steps a,b]

Opens two workspaces with a throwaway config (a copy of this app's own
source, and a small made-up project in several languages), opens files,
splits the editor, and visits Quick Open, the Command Palette, Find in
Files, the find bar, the terminal and the dialogs, saving a screenshot
after each step (OUTDIR/NN-name.png). Exits non-zero if any step raised.
"""

import argparse
import os
import shutil
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("GSK_RENDERER", "cairo")
os.environ.setdefault("GTK_A11Y", "none")

parser = argparse.ArgumentParser()
parser.add_argument("outdir")
parser.add_argument("--dark", action="store_true")
parser.add_argument("--standard", action="store_true", help="standard (Adwaita) density instead of compact")
parser.add_argument("--width", type=int, default=1440)
parser.add_argument("--height", type=int, default=900)
parser.add_argument("--steps", default="all")
args = parser.parse_args()

tmp = tempfile.mkdtemp(prefix="qdvc-codezeug-snap-")
os.environ["XDG_CONFIG_HOME"] = os.path.join(tmp, "config")
own = os.path.join(tmp, "qdvc-codezeug")
shutil.copytree(ROOT, own, ignore=shutil.ignore_patterns("build", ".flatpak-builder", "__pycache__", "screenshots"))
demo = os.path.join(tmp, "orbit-demo")
SAMPLE = {
    "README.md": "# Orbit demo\n\nA made-up project to show syntax highlighting.\n\n- `src/` the Rust core\n- `web/` the front end\n",
    "Cargo.toml": '[package]\nname = "orbit"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nserde = "1"\n',
    "src/main.rs": ("use std::collections::HashMap;\n\n/// A body in orbit.\n#[derive(Debug, Clone)]\npub struct Body {\n"
                    "    pub name: String,\n    pub mass: f64,\n    pub radius_km: f64,\n}\n\nfn main() {\n"
                    "    let mut bodies: HashMap<&str, Body> = HashMap::new();\n"
                    "    bodies.insert(\"earth\", Body { name: \"Earth\".into(), mass: 5.97e24, radius_km: 6371.0 });\n"
                    "    for (key, body) in &bodies {\n        println!(\"{key}: {:?}\", body);\n    }\n}\n"),
    "src/physics.rs": "pub const G: f64 = 6.674e-11;\n\npub fn gravity(m1: f64, m2: f64, r: f64) -> f64 {\n    G * m1 * m2 / (r * r)\n}\n",
    "web/app.js": ("// Front end\nimport { render } from './render.js';\n\nconst bodies = await fetch('/api/bodies').then(r => r.json());\n"
                   "\nexport function main(root) {\n  for (const b of bodies) {\n    render(root, b);\n  }\n}\n"),
    "web/render.js": "export function render(root, body) {\n  const el = document.createElement('li');\n  el.textContent = `${body.name}`;\n  root.append(el);\n}\n",
    "web/style.css": "body {\n  font-family: system-ui, sans-serif;\n  margin: 0;\n}\n\nli { padding: 2px 8px; }\n",
    "config/orbit.yml": "simulation:\n  step_seconds: 60\n  bodies:\n    - earth\n    - moon\n",
    ".gitignore": "target/\n*.log\n",
}
SAMPLE["docs/guide.md"] = (
    "# Orbit guide\n\nOrbit simulates **bodies** in orbit. See [the code](../src/main.rs) or the "
    "[physics section](#physics).\n\n## Getting started\n\n1. Install Rust.\n2. Run `cargo run`.\n"
    "   - add `--release` for speed\n3. Edit `config/orbit.yml`.\n\n> Note: masses are in *kilograms*.\n\n"
    "## Physics\n\n| Body | Mass (kg) | Radius |\n|:--|--:|--:|\n| Earth | 5.97e24 | 6371 km |\n"
    "| Moon | 7.35e22 | 1737 km |\n\n```rust\npub fn gravity(m1: f64, m2: f64, r: f64) -> f64 {\n"
    "    G * m1 * m2 / (r * r)\n}\n```\n\n---\n\n- [x] Two-body problem\n- [ ] N-body problem\n")
for rel, text in SAMPLE.items():
    p = os.path.join(demo, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)

# Make the demo a Git repository with AI-assisted commits and a chat log.
import subprocess  # noqa: E402
GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME="Ada Lovelace", GIT_AUTHOR_EMAIL="ada@example.org",
               GIT_COMMITTER_NAME="Ada Lovelace", GIT_COMMITTER_EMAIL="ada@example.org",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")


def git(*a, inp=None):
    return subprocess.run(["git", *a], cwd=demo, env=GIT_ENV, input=inp, capture_output=True, text=True).stdout


git("init", "-q", "-b", "main")
git("add", "-A")
git("commit", "-q", "-F", "-", inp="[AI-assisted] [feat] Create the orbit demo\n\nCo-authored-by: Claude <noreply@anthropic.com>\n")
h1 = git("rev-parse", "HEAD").strip()
with open(os.path.join(demo, "src", "physics.rs"), "a") as f:
    f.write("\npub fn escape_velocity(m: f64, r: f64) -> f64 {\n    (2.0 * G * m / r).sqrt()\n}\n")
git("commit", "-q", "-a", "-F", "-", inp="[AI-assisted] [feat] Add escape velocity\n\nCo-authored-by: Claude <noreply@anthropic.com>\n")
LOG = ("# 2026-12-29 Conversation with Claude\n\nOpus 5.5 High\n\n## 1. User request\n\nCreate an orbit demo.\n\n"
       "## 2. LLM response\n\nHere it is.\n\n_Committed as " + h1 + "_\n\n## 3. User request\n\n"
       "Add escape velocity.\n\n## 4. LLM responce\n\nDone: `escape_velocity` is in physics.rs.\n")
os.makedirs(os.path.join(demo, "ai-assistance-logs"))
with open(os.path.join(demo, "ai-assistance-logs", "2026-12-29-claude.md"), "w") as f:
    f.write(LOG)
with open(os.path.join(demo, "src", "main.rs"), "a") as f:
    f.write("// TODO: read config/orbit.yml\n")
with open(os.path.join(demo, "web", "theme.css"), "w") as f:
    f.write(":root { --accent: #1c71d8; }\n")
git("add", "web/theme.css")
os.makedirs(args.outdir, exist_ok=True)

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GtkSource", "5")
from gi.repository import Adw, GLib, Gtk, GtkSource  # noqa: E402

GtkSource.init()
from qdvc.config import Config  # noqa: E402
from qdvc.gtk4 import gtk4_app  # noqa: E402

cfg = Config()
cfg.set("window_width", args.width)
cfg.set("window_height", args.height)
cfg.set("reopen_workspaces", False)
cfg.set("density", "standard" if args.standard else "compact")
cfg.set("editor_font", "DejaVu Sans Mono 10")
cfg.set("terminal_location", "sandbox")
cfg.set("color_scheme", "dark" if args.dark else "system")
app = gtk4_app.App(cfg)
counter = [0]
failures = []


def settle(ms=250):
    end = time.time() + ms / 1000
    ctx = GLib.MainContext.default()
    while time.time() < end:
        ctx.iteration(False)
        time.sleep(0.004)


def shoot(name, widget=None):
    settle()
    win = app.window
    widget = widget or win
    node = None
    for _ in range(10):
        settle(60)
        paintable = Gtk.WidgetPaintable.new(widget)
        snap = Gtk.Snapshot()
        paintable.snapshot(snap, widget.get_width(), widget.get_height())
        node = snap.to_node()
        if node is not None:
            break
    if node is None:
        failures.append(name)
        return
    texture = widget.get_native().get_renderer().render_texture(node, None)
    counter[0] += 1
    path = os.path.join(args.outdir, f"{counter[0]:02d}-{name}.png")
    texture.save_to_png(path)
    print("saved", path)


def dialog_shot(name):
    shoot(name)
    dlg = app.window.get_visible_dialog() if hasattr(app.window, "get_visible_dialog") else None
    if dlg is not None:
        dlg.force_close()
        settle()


STEPS = []


def step(fn):
    STEPS.append(fn)
    return fn


def win():
    return app.window


def ws():
    return app.window.active_workspace()


@step
def welcome():
    shoot("welcome")


@step
def workspaces():
    win().open_folder(own)
    win().open_folder(demo)
    w = ws()
    w.explorer.restore_expanded(["src", "web"])
    w.open_file(os.path.join(demo, "src", "main.rs"))
    w.open_file(os.path.join(demo, "web", "app.js"))
    w.open_file(os.path.join(demo, "src", "physics.rs"))
    w.open_file(os.path.join(demo, "config", "orbit.yml"), preview=True)
    settle(400)
    w.reveal_in_explorer(os.path.join(demo, "src", "physics.rs"))
    shoot("workspace")


@step
def split():
    w = ws()
    w.area.split()
    v = w.open_file(os.path.join(demo, "web", "style.css"))
    v.doc.buffer.insert_at_cursor("/* edited */\n")
    shoot("split")


@step
def own_source():
    win().switch_workspace(win().workspaces[0])
    w = ws()
    w.explorer.restore_expanded(["qdvc", "qdvc/gtk4"])
    w.open_file(os.path.join(own, "qdvc", "gtk4", "gtk4_editor.py"), line=120)
    w.open_file(os.path.join(own, "qdvc", "ui_prefs.py"))
    w.open_file(os.path.join(own, "qdvc", "gtk4", "gtk4_editor.py"))
    settle(500)
    shoot("own-source")


@step
def findbar():
    v = win().active_view()
    v.findbar.open(replace=True)
    v.findbar.entry.set_text("group")
    settle(300)
    v.findbar.next()
    shoot("findbar")
    v.findbar.close()


@step
def quick_open():
    win().act_quick_open()
    settle(800)
    win().palette.entry.set_text("gtkwin")
    shoot("quick-open")
    win().palette.close()


@step
def command_palette():
    win().act_command_palette()
    win().palette.entry.set_text(">toggle")
    shoot("command-palette")
    win().palette.close()


@step
def find_in_files():
    w = ws()
    w.show_search()
    settle()
    w.search.entry.set_text("set_active")
    w.search.run()
    settle(1500)
    shoot("find-in-files")


@step
def terminal():
    w = ws()
    w.set_sidebar("explorer")
    w.set_panel_visible(True)
    settle(1200)
    shoot("terminal")


@step
def dark():
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    settle(400)
    shoot("dark")
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK if args.dark
                                                    else Adw.ColorScheme.DEFAULT)


@step
def source_control():
    win().switch_workspace(win().workspaces[1])
    w = ws()
    w.show_scm()
    settle(1200)
    w.scm.message.get_buffer().set_text("[AI-assisted] [feat] Read the configuration")
    item = w.scm._groups.get("changes")
    if item is not None and item.children.get_n_items():
        w.scm.open_changes(item.children.get_item(0))
    settle(800)
    shoot("source-control")


@step
def markdown_preview():
    w = ws()
    w.set_sidebar("explorer")
    w.set_panel_visible(False)
    for g in list(w.area.groups)[1:]:
        for v in list(g.views):
            g.remove_view(v)
    v = w.open_file(os.path.join(demo, "docs", "guide.md"))
    settle(500)
    win().act_markdown_preview_side()
    settle(1200)
    shoot("markdown-preview")
    # The preview to the side follows the active Markdown editor.
    w.open_file(os.path.join(demo, "README.md"), group=w.area.groups[0])
    settle(1200)
    shoot("markdown-preview-follows")
    w.open_file(os.path.join(demo, "docs", "guide.md"), group=w.area.groups[0])
    settle(800)


@step
def ai_log():
    w = ws()
    w.open_file(os.path.join(demo, "ai-assistance-logs", "2026-12-29-claude.md"))
    settle(2500)
    v = win().active_view()
    v.go_to(17, 0)
    settle(300)
    shoot("ai-log")
    v.logbar.summary.popup()
    settle(600)
    shoot("ai-log-problems", v.logbar.summary.get_popover())
    v.logbar.summary.popdown()
    v.logbar.insert_button.popup()
    settle(1200)
    shoot("ai-log-insert", v.logbar.insert_popover)
    v.logbar.insert_button.popdown()
    rows = v.logbar.commit_list
    row = rows.get_row_at_index(1)
    if row is not None:
        v.logbar._pick_commit(row)
        settle(1500)
        shoot("ai-log-inserted")


CLARIFYING = ("Should escape velocity use the body's mean radius or its equatorial radius?\n"
              "Mean radius (Recommended)\n\nWhich units should the result be in?\nkm/s\n")


@step
def ai_log_clarifying():
    w = ws()
    w.open_file(os.path.join(demo, "ai-assistance-logs", "2026-12-29-claude.md"))
    settle(800)
    v = win().active_view()
    v.doc.buffer.set_text(LOG)
    v.go_to(14, 0)                       # "Add escape velocity."
    settle(200)
    v.logbar.insert_clarifying(CLARIFYING)
    settle(1500)
    shoot("ai-log-clarifying")


@step
def new_ai_log():
    win().act_new_ai_log()
    settle(600)
    dialog_shot("new-ai-log")


@step
def preferences():
    app.activate_action("preferences", None)
    settle(400)
    dialog_shot("preferences")


@step
def shortcuts():
    app.activate_action("shortcuts", None)
    settle(400)
    dialog_shot("shortcuts")


def run_steps():
    wanted = None if args.steps == "all" else set(args.steps.split(","))
    for fn in STEPS:
        if wanted and fn.__name__ not in wanted:
            continue
        try:
            fn()
            settle(100)
        except Exception:
            traceback.print_exc()
            failures.append(fn.__name__)
    # Leave without the unsaved-changes question.
    for w in list(win().workspaces):
        for d in w.all_docs():
            d.buffer.set_modified(False)
    win().close()
    app.quit()
    return False


def activate(_a):
    if args.dark:
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    GLib.timeout_add(700, run_steps)


app.connect("activate", activate)
app.run([])
shutil.rmtree(tmp, ignore_errors=True)
if failures:
    print("FAILED:", ", ".join(failures))
    sys.exit(1)
