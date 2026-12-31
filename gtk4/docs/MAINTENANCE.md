# QDVC Codezeug for GNOME — Maintenance Guide

The shared conventions of the QDVC GTK apps are in the **QDVC Python desktop
applications specification**,
<https://github.com/qdvc-apps/qdvc-python-gtk-app-specification/>. This guide
covers only what is specific to this app, and every place it departs from
the specification (§3). The packaging (a Flatpak built by
`scripts/build-app.sh`) follows the GTK 4 edition of QDVC Empirics.

## 1. Layout

```
qdvc_codezeug.py          entry point (checks Python, GTK 4, libadwaita ≥ 1.5, GtkSourceView 5; VTE optional)
qdvc/                     pure core: no GTK imports (a test enforces this)
  __init__.py             APP_ID, APP_NAME, PRGNAME, __version__
  config.py               preferences and per-computer state (YAML at the XDG location)
  yamlio.py               the suite's own YAML reader and writer, copied from QDVC Empirics
  fsutil.py               atomic writes that keep the file's mode, binary sniffing
  ignore.py               gitignore-syntax rules (from the gitignore manual's PATTERN FORMAT)
  fileindex.py            one folder for the explorer, every file for Quick Open and search
  fuzzy.py                fuzzy matching and scoring
  search.py               Find in Files and Replace (line by line, keeps line endings)
  textutil.py             indentation detection, comment toggling, trailing whitespace, wrapping selections
  naming.py               tab labels for same-named files, display paths, new-file names
  session.py              the session (open folders, groups, files) as plain data
  ui_prefs.py             COMMANDS: every command, its title, section and accelerators
  platform_utils.py       Flatpak detection, the terminal's shell command (through `script`, or HOST_RELAY, on the host)
  markdown.py             the Markdown parser behind the preview
  outline.py              outlines: Python's ast, Markdown headings, patterns for other languages
  gitcore.py              git commands (local ones only: ALLOWED) and their parsers
  recordkeeping.py        the Vibecoding Recordkeeping Specification: detecting logs, checking them,
                          clarifying questions, new logs
qdvc/gtk4/                the GTK 4 / libadwaita front-end (every module gtk4_*)
  gtk4_app.py             Adw.Application: accelerators, CSS, icons, app.* actions
  gtk4_window.py          the window: title bar, workspace tabs, activity bar, dialogs, command handlers
  gtk4_actions.py         win.* actions from COMMANDS, what each needs, the terminal key rule
  gtk4_workspace.py       one folder: side bar, editor area, panel, documents, file index, session
  gtk4_document.py        a file in a GtkSource.Buffer: load, save, disk changes, indentation
  gtk4_editor.py          TabContent, editor views, tabs, groups and the split layout
  gtk4_mdpreview.py       the Markdown preview (a TabContent)
  gtk4_diffview.py        read-only diffs of files and commits (a TabContent)
  gtk4_git.py             a workspace's repository: runs git, keeps the status
  gtk4_scm.py             the Source Control view
  gtk4_rightbar.py        the secondary side bar: Outline and Git history
  gtk4_recordkeeping.py   the bar above an AI assistance log; the New AI Assistance Log dialog
  gtk4_findbar.py         find and replace within one editor
  gtk4_explorer.py        the file tree
  gtk4_search.py          Find in Files
  gtk4_terminal.py        the terminal panel (VTE)
  gtk4_palette.py         Quick Open, Command Palette, Go to Line
  gtk4_statusbar.py       the status bar and its menus
  gtk4_preferences.py     Adw.PreferencesDialog
  gtk4_shortcuts.py       the Keyboard Shortcuts dialog
  gtk4_util.py            idle/timeout wrappers, widget helpers, menus, the stylesheets
tests/                    test_core.py (pure core), test_gtk4_smoke.py (stub-gi imports; a driver
                          that runs the real app under a display)
tests/stubs/gi/           the permissive fake gi used by the import test (from QDVC Empirics)
data/                     desktop file, metainfo, launcher, icons
flatpak/                  the manifest, qdvc.codezeug.gtk4app.yml
scripts/build-app.sh      checks, tests, builds and installs the Flatpak
tools/snapshot.py         renders every view and dialog to PNGs (xvfb-run)
docs/                     DESIGN, this guide, screenshots
```

## 2. Where to touch

- **A new command**: add it to `COMMANDS` in `qdvc/ui_prefs.py` (title,
  section, accelerators). Say what it needs in `NEEDS` in `gtk4_actions.py`.
  Write `act_<name>` on `MainWindow`. The accelerator, the shortcuts dialog
  and the palette follow. If the shell should not lose its key while a
  terminal has the focus, leave it out of `TERMINAL_KEYS`. A command whose
  key lists or entries also use needs `"editor"`.
- **A preference**: a default in `config.DEFAULTS` (and `CHOICES` if it has
  a fixed set of values), a row in `gtk4_preferences.py`, and its effect in
  `apply_prefs` (window, workspace or view).
- **Density**: `COMPACT_CSS` and `STANDARD_CSS` in `gtk4_util.py`. Change
  sizes only, and check both with `tools/snapshot.py` and `--standard`.
- **A new icon**: `data/icons/hicolor/scalable/actions/cz-<name>-symbolic.svg`.
  Use `scalable/actions`, not `symbolic/actions`: the hicolor theme's
  `index.theme` lists no `symbolic/actions` folder, so icons there are never
  found. Add any new folder to the manifest's install commands.
- **A new kind of tab**: subclass `TabContent` (gtk4_editor.py), give it an
  `identity` (so it isn't opened twice) and a title and icon, and open it
  with `EditorArea.open_content(identity, factory, group, preview, focus)`.
- **A git operation**: add its argument builder to `qdvc/gitcore.py` and,
  if it's a new subcommand, to `ALLOWED`. Never add one that talks to a
  remote: `FORBIDDEN` and `NoNetworkTests` refuse fetch, pull, push, clone,
  remote and the like.
- **Outline for another language**: add patterns to `PATTERNS` in
  `qdvc/outline.py`, keyed by its GtkSourceView language id, and a case to
  `OutlineTests`.
- **A tool for new logs**: add it to `TOOLS` in `qdvc/recordkeeping.py`
  (the name in the title, then the file name's tool part).
- **A character that wraps selections**: `SURROUND_PAIRS` (every file) or
  `SURROUND_MARKDOWN` in `qdvc/textutil.py`.
- **A recordkeeping check**: in `check_text` or `check_git`, tagged with the
  rule it comes from. Base it on the specification's wording; use real logs
  only to decide what to tolerate (Cursed Knowledge: parser rules from
  samples).
- **git**: the manifest builds it with `NO_RUST=1` and `NO_CURL=1`. Git 3.0
  will require Rust, and then needs the SDK's Rust extension.
- **VTE or its subprojects**: the manifest pins each by tag and commit. When
  updating VTE, check its `subprojects/*.wrap` for the revisions it expects,
  update the three subproject sources to match, and keep the shell source
  that copies `subprojects/packagefiles/<name>` into place (meson applies a
  wrap's patch directory only when it downloads the subproject itself).

## 3. Departures from the specification

Each is deliberate. The reasons:

1. **GTK 4 only** (§2, §3, §8). There is no GTK 3 front-end, no backend
   dispatcher and no backend selector in Preferences. The app was asked for
   as a GTK 4 / libadwaita app, as the GTK 4 edition of QDVC Empirics is.
   `MAINTENANCE_GTK3_GTK4.md` is omitted for the same reason.
2. **Application ID `qdvc.codezeug.gtk4app`** (§7.1, which asks for
   `qdvc.<App>`). It follows QDVC Empirics' GTK 4 edition. The desktop file
   is named after the ID, as GNOME on Wayland needs (Cursed Knowledge),
   and `GLib.set_prgname("qdvc-codezeug")` matches `StartupWMClass`.
3. **The app's own icon** (§7.3). The Flatpak installs it, and
   `accessories-text-editor` is the themed fallback when it isn't installed
   (a checkout).
4. **Installed as a Flatpak** (§7.4). The Flatpak installs the desktop file.
   Running from a checkout is documented in the README.
5. **Compact density by default** (§9, "MUST follow the GNOME HIG"). The
   point of the app is to fit more on the screen than GNOME's spacing
   allows. Only sizes change, and Preferences offers the Standard (Adwaita)
   density.
6. **No `Adw.HeaderBar` and no `Adw.ViewStack`/`ViewSwitcher`** (§9). The
   title bar is a hand-laid `Gtk.WindowHandle` because it holds
   left-aligned workspace tabs. The views are VS Code's (activity bar, side
   bar, editor groups, panel), not a view switcher. The primary menu still
   ends with Preferences, Keyboard Shortcuts and About.
7. **`Adw.PreferencesDialog`, not `Adw.PreferencesWindow`** (§9).
   libadwaita 1.6 deprecates the window (Cursed Knowledge), so the app needs
   libadwaita 1.5 or later, as Empirics does.
8. **The Keyboard Shortcuts dialog is an `Adw.Dialog`**, not
   `Gtk.ShortcutsWindow`, which GTK 4.18 deprecates (libadwaita's
   replacement needs 1.8).
9. **Ctrl+O opens a file, and Ctrl+Shift+O opens a folder** (§10 suggests
   Ctrl+O for opening a workspace). This is the convention of code editors
   (VS Code, Nova). Alt+1…9 switch folders, following the suite's
   view-switching convention.
10. **No PyYAML** (§4). The config is written with the suite's own YAML
    module (copied from Empirics), so nothing outside the GNOME runtime is
    needed.
11. **No business-data workspace** (§6). The app edits the user's own files,
    as they are. It keeps no index of its own on disk, and nothing in the
    folders it opens is written except by the user's saves and Replace All.
12. **`platform_utils`** (§11) holds the terminal's shell command instead of
    `open_with_*` helpers. Revealing a file uses `Gtk.FileLauncher` (the
    OpenURI portal in the Flatpak), as Empirics does.

## 4. Cursed Knowledge applied

From the [QDVC Cursed Knowledge document](https://github.com/qdvc-apps/qdvc-cursed-knowledge/):

- Every idle and timeout callback goes through `idle_once`/`timeout_once`,
  which always return False. Never pass a GTK method straight to
  `GLib.idle_add` (`grab_focus` returns True and spins a core).
- The explorer updates its `Gio.ListStore`s with minimal splices that keep
  existing items, so folders stay expanded. It never rebuilds them.
- No `Adw.SpinRow` with a live handler: Preferences uses a plain
  `Gtk.SpinButton`, connected after its value is set.
- The window is never centred by the app (Wayland ignores it).
- `atomic_write` keeps the file's mode (`tempfile.mkstemp` creates files
  0600).
- The runtime's tools differ from the SDK's. The terminal's host shell
  depends only on `flatpak-spawn`, which the runtime has. Test the installed
  app, not just `flatpak-builder --run`.

Found while building this app (reports in `../../cursed-knowledge-reports/`
when filed):

- A GtkSourceView buffer hides the file's final newline and adds one on save
  unless `implicit-trailing-newline` is turned off. It is off here.
- `gtk_source_file_set_location()` forgets the recorded modification time,
  so `is_externally_modified()` never fires after a rename. `Document`
  compares the file's mtime itself.
- `GtkSource.FileLoader` fills the buffer with ordinary inserts. `changed`
  fires during an asynchronous load and the buffer counts as modified until
  it finishes. Also, a plain `connect("changed")` handler runs before
  GtkTextBuffer sets its modified flag; use `connect_after`.
- An enabled application accelerator takes its key from a focused VTE
  terminal. The app removes the accelerators while a terminal has the focus.
- The hicolor theme has no `symbolic/actions` folder: put symbolic action
  icons in `scalable/actions`.
- VTE 0.84 needs C++23's `std::out_ptr` (GCC 14 or later). It also downloads
  meson subprojects, which a Flatpak build can't, so they are sources in the
  manifest.
- Python's `str.splitlines()` also splits on form feeds and other
  characters GTK doesn't count as line breaks. Find in Files uses
  `search.split_lines`.
- Headless screenshots show symbolic SVG icons as "missing" when
  gdk-pixbuf has no SVG loader (`librsvg2-common`), even though
  `IconTheme.has_icon()` is True.
- VTE built with `-Dgnutls=false` writes a red "WARNING: GnuTLS not enabled;
  data will be written to disk unencrypted!" into every terminal. The
  option is deprecated and defaults to true; leave it alone.
- A shell started on the host by `flatpak-spawn --host` gets the sandbox's
  terminal device, which has no name on the host (bubblewrap gives the
  sandbox its own devpts). `tty` then prints "ttyname error: No such device".
  The host shell runs inside `script`, which gives it a host terminal. Not
  every host has `script` (it was missing on the developer's own machine),
  so without it `HOST_RELAY` does the same in the host's `python3`. Raw mode
  must be set with `TCSANOW`: `TCSAFLUSH` throws away what was typed before
  the relay started. `HostRelayTests` drives it through a real terminal.
- The GNOME Platform runtime has no git. Inside the sandbox,
  `XDG_CONFIG_HOME` is the app's own folder, so git would miss
  `~/.config/git/config`; `GitRepo` points it back.
- `Gtk.ScrolledWindow.set_min_content_width()` does nothing while the
  horizontal policy is NEVER: size popovers with `set_size_request()`.
- A `Gtk.TextView` gives widgets at child anchors their minimum width; a
  wrapping label's minimum is a character, and its height at that width is
  huge.
- A text tag's `paragraph-background` also paints the paragraph's pixels
  above and below.
- Wrapping a selection needs a key controller in the capture phase:
  GtkTextView replaces the selection with the typed character in its own
  key handling (through its input method), before a bubble-phase handler
  runs. Checked with real key events (xdotool) under Xvfb.

## 5. Testing

```sh
python3 -m unittest discover -s tests            # core tests; the window test needs GTK 4 and a display
xvfb-run -a python3 -m unittest discover -s tests
xvfb-run -a python3 tools/snapshot.py /tmp/shots [--dark] [--standard]
```

The window test (`test_gtk4_smoke.WindowTests`) runs the real app in a
subprocess. It opens two folders, saves a CRLF file and one without a
final newline, and checks preview tabs, indentation detection, the split,
the comment command, Find in Files and Replace All (one file open, one
not), the Quick Open index against `.gitignore`, the explorer, renames and
external changes. In a real repository it then commits through Source
Control (with "stage everything?" answered yes), opens a Markdown preview
to the side, reads the outline, validates an AI assistance log against the
history, inserts a commit line, and pastes clarifying questions (and
undoes it in one step). It checks that the side preview follows the active
Markdown editor and that scrolling either the preview or the editor moves
the other, that the explorer selects the active tab's file, that typing
`*` and `(` over a selection wraps it (and `*` doesn't in Python), and that
New AI Assistance Log names the first and second logs of a day. Finally it
restores the session in a second app.
`scripts/build-app.sh` runs the same tests with the host's `python3`, where
the window test skips itself unless GTK 4 and a display are there.

Before shipping, also run `python3 -m pyflakes qdvc tests tools
qdvc_codezeug.py`. It catches the names-used-but-not-imported class of
mistake that Cursed Knowledge records under "Edits that land in the wrong
place".
