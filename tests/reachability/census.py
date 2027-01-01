"""The census of every control in today's windows (issue #257).

#257 rebuilds the main window around four workspaces, and the panes
move into them. Its test "every legacy control can be reached"
(``tests/test_reachability.py``) needs a picture of every control
*before* the move. This module takes that picture, and
``legacy_controls.json`` beside it is the picture, taken once from
``main`` before the new shell and then frozen.

For each **control** (``gui_harness.is_control``: a button, toggle, check
box, menu button, expander, row, slider, number field, dropdown, switch
or entry) the census records:

- ``home``: the class of the pane it lives in (``ScanPage``, …,
  ``EditPage``), ``PreviewWindow`` for the Preview window, or
  ``StudioWindow`` for the window's own controls (the sidebar, the
  menu);
- ``role``: its accessible role's nick;
- ``name``: its accessible name (``gui_harness.accessible_name``), or
  null when it has none;
- ``words``: the words it shows (``gui_harness.shown_text``), or null;
- ``reachable``: whether it is reachable once its home pane is shown;
- ``occurrence``: 1 for the first control with that home, role and name,
  2 for the second, and so on.

**Internal parts are not controls.** The pieces GTK builds inside one
control are part of it, not controls of their own: the - and + buttons
and the text inside a number field or search entry (their role is
``none``), the range inside a scroll bar, the toggle button inside a
menu button or a dropdown, and the list popover of a dropdown or combo
row. The window's own minimise, maximise and close buttons are the
desktop's, not the app's, and are left out too. Everything else a person can use counts, including what is hidden
today: the other panes, the other Queue modes, Expert-only rows and
closed popovers.

**What the walk covers** is what ``tests/window_support.py`` builds: the
main window with every pane, the Preview window, and the widgets built
on first use (``window_support.build_on_first_use``). The scratch
folder's path, which is different in every run, is written as
``<scratch>`` in a name or in words.

Generate (once, on the shell before #257's swap) with::

    GTK_A11Y=none xvfb-run -a python3 -m tests.reachability.census --write

Issue: https://github.com/NRC2021/densilume/issues/257
"""

import json
import sys
import unittest
from pathlib import Path

from tests import gui_harness as harness

BASELINE_FILE = Path(__file__).resolve().parent / "legacy_controls.json"

#: The home of a control that is in no pane: the window's own controls
#: (a control in no home gets its root's class name).
SHELL_HOME = "StudioWindow"

#: Written in place of the scratch folder's path.
SCRATCH = "<scratch>"

#: The fields of one census entry, in the order they are written.
FIELDS = ("home", "role", "name", "words", "reachable", "occurrence")


def _gtk():
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    return Adw, Gtk


def is_internal_part(widget):
    """True for a piece GTK builds inside one control (see the module doc)."""
    adw, gtk = _gtk()
    if widget.get_accessible_role() == gtk.AccessibleRole.NONE:
        return True  # a number field's - and + buttons and its text
    parent = widget.get_parent()
    if isinstance(widget, gtk.ToggleButton) and isinstance(
        parent, (gtk.MenuButton, gtk.DropDown)
    ):
        return True  # the button a menu button or a dropdown draws itself with
    in_popover = False
    current = parent
    while current is not None and not isinstance(current, gtk.Window):
        if isinstance(current, (gtk.Scrollbar, gtk.WindowControls)):
            return True  # a scroll bar's range; the window's own buttons
        if isinstance(current, gtk.Popover):
            in_popover = True
        elif in_popover and isinstance(current, (gtk.DropDown, adw.ComboRow)):
            return True  # the list a dropdown or combo row opens
        current = current.get_parent()
    return False


def controls(root):
    """Every control under ``root``, in tree order, without internal parts."""
    return [
        widget
        for widget in harness.walk(root)
        if harness.is_control(widget) and not is_internal_part(widget)
    ]


def home_of(widget, homes):
    """The nearest ancestor of ``widget`` (or itself) that is one of ``homes``."""
    current = widget
    while current is not None:
        if isinstance(current, tuple(homes)):
            return current
        current = current.get_parent()
    return None


def _scrub(text, scratch):
    if text is None:
        return None
    for folder in scratch:
        text = text.replace(str(folder), SCRATCH)
    return text


def collect(roots, homes, show=None, scratch=()):
    """The census of ``roots``: one dict per control (see :data:`FIELDS`).

    ``homes`` are the classes a control's home can be; a control in none
    of them gets its root's class name (the shell). ``show(home)`` makes
    a home visible before its controls' reachability is read; without
    it, reachability is read as things are. Controls of the shell are
    read first, before any home is shown. ``scratch`` are paths written
    as ``<scratch>``.
    """
    entries = []
    for root in roots:
        grouped = {}  # id(home or root) -> (home, [widgets]), in tree order
        for widget in controls(root):
            home = home_of(widget, homes) or root
            grouped.setdefault(id(home), (home, []))[1].append(widget)
        ordered = sorted(grouped.values(), key=lambda pair: pair[0] is not root)
        for home, widgets in ordered:
            if show is not None and home is not root:
                show(home)
            home_name = type(home).__name__
            for widget in widgets:
                entries.append(
                    {
                        "home": home_name,
                        "role": widget.get_accessible_role().value_nick,
                        "name": _scrub(harness.accessible_name(widget), scratch),
                        "words": _scrub(harness.shown_text(widget), scratch),
                        "reachable": harness.is_reachable(widget),
                    }
                )
    seen = {}
    for entry in entries:
        key = (entry["home"], entry["role"], entry["name"])
        seen[key] = seen.get(key, 0) + 1
        entry["occurrence"] = seen[key]
    return entries


def unnamed_count(entries):
    """How many census entries have no accessible name."""
    return sum(1 for entry in entries if entry["name"] is None)


def live_census(test_case):
    """The census of the real windows, built as ``window_support`` builds them.

    ``test_case`` owns the clean-ups (the scratch folder, the stubs and
    the windows). Returns ``(entries, window, preview)``.
    """
    from tests import window_support

    tmp = window_support.isolate(test_case, prefix="pn-census-")
    window = window_support.build_window(test_case, tmp)
    preview = window_support.build_on_first_use(test_case, window, tmp)
    homes = window_support.home_classes()

    def show(home):
        if home.get_root() is window:
            window_support.show_home(window, type(home))

    entries = collect((window, preview), homes, show=show, scratch=(tmp,))
    return entries, window, preview


def load_baseline(path=BASELINE_FILE):
    """The frozen census: ``{"about": …, "source": …, "controls": [...]}``."""
    return json.loads(Path(path).read_text())


def dumps(entries, about, source):
    """The census as JSON, one control per line (easy to read in a diff)."""
    lines = [
        "{",
        f'  "about": {json.dumps(about, ensure_ascii=False)},',
        f'  "source": {json.dumps(source, ensure_ascii=False)},',
        '  "controls": [',
    ]
    rows = [
        "    " + json.dumps({field: entry[field] for field in FIELDS}, ensure_ascii=False)
        for entry in entries
    ]
    lines.append(",\n".join(rows))
    lines.extend(["  ]", "}"])
    return "\n".join(lines) + "\n"


ABOUT = (
    "Every control in the main window (all eight panes), the Preview window and the "
    "parts built on first use, taken once from main before #257's new shell and then "
    "frozen: the 'before' picture tests/test_reachability.py checks against (issue "
    "#257). Written by tests/reachability/census.py --write; never edit by hand."
)


def main(argv):
    if "--write" not in argv:
        print(__doc__)
        return 2
    source = next((arg.split("=", 1)[1] for arg in argv if arg.startswith("--source=")), "")
    case = unittest.TestCase()
    try:
        entries, _window, _preview = live_census(case)
    finally:
        case.doCleanups()
    BASELINE_FILE.write_text(dumps(entries, ABOUT, source))
    print(f"{len(entries)} controls, {unnamed_count(entries)} without a name -> {BASELINE_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
