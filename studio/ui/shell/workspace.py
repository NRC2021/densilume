"""How a workspace plugs into the main window, and the one that hosts today's panes (issue #257).

These are the joins the plan's "Joins for later issues" §1, §2 and §8
promise, so that #261 (Capture), #264 (Library), #265 (Develop) and #268
(Export) can each replace one entry of ``registry.WORKSPACES`` and
nothing else in the shell changes.

:class:`Workspace` is what every workspace builds on. A workspace class
declares:

- ``id``: ``capture``, ``library``, ``develop`` or ``export``;
- ``title``: its name in the switcher (the label map's New labels);
- ``icon_name``: a ``*-symbolic`` icon from the Adwaita theme (#56);
- ``place_name``: how "see …" texts name it (``kit.place_name``);
  its title unless it says otherwise.

The window makes one instance of each class and calls:

- ``build(ctx) -> Gtk.Widget`` once, while the window is built. The
  widget it returns is the workspace on screen; ``ctx`` is the
  :class:`ShellContext`. ``kit.place_name`` finds the workspace through
  a ``place_name`` attribute on that widget (``LegacyWorkspaceWidget``
  has one);
- ``shown()`` and ``hidden()`` when it switches to the workspace or away;
- ``apply_startup(capabilities)`` after each startup check answers
  (optional: the default does nothing). ``capabilities`` is
  ``session.capabilities``: every answer so far, keyed by check id.

**Shared actions** (Joins §2). During ``build`` a workspace claims a
window action with ``ctx.route_action(name, handler)``; ``handler()``
takes no arguments. :data:`ROUTED_ACTIONS` are the ones it may claim:

- ``open-file``, ``scan``, ``preview`` and ``export`` have one owner
  each. The shell switches to the owning workspace first, then runs the
  handler;
- ``undo`` and ``redo`` (:data:`ON_SCREEN_ACTIONS`) go to the workspace
  on screen, and do nothing when it hasn't claimed them. More than one
  workspace may claim them (#409 claims them for Capture).

``cancel`` (Escape) is not routed yet: it asks Convert and the Jobs
drawer's Queue to stop from any workspace without switching (Block 7),
which the "switch to the owner first" rule would change. The window
keeps it until that is decided.

:class:`LegacyWorkspace` hosts one or more of today's panes unchanged
(ADR-0012 D2), so the app stays usable while the workspaces are rebuilt
one per issue. A subclass lists its ``views`` as ``(pane id, view
title)``; ``build`` makes those panes (``legacy.build_pane``) and shows
them in a ``legacy.LegacyWorkspaceWidget``, claims the shared actions
its panes answer, and ``apply_startup`` forwards each startup answer to
its panes once, exactly as the window did before (Joins §8).

No GTK at import time: ``registry`` holds these classes, and the
shortcut table and headless tests import it. ``build`` imports GTK.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

from dataclasses import dataclass
from typing import Any, Callable

from ... import startup

#: The window actions a workspace may claim with ``ctx.route_action``.
ROUTED_ACTIONS = ("open-file", "scan", "preview", "export", "undo", "redo")
#: The routed actions that go to the workspace on screen, with no switch.
ON_SCREEN_ACTIONS = ("undo", "redo")

#: The toasts of a shared action whose pane isn't ready (issue #56).
#: The manual quotes them: keep them word for word.
SCAN_NOT_READY_TOAST = "The scanner isn't ready yet — check Capture"
PREVIEW_NOT_READY_TOAST = "Preview needs a ready scanner — check Capture"
NOTHING_TO_EXPORT_TOAST = "Nothing to export yet — convert a scan first"


@dataclass(frozen=True)
class ShellContext:
    """What the shell hands a workspace's ``build(ctx)`` (Joins §1).

    - ``settings``: the one shared ``studio.settings.Settings``;
    - ``session``: the ``studio.session.AppSession`` the panes share;
    - ``status``: the status bar (``status_bar.StatusBar``), which only
      listens to the session;
    - ``jobs``: the Jobs drawer (``jobs_drawer.JobsDrawer``: ``open()``,
      ``close()``, ``toggle()``, ``is_open()``, …);
    - ``show_toast(message)``: a toast on the main window;
    - ``show_workspace(id)``: switch to a workspace;
    - ``reveal(widget)``: show whatever holds ``widget`` (its workspace
      and view, or the Jobs drawer);
    - ``route_action(name, handler)``: claim a shared action for this
      workspace (see the module doc).
    """

    settings: Any
    session: Any
    status: Any
    jobs: Any
    show_toast: Callable[[str], None]
    show_workspace: Callable[[str], Any]
    reveal: Callable[[Any], bool]
    route_action: Callable[[str, Callable[[], None]], None]


class Workspace:
    """The base every workspace builds on (see the module doc)."""

    id = None
    title = None
    icon_name = None
    place_name = None

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if cls.place_name is None:
            cls.place_name = cls.title

    def build(self, ctx):
        """Build the workspace for ``ctx`` (a :class:`ShellContext`); return its widget."""
        raise NotImplementedError(f"{type(self).__name__} builds no widget")

    def shown(self):
        """The window switched to this workspace."""

    def hidden(self):
        """The window switched away from this workspace."""

    def apply_startup(self, capabilities):
        """A startup check answered; ``capabilities`` holds every answer so far."""


class LegacyWorkspace(Workspace):
    """Today's panes, unchanged, as the views of one workspace (ADR-0012 D2).

    ``views`` lists ``(pane id, view title)`` in order: the pane ids are
    the ones ``legacy.build_pane`` knows, the titles River's (R2,
    2026-12-30). After :meth:`build`, ``panes`` maps each pane id to its
    pane and ``widget`` is the ``legacy.LegacyWorkspaceWidget`` that
    shows them.
    """

    views = ()

    def __init__(self):
        self.panes = {}
        self.widget = None
        self._forwarded = {}

    def build_panes(self, ctx):
        """Make the panes this workspace hosts, in ``views`` order: ``{pane id: pane}``."""
        from .legacy import build_pane

        return {pane_id: build_pane(pane_id, ctx.settings) for pane_id, _title in self.views}

    def build(self, ctx):
        from .legacy import LegacyWorkspaceWidget

        self.panes = dict(self.build_panes(ctx))
        self.widget = LegacyWorkspaceWidget(self, self.panes)
        self._claim_actions(ctx)
        return self.widget

    # --- shared actions (Joins §2) ---

    def _claim_actions(self, ctx):
        """Claim the shared actions today's panes answer, as the window did before."""
        scan = self.panes.get("scan")
        if scan is not None:
            ctx.route_action(
                "scan",
                lambda: _start_if_ready(
                    ctx, scan, scan.can_scan, scan.start_scan, SCAN_NOT_READY_TOAST
                ),
            )
            ctx.route_action(
                "preview",
                lambda: _start_if_ready(
                    ctx, scan, scan.can_preview, scan.start_preview, PREVIEW_NOT_READY_TOAST
                ),
            )
        edit = self.panes.get("edit")
        if edit is not None:
            ctx.route_action("open-file", lambda: _open_files(ctx, edit))
            # Ctrl+Z and Ctrl+Shift+Z act only while the Edit view is on
            # screen; the shell sends them only while this workspace is.
            ctx.route_action("undo", lambda: self._shows_view("edit") and edit.undo())
            ctx.route_action("redo", lambda: self._shows_view("edit") and edit.redo())
        export = self.panes.get("export")
        if export is not None:
            ctx.route_action(
                "export",
                lambda: _start_if_ready(
                    ctx, export, export.can_export, export.start_export, NOTHING_TO_EXPORT_TOAST
                ),
            )

    def _shows_view(self, view_id):
        """True while this workspace shows its view ``view_id``."""
        return self.widget is not None and self.widget.visible_view() == view_id

    # --- startup answers (Joins §8) ---

    def apply_startup(self, capabilities):
        """Forward each startup answer to the panes that need it, once.

        Until a workspace issue reads ``session.capabilities`` itself,
        this hands each answer on exactly as the window did before.
        """
        for check_id, answer in capabilities.items():
            if self._forwarded.get(check_id) is answer:
                continue
            self._forwarded[check_id] = answer
            forward_startup_answer(self.panes, answer)


def _start_if_ready(ctx, pane, is_ready, start, not_ready_toast):
    """Show ``pane``, then start its run only when its button is ready (issue #56).

    The button's sensitivity is the readiness gate; it is never
    bypassed, and a blocked attempt is not silent: a toast says why.
    """
    ctx.reveal(pane)
    if is_ready():
        start()
    else:
        ctx.show_toast(not_ready_toast)


def _open_files(ctx, edit):
    """Ctrl+O: Develop's Edit view, and its ``Open Files…`` (River R5)."""
    ctx.reveal(edit)
    edit.choose_files()


def forward_startup_answer(panes, answer):
    """Hand one startup answer (a ``startup.StartupEvent``) to the panes in ``panes``.

    As the window did before: the scanner and output-depth answers go to
    the Scan pane, the converters to Convert (the Jobs drawer's Queue
    gets them from the window), local contrast to Edit. A failed check
    leaves no answer: the scanner says its check failed, every converter
    shows as unavailable, and CLAHE is never promised.
    """
    finished = answer.kind == startup.EVENT_FINISHED
    if answer.check_id == startup.CHECK_SCANNER and "scan" in panes:
        if finished:
            panes["scan"].apply_scanner_result(answer.result)
        else:
            panes["scan"].apply_scanner_check_failure(answer.text)
    elif answer.check_id == startup.CHECK_CONVERTERS and "convert" in panes:
        panes["convert"].apply_adapter_availability(answer.result if finished else {})
    elif answer.check_id == startup.CHECK_OUTPUT_DEPTHS and "scan" in panes:
        if finished:
            panes["scan"].apply_output_depths(answer.result)
    elif answer.check_id == startup.CHECK_LOCAL_CONTRAST and "edit" in panes:
        # The Edit pane's panel was built before the answer was in. The
        # Preview window opens later and reads it for itself.
        panes["edit"].apply_local_contrast_check(finished and bool(answer.result))
