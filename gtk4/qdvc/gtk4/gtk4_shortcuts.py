"""The Keyboard Shortcuts dialog, built from ui_prefs.SHORTCUTS (spec §10).
A compact two-column list in an Adw.Dialog rather than Gtk.ShortcutsWindow,
which GTK 4.18 deprecates (libadwaita's replacement needs 1.8)."""

from __future__ import annotations

from gi.repository import Adw, Gtk

from .. import ui_prefs as U
from .gtk4_util import label, vbox


def shortcuts(win) -> None:
    body = vbox(2, "cz-shortcuts")
    body.set_margin_start(18)
    body.set_margin_end(18)
    body.set_margin_bottom(18)
    search = Gtk.SearchEntry(placeholder_text="Search shortcuts")
    search.set_margin_bottom(4)
    body.append(search)
    sections: dict[str, list] = {}
    seen = set()
    for section, title, _action, accels in U.SHORTCUTS:
        key = (title, tuple(accels))
        if key in seen:
            continue
        seen.add(key)
        sections.setdefault(section, []).append((title, accels))
    rows = []
    for section, items in sections.items():
        head = label(section.upper(), "cz-shortcut-section")
        body.append(head)
        grid = Gtk.Grid(column_spacing=24, row_spacing=2)
        for i, (title, accels) in enumerate(items):
            t = label(title, hexpand=True)
            s = Gtk.ShortcutLabel(accelerator=" ".join(accels[:2]), halign=Gtk.Align.END)
            grid.attach(t, 0, i, 1, 1)
            grid.attach(s, 1, i, 1, 1)
            rows.append((title.casefold(), t, s, head))
        body.append(grid)

    def filt(*_a):
        q = search.get_text().casefold()
        visible_heads = set()
        for text, t, s, head in rows:
            on = q in text
            t.set_visible(on)
            s.set_visible(on)
            if on:
                visible_heads.add(head)
        for _text, _t, _s, head in rows:
            head.set_visible(head in visible_heads)
    search.connect("search-changed", filt)

    sw = Gtk.ScrolledWindow(child=body, vexpand=True)
    sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    tv = Adw.ToolbarView()
    tv.add_top_bar(Adw.HeaderBar())
    tv.set_content(sw)
    dlg = Adw.Dialog(title="Keyboard Shortcuts", child=tv)
    dlg.set_content_width(560)
    dlg.set_content_height(640)
    dlg.present(win)
