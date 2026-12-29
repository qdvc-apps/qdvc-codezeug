#!/usr/bin/env python3
"""QDVC Codezeug (GTK 4 / libadwaita): entry point.

Checks Python, GTK 4, libadwaita ≥ 1.5 and GtkSourceView 5 before loading
the front-end; VTE (for the terminal panel) is optional. Folders and files
may be given: qdvc-codezeug ~/src/project-a ~/src/project-b notes.txt
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    if sys.version_info < (3, 10):
        print("QDVC Codezeug needs Python 3.10 or later.", file=sys.stderr)
        return 1
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw
    except (ImportError, ValueError) as e:
        print(f"QDVC Codezeug needs GTK 4 and libadwaita for Python (PyGObject): {e}", file=sys.stderr)
        return 1
    if (Adw.get_major_version(), Adw.get_minor_version()) < (1, 5):
        print("QDVC Codezeug needs libadwaita 1.5 or later.", file=sys.stderr)
        return 1
    try:
        gi.require_version("GtkSource", "5")
        from gi.repository import GtkSource
    except (ImportError, ValueError):
        print("QDVC Codezeug needs GtkSourceView 5 for Python (gir1.2-gtksource-5).", file=sys.stderr)
        return 1
    try:
        gi.require_version("Vte", "3.91")
        from gi.repository import Vte
        del Vte
    except (ImportError, ValueError):
        print("QDVC Codezeug: VTE for GTK 4 (gir1.2-vte-3.91) is missing, so the terminal panel is off.",
              file=sys.stderr)
    GtkSource.init()
    from qdvc.gtk4.gtk4_app import main as run
    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
