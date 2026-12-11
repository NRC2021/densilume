"""Rows that show file names, paths and error text exactly as they are.

Issue #219. An ``Adw.ActionRow`` (like every ``Adw.PreferencesRow``)
reads its title and subtitle as Pango markup by default, so a name such
as "Rolls & Scans" or "Roll <3>.tif" fails to parse: the row shows a
blank line and GTK logs a markup warning. ``plain_row`` turns markup off
BEFORE any text is set, so the text is shown verbatim and nothing is
ever parsed. Use it for every row whose title or subtitle can hold a
file or folder name, a path, a user-chosen name or an error message.

Issue: https://github.com/NRC2021/densilume/issues/219
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw  # noqa: E402


def plain_row(title="", subtitle=None, **props):
    """A new ``Adw.ActionRow`` whose title and subtitle are plain text,
    never markup.

    ``props`` are any other construct properties of the row. Markup is
    switched off before the title and subtitle are set, so later
    ``set_title``/``set_subtitle`` calls are plain text too.
    """
    row = Adw.ActionRow(**props)
    row.set_use_markup(False)
    row.set_title("" if title is None else str(title))
    if subtitle is not None:
        row.set_subtitle(str(subtitle))
    return row
