"""The shortcuts dialog (F1 or Ctrl+?), built from the one table (issue #257).

``studio.ui.shell.shortcuts`` is the one place the keys are written:
the window binds them from it, and this dialog lists them from it, so
the dialog can never list a key that does nothing or miss one that does
something (ADR-0012 D10).

:func:`present` shows an ``Adw.ShortcutsDialog`` (libadwaita 1.8) inside
the window, as every dialog of the app is (River: no separate windows).
Where libadwaita is older than 1.8 (CI's runner image may be), it shows
the same lines in ``kit.show_message`` instead (Luz, 2027-01-01).

Each section of the table is one section of the dialog, in the table's
order. An entry with keys shows them as GTK draws accelerators; a mouse
gesture (Ctrl+click) has no accelerator, so its words go in the item's
subtitle.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw  # noqa: E402

from .. import kit  # noqa: E402
from . import shortcuts  # noqa: E402


def available():
    """True when libadwaita has ``Adw.ShortcutsDialog`` (1.8 and later)."""
    return hasattr(Adw, "ShortcutsDialog")


def build_sections():
    """``[Adw.ShortcutsSection]``: one per table section, in order, every entry once."""
    sections = []
    for title in shortcuts.SECTIONS:
        entries = [entry for entry in shortcuts.listed() if entry.section == title]
        if not entries:
            continue
        section = Adw.ShortcutsSection.new(title)
        for entry in entries:
            item = Adw.ShortcutsItem.new(entry.help, " ".join(entry.keys))
            if not entry.keys:
                item.set_subtitle(entry.label)
            section.add(item)
        sections.append(section)
    return sections


def build_dialog():
    """The ``Adw.ShortcutsDialog`` of every listed key."""
    dialog = Adw.ShortcutsDialog()
    for section in build_sections():
        dialog.add(section)
    return dialog


def present(parent):
    """Show the shortcut list over ``parent``; returns the dialog shown."""
    if not available():
        return kit.show_message(parent, shortcuts.HEADING, shortcuts.help_text())
    dialog = build_dialog()
    dialog.present(parent)
    return dialog
