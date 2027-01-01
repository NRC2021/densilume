"""The workspaces of the main window, in switcher order (issue #257).

ADR-0012 D1 puts today's eight panes into four workspaces and a Jobs
drawer. :data:`WORKSPACES` lists them; its order is the switcher's order
and sets Ctrl+1 to Ctrl+4 (D10).

Each :class:`WorkspaceSpec` has:

- ``id``: ``capture``, ``library``, ``develop`` or ``export``;
- ``title``: its name in the switcher (the label map's New labels);
- ``icon_name``: a ``*-symbolic`` icon from the Adwaita theme (#56);
- ``place_name``: how "see …" texts name it (its title);
- ``views``: the panes it hosts, as ``(pane id, view title)`` in order.
  The pane ids are the window's own (``window.py`` builds the panes);
  the view titles are River's (R2, 2026-12-30): today's names, and
  ``Browse`` for the Library pane.

D2 says the new window first hosts today's panes unchanged, so in #257
every workspace is a ``LegacyWorkspace`` (``workspace.py``) built from
its spec. A later issue that rebuilds a workspace (#261 Capture, #264
Library, #265 Develop, #268 Export) replaces its entry here, and the rest
of the shell does not change.

:data:`JOBS_PANE` is the pane the Jobs drawer hosts (today's Queue).

No GTK here: the shortcut table and headless tests read it.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

from collections import namedtuple

WorkspaceSpec = namedtuple(
    "WorkspaceSpec", ("id", "title", "icon_name", "place_name", "views")
)

WORKSPACES = (
    WorkspaceSpec(
        "capture", "Capture", "scanner-symbolic", "Capture",
        (("scan", "Scan"), ("calibration", "Calibration")),
    ),
    WorkspaceSpec(
        "library", "Library", "folder-pictures-symbolic", "Library",
        (("library", "Browse"), ("compare", "Compare")),
    ),
    WorkspaceSpec(
        "develop", "Develop", "document-edit-symbolic", "Develop",
        (("edit", "Edit"), ("convert", "Convert")),
    ),
    WorkspaceSpec(
        "export", "Export", "document-save-symbolic", "Export",
        (("export", "Export"),),
    ),
)

#: The pane the Jobs drawer hosts: today's Queue pane (D1).
JOBS_PANE = "queue"
#: The Jobs drawer's title and its place name (label map: Queue → Jobs).
JOBS_TITLE = "Jobs"

#: The workspace plain launch lands on (D-boot): Capture, on its first view.
START_WORKSPACE = "capture"


def workspace(workspace_id):
    """The spec with ``workspace_id`` (``KeyError`` when there is none)."""
    for spec in WORKSPACES:
        if spec.id == workspace_id:
            return spec
    raise KeyError(workspace_id)


def home_of_pane(pane_id):
    """``(workspace id, view id)`` of a pane, or ``("jobs", None)`` for Queue."""
    if pane_id == JOBS_PANE:
        return ("jobs", None)
    for spec in WORKSPACES:
        for view_id, _title in spec.views:
            if view_id == pane_id:
                return (spec.id, view_id)
    raise KeyError(pane_id)
