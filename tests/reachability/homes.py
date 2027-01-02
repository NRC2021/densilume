"""Where each legacy pane lives now, and how to show it (issue #257).

``legacy_controls.json`` records every control by its **legacy home**:
the pane class it lived in before #257 (``ScanPage`` … ``EditPage``),
``PreviewWindow``, or ``StudioWindow`` for the old window's own
controls. :data:`HOMES` maps each legacy home to its current container:

- ``Home("workspace", id, view)``: a view of a workspace (ADR-0012 D1:
  ``ScanPage`` is Capture › Scan);
- ``Home("jobs", None, None)``: the Jobs drawer (today's Queue pane);
- ``Home("window", None, None)``: still its own window (the Preview
  window, until #261 brings it into Capture);
- ``Home("shell", None, None)``: the main window's own controls.

:func:`show` shows a home the way a person would reach it, through the
window's public actions only: ``win.workspace-N`` and the workspace's
view switch, or the Jobs drawer. It never reads a private ``_stack``
(S2). A later issue that moves a pane edits its row here (#261 Capture,
#263 Calibration, #264 Library, #265 Develop, #266 Convert, #267 Jobs,
#268 Export).

:data:`NAMED_SINCE` lists legacy controls that had no accessible name in
the census and were given one later, with the issue that named them;
the S5 test finds them under their new name.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

from collections import namedtuple

Home = namedtuple("Home", ("kind", "workspace", "view"))

HOMES = {
    "ScanPage": Home("workspace", "capture", "scan"),
    "CalibrationPage": Home("workspace", "capture", "calibration"),
    "LibraryPage": Home("workspace", "library", "library"),
    "ComparePage": Home("workspace", "library", "compare"),
    "EditPage": Home("workspace", "develop", "edit"),
    "ConvertPage": Home("workspace", "develop", "convert"),
    "ExportPage": Home("workspace", "export", "export"),
    "QueuePage": Home("jobs", None, None),
    "PreviewWindow": Home("window", None, None),
    "StudioWindow": Home("shell", None, None),
}

#: ``(home, role, occurrence among the unnamed) -> (name, issue)``.
NAMED_SINCE = {
    # The header's menu button had only a tooltip ("Main menu").
    ("StudioWindow", "button", 2): ("Menu", 257),
}


def show(window, legacy_home):
    """Show ``legacy_home``'s current container in ``window`` (see the module doc)."""
    from studio.ui.shell import registry

    home = HOMES[legacy_home]
    if home.kind == "workspace":
        ids = [spec.id for spec in registry.WORKSPACES]
        window.activate_action(f"win.workspace-{ids.index(home.workspace) + 1}", None)
        window.get_workspace(home.workspace).show_view(home.view)
        window.close_jobs()
    elif home.kind == "jobs":
        window.open_jobs()
