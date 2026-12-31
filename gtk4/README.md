# QDVC Codezeug for GNOME

A compact code editor built with GTK 4, libadwaita, GtkSourceView 5 and
VTE, packaged as a Flatpak for local use.

![A folder with the explorer, editor and terminal](docs/screenshots/terminal.png)

## What it does

- **Several folders at once.** Each open folder is a workspace with its own
  explorer, editor tabs, search and terminals. Workspace tabs in the title
  bar switch between them (Alt+1…9, Ctrl+Alt+Page Up/Down); `+` opens
  another folder (Ctrl+Shift+O). Files opened without a folder get a
  workspace of their own.
- **Explorer.** A lazy tree that follows changes on disk, and selects the
  active tab's file (opening its folders) as you switch tabs. Single-click
  opens a file in a *preview* tab (italic), which the next single-click
  replaces. Editing a file, double-clicking it or double-clicking its tab
  keeps it open. Right-click for New File/Folder, Rename (F2), Move to Trash
  (Delete), Copy Path, Reveal in Files, Open in Terminal and Find in Folder.
- **Editor.** GtkSourceView with syntax highlighting for about 150
  languages, line numbers, a minimap, bracket matching, auto-indent and
  indentation detected from the file. Toggle comments (Ctrl+/,
  Ctrl+Shift+A), duplicate, move, delete, join and sort lines, change case,
  trim whitespace, and zoom (Ctrl++/−/0). Encoding and line endings are
  detected and kept, and so is a missing final newline (unless Preferences
  asks for one). An unmodified file that changes on disk is reloaded
  quietly; a modified one asks whether to reload. Typing a bracket or quote
  over a selection wraps it, and so do `*`, `_`, `` ` `` and `~` in
  Markdown, keeping it selected: select a word and type `*` twice to make it
  bold (Preferences › Editor › Wrap Selections).
- **Tabs and split editors.** VS Code-style tabs: a dot marks unsaved
  changes, middle-click closes, and you can drag to reorder or onto another
  group. Ctrl+\\ splits the editor to the right, and Ctrl+1/2/3 focus the
  groups.
- **Find.** Ctrl+F/Ctrl+H open a find and replace bar in the editor (match
  case, whole word, regular expressions). Find in Files (Ctrl+Shift+F)
  searches the folder on a background thread, honouring `.gitignore` and the
  exclude patterns in Preferences. Replace All changes open files in their
  editors (undoable, left unsaved) and other files on disk, keeping their
  line endings.
- **Quick Open and the Command Palette.** Ctrl+P finds files by fuzzy name
  (`name:42` jumps to a line), Ctrl+Shift+P or F1 runs any command, and
  Ctrl+G goes to a line.
- **Terminal.** Ctrl+\` toggles a terminal panel in the folder, and
  Ctrl+Shift+\` adds another. In the Flatpak the shell runs on your computer
  (outside the sandbox) by default, so your own tools are there. It runs
  inside `script` (or, where the computer has no `script`, a small relay in
  its `python3`), so it has a terminal your computer can name and `tty`
  works. While a
  terminal has the focus, the app gives up its shortcuts so the shell gets
  Ctrl+W, Ctrl+L, Ctrl+P and the rest; only the panel, palette, Quick Open,
  folder and group switching shortcuts stay with the app.
- **Source Control** (the third activity-bar icon, Ctrl+Shift+G). The
  icon's badge counts changed files. The view groups them into Merge Changes,
  Staged Changes and Changes. Stage, unstage or discard each file or
  everything, click a file to see its diff, and write a message and commit
  (Ctrl+Enter), or amend the last commit. If nothing is staged, Commit offers
  to stage everything first, as VS Code does. The explorer colours changed
  files, and the status bar shows the branch. The app never fetches, pulls
  or pushes: it can't reach the network, and the git it bundles has no
  network support.
- **Markdown preview** (Ctrl+Shift+V, or the preview button in the tab
  strip). It opens in a second column by default, as VS Code's "Open
  Preview to the Side" does, and updates as you type. Scrolling the editor
  scrolls the preview and the other way round. Switching to another
  Markdown file's tab shows that file in the preview. It shows headings,
  lists, task lists, quotes, code, tables, rules and local images, without
  a web view, and fetches nothing. Links open files, jump to headings or
  open in your browser. Double-click the preview to move the editor there.
  Its font and line spacing are in Preferences › Markdown.
- **Secondary side bar** on the right (Ctrl+Alt+B, or the title-bar button).
  The **Outline** of the active file is on top: Python, Markdown headings,
  and common declarations in JavaScript/TypeScript, Rust, Go, C/C++, Java,
  C#, CSS, Ruby, PHP, shell, Swift, Kotlin, Lua, YAML, TOML and JSON. It
  follows the cursor. **Git history** is below, for the active file or the
  whole repository. Click a commit to see its changes.
- **AI assistance logs.** In a folder that follows the
  [Vibecoding Recordkeeping Specification](https://github.com/blairwang-online/vibecoding-recordkeeping-specification)
  (an `ai-assistance-logs/`, `ai-assistance/`, `vibe-coding/` or
  `vibe-coding-logs/` folder), a log gets a bar above its editor. The bar
  checks the log against the specification and its commits against the
  Git history: file name, title, model line, turn numbering and titles,
  clarifying questions, the form and place of each "Committed as" record,
  whether each recorded commit exists, is on the branch, carries the
  `[AI-assisted] [type]` title and a `Co-authored-by` trailer, follows the
  previous one, and whether an AI-assisted commit went unrecorded. Problems
  are listed (click one to go there) and underlined in the text. **Insert
  Commit Line** writes `_Committed as <hash>_` at the cursor's line, offering
  the commits no log records yet first. Commits in the Git history panel
  can be inserted from their right-click menu too. **Paste Questions**
  takes a clarifying-questions exchange copied from the AI tool (each
  question on a line with its answer below, the questions separated by
  blank lines) and writes it in the form the QDVC logs use: each question in
  bold with a line break after it, under a numbered "Clarifying questions"
  heading after the turn the cursor is in (renumbering the turns after it).
  **New AI Assistance Log…** (main menu or Command Palette) asks which tool
  the session is with, and the model, and starts today's log for it:
  `2026-12-31-claude.md` titled `# 2026-12-31 Conversation with Claude`, or
  `-1`, `-2`… for another session that day.
- **Status bar.** Branch and changes, cursor position, indentation (click to
  change), encoding, line endings (click to change) and language (click to
  change).
- **Compact or Standard density** (Preferences › General, or the Command
  Palette's "Toggle Compact Layout"). The activity bar's icons are 32px in
  both. Light, dark or follow the system;
  syntax themes for each. The editor's **line height** is a setting
  (Preferences › Editor › Line Height: a percentage of the font size, or 0
  for the font's own spacing).
- **Session.** The folders, files, splits and expanded explorer folders
  that were open come back at the next start (Preferences › General).

![Source Control with a staged file, changes, and a diff](docs/screenshots/source-control.png)

![A Markdown preview to the side, with the Outline and Git history on the right](docs/screenshots/markdown-preview.png)

![An AI assistance log with its bar: a typo found, and the commit line to insert](docs/screenshots/ai-log.png)

![Clarifying questions pasted into a log, under a numbered heading, with the preview following the log](docs/screenshots/ai-log-clarifying.png)

![Starting today's AI assistance log: the tool, the model, and the file it will create](docs/screenshots/new-ai-log.png)

![Compact and Standard densities side by side](docs/screenshots/density-comparison.png)

## Requirements

- Flatpak and flatpak-builder (`sudo apt install flatpak flatpak-builder`,
  `sudo dnf install flatpak flatpak-builder`).
- The GNOME 50 runtime and SDK from Flathub, installed once:

```sh
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user flathub org.gnome.Platform//50 org.gnome.Sdk//50
```

The runtime brings Python, PyGObject, GTK 4, libadwaita and GtkSourceView 5.
It has neither git nor VTE (the terminal widget), so the manifest builds
both from their git repositories, pinned by tag and commit: git without
network support, and VTE with three libraries it needs at build time. The
first build fetches and compiles them (several minutes), and
flatpak-builder keeps them for later builds.

## Build and install

From the `gtk4/` folder:

```sh
scripts/build-app.sh --install   # check, test, build the Flatpak and install it for your user
scripts/build-app.sh --run       # build and start it
scripts/build-app.sh --bundle    # also write build/qdvc-codezeug.flatpak
scripts/build-app.sh --uninstall # remove it (your folders are untouched)
scripts/build-app.sh --no-tests  # skip the unit tests
```

The app then appears in Activities and can be pinned to the Dock.
`flatpak run qdvc.codezeug.gtk4app ~/src/a ~/src/b file.txt` starts it from a
terminal with folders and files. Run the install again after pulling or
editing the code. A running copy is asked to quit first. If it has unsaved
changes, it stays open, nothing is lost, and the new version starts next
time.

**Permissions** (Flatseal, or `flatpak info --show-permissions
qdvc.codezeug.gtk4app`):

- Your home folder (`--filesystem=home`), for the folders you edit. Widen
  this in Flatseal for code outside your home folder.
- No network for the app itself.
- `--talk-name=org.freedesktop.Flatpak`, so the terminal can start your
  login shell on the host with `flatpak-spawn --host` (and, if you choose
  it in Preferences › Git, so Source Control can use the host's git, for
  commit signing or hooks that need your own tools). This lets the app run
  commands outside the sandbox. Remove it in Flatseal and choose
  Preferences › Terminal › "In the Flatpak Sandbox" if you don't want that;
  the sandbox has only the GNOME runtime's tools.
- Wayland or X11 and the GPU, as for any GTK app.

**Developing** without the Flatpak needs the distribution's GTK 4,
libadwaita 1.5 or later, GtkSourceView 5, git and, for the terminal, VTE
for GTK 4 (`python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gtksource-5
gir1.2-vte-3.91 git` on Debian and Ubuntu 24.04):

```sh
python3 qdvc_codezeug.py [folder or file…]   # run from the checkout
python3 -m unittest discover -s tests        # the tests (add xvfb-run -a for the window test)
xvfb-run -a python3 tools/snapshot.py /tmp/shots   # screenshots of every view (--dark, --standard)
```

## Where things are stored

- Your code: only in your folders, written when you save (or by Replace
  All, for files not open in an editor).
- Preferences, recent folders, window size and the last session: in the
  Flatpak, `~/.var/app/qdvc.codezeug.gtk4app/config/qdvc-codezeug/config.yml`
  (`~/.config/qdvc-codezeug/config.yml` when run from a checkout).

## Keyboard shortcuts

All are listed in the app: main menu › Keyboard Shortcuts (Ctrl+?). The
main ones:

| Shortcut | Action |
| --- | --- |
| Ctrl+P | Go to File (Quick Open) |
| Ctrl+Shift+P, F1 | Show All Commands |
| Ctrl+G | Go to Line |
| Ctrl+N / Ctrl+O / Ctrl+Shift+O | New file / open file / open folder |
| Ctrl+S / Ctrl+Shift+S / Ctrl+Alt+S | Save / save as / save all |
| Ctrl+W / Ctrl+Shift+T | Close editor / reopen closed editor |
| Ctrl+Shift+W | Close folder |
| Ctrl+Page Down / Ctrl+Page Up (Ctrl+Tab) | Next / previous editor |
| Alt+1 … Alt+9, Ctrl+Alt+Page Down/Up | Switch folder |
| Ctrl+\\ ; Ctrl+1/2/3 | Split editor right; focus editor group |
| Ctrl+B / Ctrl+J / Ctrl+\` | Toggle side bar / panel / terminal |
| Ctrl+Alt+B | Toggle the secondary side bar (Outline and Git history) |
| Ctrl+Shift+G; Ctrl+Enter | Source Control; commit (in the message box) |
| Ctrl+Shift+V | Markdown: open preview to the side |
| Ctrl+Shift+E / Ctrl+Shift+F / Ctrl+Shift+H | Explorer / Find in Files / Replace in Files |
| Ctrl+F / Ctrl+H / F3 / Shift+F3 | Find / replace / next / previous |
| Ctrl+/ / Ctrl+Shift+A | Toggle line / block comment |
| Alt+Up / Alt+Down / Shift+Alt+Down | Move line up / down, duplicate line |
| Ctrl+Shift+K / Ctrl+L / Ctrl+] / Ctrl+[ | Delete line / select line / indent / outdent |
| Alt+Z | Toggle word wrap |
| Ctrl++ / Ctrl+− / Ctrl+0 | Zoom in / out / reset |
| F2 / Delete | Rename / move to trash (in the explorer) |
| Ctrl+Shift+C / Ctrl+Shift+V | Copy / paste (in the terminal) |
| Ctrl+, / Ctrl+? / Ctrl+Q | Preferences / keyboard shortcuts / quit |
