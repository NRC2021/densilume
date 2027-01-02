"""The keyboard shortcuts: one table that binds the keys and lists them (issue #257).

ADR-0012 D10 sets the keys of the redesigned window. This table is the
one place they are written: the main window binds the accelerators of
every :data:`BOUND` entry from it, and the shortcuts dialog (F1 or
Ctrl+?) lists every entry from it, so the dialog can never list a key
that does nothing or miss one that does something. Later issues add or
change entries here (#409 the undo help line, #265 ``\\`` in Develop,
#263 the Film base arrow keys), and the test that no key is bound twice
covers them all.

Each :class:`Shortcut` has:

- ``action``: the action it runs (``win.…`` or ``app.…``), or None for a
  key a widget handles itself;
- ``keys``: its GTK accelerators (``<primary>1``); a mouse gesture has
  none;
- ``help``: its line in the shortcuts dialog;
- ``section``: the dialog section it is listed under;
- ``window``: which window it works in: :data:`MAIN_WINDOW` (the main
  window and the app) or :data:`PREVIEW_WINDOW`;
- ``label``: how the keys are written for people ("Ctrl+1"), made from
  ``keys`` unless given (``Ctrl+click``).

Honest help lines: Ctrl+Z says "in Develop" until #409 makes undo work
in Capture too (Luz, 2027-01-01), and Escape says the run in progress
finishes. ``Ctrl+,`` is :data:`RESERVED` for Preferences, neither bound
nor listed until the issue that builds Preferences binds it. Shift with
the arrow keys (fine slider steps, #405) is not listed: nothing binds it
yet.

No GTK here: headless tests import the table.

Issue: https://github.com/NRC2021/densilume/issues/257

Run its tests from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_shortcuts -v
"""

from collections import namedtuple

from .registry import WORKSPACES

#: The main window and the app (Ctrl+Q): one set of keys.
MAIN_WINDOW = "main"
#: The Preview window, until #261 brings the preview into Capture.
PREVIEW_WINDOW = "preview"

#: The shortcuts dialog's heading.
HEADING = "Keyboard Shortcuts"

#: Dialog sections, in the order they are listed.
SECTION_WORKSPACES = "Workspaces"
SECTION_WORK = "Scanning and files"
SECTION_EDITING = "Editing"
SECTION_APP = "Window"
SECTION_PREVIEW = "Preview window"
SECTIONS = (SECTION_WORKSPACES, SECTION_WORK, SECTION_EDITING, SECTION_APP, SECTION_PREVIEW)

_KEY_NAMES = {
    "question": "?",
    "backslash": "\\",
    "comma": ",",
    "Escape": "Escape",
    "Delete": "Delete",
}
_MODIFIER_NAMES = (("<primary>", "Ctrl+"), ("<control>", "Ctrl+"), ("<shift>", "Shift+"), ("<alt>", "Alt+"))


def key_label(accelerator):
    """``<primary><shift>z`` as people write it: ``Ctrl+Shift+Z``."""
    rest = accelerator
    prefix = ""
    changed = True
    while changed:
        changed = False
        for token, name in _MODIFIER_NAMES:
            if rest.lower().startswith(token):
                prefix += name
                rest = rest[len(token):]
                changed = True
    key = _KEY_NAMES.get(rest, rest.upper() if len(rest) == 1 else rest)
    return prefix + key


def normalise(accelerator):
    """``accelerator`` as a comparable key: (modifiers, key), case-folded."""
    rest = accelerator
    modifiers = set()
    changed = True
    while changed:
        changed = False
        for token, _name in _MODIFIER_NAMES:
            if rest.lower().startswith(token):
                modifiers.add("ctrl" if token in ("<primary>", "<control>") else token.strip("<>"))
                rest = rest[len(token):]
                changed = True
    return (frozenset(modifiers), rest.lower())


_Shortcut = namedtuple("Shortcut", ("action", "keys", "help", "section", "window", "label"))


class Shortcut(_Shortcut):
    """One entry of the table (see the module doc)."""

    __slots__ = ()

    def __new__(cls, action, keys, help, section, window=MAIN_WINDOW, label=None):
        keys = tuple(keys)
        if label is None:
            label = " or ".join(key_label(key) for key in keys)
        return super().__new__(cls, action, keys, help, section, window, label)

    @property
    def bound(self):
        """True when the window binds its keys to ``action`` (an accelerator)."""
        return self.action is not None and bool(self.keys)


#: The workspaces, in switcher order: Ctrl+1 to Ctrl+4 (D10).
WORKSPACE_TITLES = tuple(spec.title for spec in WORKSPACES)

SHORTCUTS = (
    *(
        Shortcut(
            f"win.workspace-{position}",
            [f"<primary>{position}"],
            f"Switch to {title}",
            SECTION_WORKSPACES,
        )
        for position, title in enumerate(WORKSPACE_TITLES, start=1)
    ),
    Shortcut("win.jobs", ["<primary>j"], "Show or hide Jobs", SECTION_WORKSPACES),
    Shortcut("win.open-file", ["<primary>o"], "Open files in Develop", SECTION_WORK),
    Shortcut("win.scan", ["<primary>s"], "Start a scan", SECTION_WORK),
    Shortcut("win.preview", ["<primary>p"], "Preview the scan", SECTION_WORK),
    Shortcut("win.export", ["<primary>e"], "Export the archive", SECTION_WORK),
    Shortcut(
        "win.cancel",
        ["Escape"],
        "Cancel the running conversion or queue (stops before the next "
        "conversion; the one already running finishes)",
        SECTION_WORK,
    ),
    Shortcut(
        "win.undo",
        ["<primary>z"],
        "Undo the last settings change in Develop",
        SECTION_EDITING,
    ),
    Shortcut(
        "win.redo",
        ["<primary><shift>z"],
        "Redo the settings change you undid in Develop",
        SECTION_EDITING,
    ),
    Shortcut(
        None,
        [],
        "Set the clone source for the Retouch brush in Develop",
        SECTION_EDITING,
        label="Ctrl+click",
    ),
    Shortcut("win.help", ["F1", "<primary>question"], "Show this shortcut list", SECTION_APP),
    Shortcut("win.close", ["<primary>w"], "Close the window", SECTION_APP),
    Shortcut("app.quit", ["<primary>q"], "Quit", SECTION_APP),
    Shortcut(
        None,
        ["backslash"],
        "Flip between Before and After (from Split, go to Before)",
        SECTION_PREVIEW,
        window=PREVIEW_WINDOW,
    ),
    Shortcut(
        None,
        ["Delete"],
        "Remove the selected exposure box",
        SECTION_PREVIEW,
        window=PREVIEW_WINDOW,
    ),
    Shortcut(
        None,
        ["Escape"],
        "Stop the running scan session (the scan in progress finishes)",
        SECTION_PREVIEW,
        window=PREVIEW_WINDOW,
    ),
    Shortcut(
        None,
        ["<primary>w"],
        "Close the Preview window",
        SECTION_PREVIEW,
        window=PREVIEW_WINDOW,
    ),
)

#: The keys the window binds to an action.
BOUND = tuple(shortcut for shortcut in SHORTCUTS if shortcut.bound)

#: Keys kept free for a later issue: neither bound nor listed.
RESERVED = {"<primary>comma": "Preferences (bound by the issue that builds Preferences)"}

#: The Preview window's own close key (Luz, 2027-01-01: the Preview window
#: has no ``win.`` actions, so it binds Ctrl+W itself until #261).
PREVIEW_CLOSE_KEY = "<primary>w"

def accels_for_actions():
    """``{action: [accelerators]}`` for every bound entry (the window binds these)."""
    return {shortcut.action: list(shortcut.keys) for shortcut in BOUND}


def listed(window=None):
    """The entries the dialog lists (of ``window``, when given), in section order."""
    entries = [s for s in SHORTCUTS if window is None or s.window == window]
    return sorted(entries, key=lambda s: SECTIONS.index(s.section))


def help_lines(window=None):
    """``Ctrl+1 — Switch to Capture``, one line per listed entry."""
    return [f"{shortcut.label} — {shortcut.help}" for shortcut in listed(window)]


def help_text():
    """Every line of the shortcut list, as one plain text."""
    return "\n".join(help_lines())
