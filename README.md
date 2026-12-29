# QDVC Codezeug

A compact code editor for GNOME. Open one or more folders, each in its own
workspace tab, and edit the plain-text code files in them with a file
explorer, tabbed editors with syntax highlighting, split editors, Quick
Open, a Command Palette, Find in Files with Replace, a terminal panel,
local Git source control (stage, commit, history; never fetch, pull or
push), a Markdown preview, an outline, and help with AI assistance logs
kept under the Vibecoding Recordkeeping Specification.
The layout follows Visual Studio Code; several folders at once follows
Panic Nova. It is a native app, not Electron.

It is also deliberately **dense**. Header bars, tree rows, tabs, buttons,
menus and the status bar are sized closer to VS Code, Nova or Xcode than to
the usual GNOME spacing, so far more code and far more of the tree fit on
the screen than in, say, GNOME Builder. A Standard (Adwaita) density is one
setting away for comparison.

![Two folders open, one in a split editor](gtk4/docs/screenshots/workspace-split.png)

| Edition | Folder | Built with | Install |
| --- | --- | --- | --- |
| GNOME and other Linux desktops | [`gtk4/`](gtk4/README.md) | Python, GTK 4, libadwaita, GtkSourceView 5 and VTE, as a Flatpak | `gtk4/scripts/build-app.sh --install` |

## Repository layout

```
gtk4/                       the GTK 4 / libadwaita edition: Python package, Flatpak manifest, docs, tests
cursed-knowledge-reports/   reports for the QDVC Cursed Knowledge document, from this project
ai-assistance-logs/         records of AI-assisted development sessions (when committed)
```

This project is part of the [QDVC apps](https://github.com/orgs/qdvc-apps/repositories)
and follows the [QDVC Python desktop applications specification](https://github.com/qdvc-apps/qdvc-python-gtk-app-specification/),
with the departures listed in [gtk4/docs/MAINTENANCE.md](gtk4/docs/MAINTENANCE.md).
