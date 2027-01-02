"""The workspaces of the main window, in switcher order (issue #257).

ADR-0012 D1 puts today's eight panes into four workspaces and a Jobs
drawer. :data:`WORKSPACES` is an ordered tuple of workspace classes
(``workspace.Workspace``); its order is the switcher's order and sets
Ctrl+1 to Ctrl+4 (D10). The window makes one instance of each and calls
its ``build(ctx)`` for the widget it shows (the plan's Joins §1).

Each class declares its ``id`` (``capture``, ``library``, ``develop``,
``export``), ``title`` (its name in the switcher, the label map's New
labels), ``icon_name`` (a ``*-symbolic`` icon from the Adwaita theme,
#56) and ``place_name`` (how "see …" texts name it: its title).

D2 says the new window first hosts today's panes unchanged, so in #257
all four entries are ``workspace.LegacyWorkspace`` classes. Each lists
its ``views``, the panes it hosts as ``(pane id, view title)`` in order;
the view titles are River's (R2, 2026-12-30): today's names, and
``Browse`` for the Library pane. A later issue that rebuilds a workspace
(#261 Capture, #264 Library, #265 Develop, #268 Export) replaces its
entry here with its own ``Workspace`` class, and the rest of the shell
does not change.

:data:`JOBS_PANE` is the pane the Jobs drawer hosts (today's Queue).

No GTK here: the shortcut table and headless tests read it.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

from .workspace import LegacyWorkspace


class LegacyCapture(LegacyWorkspace):
    """Capture, hosting today's Scan and Calibration panes (#261 replaces it)."""

    id = "capture"
    title = "Capture"
    icon_name = "scanner-symbolic"
    place_name = "Capture"
    views = (("scan", "Scan"), ("calibration", "Calibration"))


class LegacyLibrary(LegacyWorkspace):
    """Library, hosting today's Library (``Browse``) and Compare panes (#264 replaces it)."""

    id = "library"
    title = "Library"
    icon_name = "folder-pictures-symbolic"
    place_name = "Library"
    views = (("library", "Browse"), ("compare", "Compare"))


class LegacyDevelop(LegacyWorkspace):
    """Develop, hosting today's Edit and Convert panes (#265 replaces it)."""

    id = "develop"
    title = "Develop"
    icon_name = "document-edit-symbolic"
    place_name = "Develop"
    views = (("edit", "Edit"), ("convert", "Convert"))


class LegacyExport(LegacyWorkspace):
    """Export, hosting today's Export pane (#268 replaces it)."""

    id = "export"
    title = "Export"
    icon_name = "document-save-symbolic"
    place_name = "Export"
    views = (("export", "Export"),)


WORKSPACES = (LegacyCapture, LegacyLibrary, LegacyDevelop, LegacyExport)

#: The pane the Jobs drawer hosts: today's Queue pane (D1).
JOBS_PANE = "queue"
#: The Jobs drawer's title and its place name (label map: Queue → Jobs).
JOBS_TITLE = "Jobs"

#: The workspace plain launch lands on (D-boot): Capture, on its first view.
START_WORKSPACE = "capture"


def workspace(workspace_id):
    """The workspace class with ``workspace_id`` (``KeyError`` when there is none)."""
    for workspace_class in WORKSPACES:
        if workspace_class.id == workspace_id:
            return workspace_class
    raise KeyError(workspace_id)


def home_of_pane(pane_id):
    """``(workspace id, view id)`` of one of today's panes, or ``("jobs", None)`` for Queue."""
    if pane_id == JOBS_PANE:
        return ("jobs", None)
    for workspace_class in WORKSPACES:
        for view_id, _title in getattr(workspace_class, "views", ()):
            if view_id == pane_id:
                return (workspace_class.id, view_id)
    raise KeyError(pane_id)
