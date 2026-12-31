# QDVC Codezeug for GNOME — Design Notes

The layout follows Visual Studio Code and the several-folders-at-once
model follows Panic Nova, built from GTK 4 and libadwaita widgets but with
the spacing of those editors rather than of GNOME's own apps. This note
covers the window, the density, and how the parts fit together.

## Window

Top to bottom:

- **Title bar.** A `Gtk.WindowHandle` laid out by hand, holding the window
  controls, Go to File, the **workspace tabs** (one per open folder, with a
  close button; middle-click closes, right-click for more), `+` (Open
  Folder), the active file's name, toggles for the side bar and panel, and
  the primary menu. It isn't an `Adw.HeaderBar` because a header bar keeps
  its title area centred, which squeezed the tabs into the middle of the bar.
- **Activity bar** (left edge, 32px icons): Explorer, Search and Source
  Control, which switch the side bar (clicking the active one hides it),
  Terminal, and a Manage menu.
- **The active workspace**: the side bar (Explorer or Search) beside the
  editor area, with the terminal panel below the editor area, all in
  `Gtk.Paned`s whose sizes are remembered.
- **Status bar**: the folder on the left; on the right, cursor position,
  indentation, encoding, line endings and language (menus where they can be
  changed).
- **Welcome page** when no folder is open: Start, Help and Recent.

Quick Open, the Command Palette and Go to Line are one floating box at the
top of the content (`Gtk.Overlay`). What it does depends on the first
character typed: nothing for files, `>` for commands, `:` for a line. The
find bar floats at the top right of each editor, as in VS Code. Messages are
toasts, and questions are `Adw.AlertDialog`s. Preferences is an
`Adw.PreferencesDialog`, applied as you change it.

## Density

Two stylesheets size the same widgets (`gtk4_util.py`). **Compact** is the
default. It changes only sizes, never colours, and its selectors were read
from libadwaita 1.5's own stylesheet:

| Element | Compact | Standard (Adwaita) |
| --- | --- | --- |
| Title bar | 34 px | 46 px |
| Buttons | 26 px (3 px padding) | 34 px |
| Entries | 26 px | 34 px |
| Explorer and result rows | 21 px | 30 px |
| Editor tabs | 30 px | 38 px |
| Menu items | 24 px | 32 px |
| Preference rows | 36 px | 50 px |
| Status bar | 22 px | 22 px |

The tree, tabs and side bar text are 0.92 em of the system font and the
status bar 0.85 em, so accessibility font settings still scale everything.
The editor font is its own setting (monospace, zoomable).

## Workspaces, documents and views

- `WorkspaceView` (one per folder) owns its explorer, search panel, editor
  area, terminal panel and **documents** (`Document`, one per open file).
  A document is a GtkSourceView buffer and its file. It is loaded and saved
  with GtkSourceView's FileLoader and FileSaver, so encodings and line
  endings are kept.
- The editor area is a row of **editor groups** in nested horizontal
  `Gtk.Paned`s. Each group has its own tab strip and a stack of
  **editor views**. Splitting shows the same document in a second view (one
  buffer, two views). The two views share the cursor, which is how GTK's
  text views work, but each keeps its own scroll position.
- The custom tab strip (not `Adw.TabBar`, whose tabs are centred and browser
  shaped) supports preview tabs, a modified dot, middle-click, a context
  menu and drag and drop between groups.

## Search and the file index

Find in Files and Quick Open's file list walk the folder on worker threads,
in pure Python (`qdvc/search.py`, `qdvc/fileindex.py`). They read
`.gitignore` files by the gitignore manual's rules (`qdvc/ignore.py`) and
honour the exclude patterns in Preferences. Results reach the main loop
through a queue that a short timer drains. Matching for Quick Open and the
palette is a fuzzy subsequence match that prefers word starts and file
names (`qdvc/fuzzy.py`).

## Source Control and Git history

Source Control is the side bar's third view. A per-workspace `GitRepo`
(`gtk4_git.py`) finds the repository (the folder may be inside one), runs
git on worker threads, and keeps the status from `git status
--porcelain=v2 -z`, refreshed a moment after a save, a change the
explorer's folder monitors see, a write to `.git`, or the window getting
the focus. Status runs with `GIT_OPTIONAL_LOCKS=0`, so it never writes the
index and can't trigger itself. Every git command is built by
`qdvc/gitcore.py`, which allows only local subcommands. The explorer
decorates changed files and the folders holding them by updating the bound
row widgets directly; the tree model is never touched for this. Diffs and
commits open as read-only `DiffView` tabs.

In the Flatpak, git is the bundled copy, built without network support.
`XDG_CONFIG_HOME` is pointed back at the host's `~/.config` for it, so
`~/.config/git/config` is read. Preferences can switch to the host's git
(through `flatpak-spawn --host`) for signing and hooks.

## Markdown preview

`qdvc/markdown.py` parses Markdown (CommonMark's constructs plus GitHub's
tables, task lists, strikethrough and bare URLs) into blocks and inlines.
`gtk4_mdpreview.py` renders them into a read-only `Gtk.TextView` with tags:
headings, lists with hanging indents, quotes, code blocks and the rule as
paragraph backgrounds. Tables are `Gtk.Grid`s and local images are
`Gtk.Picture`s, both embedded at child anchors. Each block records its
source line as a mark, which drives scroll sync (both ways, interpolated
between blocks) and double-click to source. The side the user last
scrolled, clicked or typed in leads, and the preview ignores the scroll
changes it makes itself, so the two can't chase each other when either
view re-measures its lines. The preview opens in the group to the right of
the editor, creating it if needed, and follows the active Markdown editor
in another group (`MarkdownPreview.show_doc`). Its font and line height are
CSS on its text view, as the editor's are. It's a
`TabContent` like the editor and the diff view, so the tab strip,
preview-tab replacement and drag and drop treat all three alike.

## Secondary side bar

To the right of the editor area (the terminal panel stays under the
editors only): the Outline (`qdvc/outline.py`: Python's `ast`, Markdown
headings, and line patterns nested by indentation for other languages)
above, and Git history below, in a `Gtk.Paned`. Both follow the active tab.

## AI assistance logs

`qdvc/recordkeeping.py` detects chat-log folders and logs, parses a log
(ignoring headings in code fences), and checks it. The checks come from the
specification's text: its MUSTs are errors and its recommendations
warnings. Variations seen in the specification's own logs are tolerated (a
"Clarifying questions" turn, with questions marked "Q:"/"A:" or in bold
with the answer on the next line, the form the specification is moving
to). Commit checks take the history from `git log`, and resolve the
recorded hashes in one `git cat-file --batch-check`. `LogBar`
(`gtk4_recordkeeping.py`) shows the result above the log's editor and
underlines the lines concerned. Pasting clarifying questions and starting a
log are planned in the pure layer (`plan_clarifying` returns line edits,
bottom to top; `new_log_name` and `new_log_text`), and the bar applies the
edits as one undoable step.

## Terminal

VTE terminals, started in the workspace folder. In the Flatpak the shell
runs on the host through `flatpak-spawn --host` unless Preferences says
otherwise. The terminal device VTE opens belongs to the sandbox's own
devpts, which the host can't name, so the host shell runs inside `script`,
or `platform_utils.HOST_RELAY` (the same relay in the host's `python3`)
where there's no `script`, to get a host terminal. While a terminal has the focus, the window removes the
accelerators of every command except a short list (panel, palette, Quick
Open, Find in Files, folder and group switching, zoom). An enabled
application accelerator takes its key even from a focused VTE terminal;
this was measured with GTK 4.14 and VTE 0.76. Ctrl+Shift+C and Ctrl+Shift+V
copy and paste.

## Shortcuts and commands

One table in the pure layer (`qdvc/ui_prefs.py`) lists every command with
its title, section and accelerators. The window's `win.*` actions, the
accelerators, the Keyboard Shortcuts dialog and the Command Palette are all
built from it. The editing shortcuts that lists and entries also use
(Alt+Up, Ctrl+], Ctrl+L…) act only while an editor has the focus. The
palette runs any command that has something to act on.
