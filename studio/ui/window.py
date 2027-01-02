"""Main window for Lumenosity: four workspaces, a Jobs drawer and a status bar (issue #257).

ADR-0012 D1 puts today's eight panes into four workspaces and a Jobs
drawer. From top to bottom the window holds:

- the header: the workspace switcher (``Capture``, ``Library``,
  ``Develop``, ``Export``; ``studio.ui.shell.switcher``), then the
  ``Jobs`` button and the ``Menu`` button;
- the workspaces, in a non-homogeneous ``Gtk.Stack`` (#406), with the
  Jobs drawer (today's Queue pane) at the end. Each is built by its
  class in ``studio.ui.shell.registry.WORKSPACES`` (``build(ctx)``,
  with a ``ShellContext``); in #257 all four are ``LegacyWorkspace``
  entries hosting today's panes unchanged (D2);
- the switcher again, as a bottom bar, only below 900 px;
- the status bar: the scanner's light and the running jobs.

The loading overlay (#176) covers the workspaces and the drawer only, so
the header, the switcher and the status bar stay usable while the app
starts, and so does navigation (River R6).

Two breakpoints (``Adw.Breakpoint``; Luz, 2027-01-01): below 1,500 px the drawer
lies over the workspace; below 900 px it does too and the switcher moves
to the bottom bar. With breakpoints the window's smallest size is
360 x 200, so no pane sets it: each sits in its own two-way scroller.

The panes reach the window only through its duck-typed routes
(``on_scan_complete``, ``add_scan_job``, ``on_convert_complete``,
``on_compare_selection_changed``, ``handle_opened_files``,
``open_in_edit``), and the routes only write the session
(``studio.session``). Keys come from one table
(``studio.ui.shell.shortcuts``). The shared pane actions (Ctrl+O,
Ctrl+S, Ctrl+P, Ctrl+E, Ctrl+Z, Ctrl+Shift+Z) go to the workspace that
claimed them with ``ctx.route_action``; the startup checks' answers go
to ``session.capabilities`` and to each workspace's ``apply_startup``.
"""

import functools
import inspect
import traceback
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from . import kit
from .a11y import set_accessible_label
from .loading_overlay import LoadingOverlay
from . import screen_fit
from .scan_page import create_output_depth_probe, create_scanner_probe
from .convert_page import ConvertPage
from .export_page import ExportPage
from .queue_page import QueuePage
from .shell import registry, shortcuts, shortcuts_dialog
from .shell.jobs_drawer import BESIDE_FROM_WIDTH, JobsDrawer
from .shell.status_bar import StatusBar
from .shell.switcher import WorkspaceSwitcher
from .shell.workspace import ON_SCREEN_ACTIONS, ROUTED_ACTIONS, LegacyWorkspace, ShellContext
from .. import denoise, jobs, startup, venv_worker
from ..session import AppSession
from ..settings import Settings


#: The main window's opening size on a screen big enough for it. A
#: smaller screen makes it smaller (issue #406, ``screen_fit``).
DEFAULT_WIDTH = 1200
DEFAULT_HEIGHT = 800

#: Below this width the workspace switcher moves from the header to a
#: bar along the bottom (ADR-0012, Layout options).
BOTTOM_SWITCHER_BELOW = 900

#: The ``Jobs`` button: its name, icon and tooltip (label map, New labels).
JOBS_BUTTON_NAME = registry.JOBS_TITLE
JOBS_BUTTON_ICON = "view-list-symbolic"
JOBS_BUTTON_TOOLTIP = "Show or hide Jobs (Ctrl+J)"
#: The ``Menu`` button: its name and tooltip (label map, New labels).
MENU_BUTTON_NAME = "Menu"
MENU_BUTTON_TOOLTIP = "Main menu"

#: The toast when several finished scans wait in Jobs (River R3).
SCANS_TO_JOBS_TOAST = "Added {count} scans to Jobs"

#: The actions that reach into a pane. They wait while the app starts;
#: the navigation actions (Ctrl+1 to Ctrl+4, Ctrl+J, help and close)
#: stay live (River R6, 2026-12-30).
PANE_ACTIONS = ("open-file", "scan", "preview", "export", "undo", "redo", "cancel")


class StudioWindow(Adw.ApplicationWindow):
    """The main window: workspaces, the Jobs drawer and the status bar."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(**kwargs)
        self.set_title("Lumenosity")
        self.set_default_size(*screen_fit.fit_to_screen(DEFAULT_WIDTH, DEFAULT_HEIGHT))

        # User settings (issue #3): load once, share with every page.
        self.settings = settings if settings is not None else Settings()

        #: Today's panes by id, for the window's routes and the Jobs
        #: drawer's Queue (the ``LegacyWorkspace`` entries' panes).
        self._pages = {}
        #: The workspaces by id (``registry.WORKSPACES`` instances), in
        #: switcher order, and the widget each one built.
        self._workspaces = {}
        self._workspace_widgets = {}
        self._shown_workspace = None
        #: The shared actions the workspaces claimed:
        #: ``{action: {workspace id: handler}}`` (``ctx.route_action``).
        self._action_claims = {}
        #: What the panes share (issue #257): the last original, the
        #: conversion's input and results, the chosen positive and the
        #: one shared queue of scan jobs (issue #103: the Preview
        #: window's "Add to Scan Jobs" lands there and the Jobs drawer
        #: runs it through ``studio.jobs.run_jobs``). The routes below
        #: only write it; its listeners feed the panes.
        self.session = AppSession(scan_jobs=jobs.JobQueue())
        self._is_destroyed = False
        self.connect("destroy", self._on_destroy)
        self._build_ui()
        self._listen_to_session()
        self._start_startup_checks()

    @property
    def scan_jobs(self):
        """The shared queue of scan jobs (``session.scan_jobs``, issue #103)."""
        return self.session.scan_jobs

    def _build_ui(self):
        """Construct the window layout (see the module doc)."""
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # A ToastOverlay hosts the layout so the window can raise
        # non-intrusive notifications, e.g. when "Open With" delivers
        # files the workflow cannot use (issue #14).
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_child(root)
        self.set_content(self._toast_overlay)

        self._switcher = WorkspaceSwitcher(
            [
                (cls.id, cls.title, cls.icon_name, self._workspace_key(position))
                for position, cls in enumerate(registry.WORKSPACES, start=1)
            ],
            on_selected=self.show_workspace,
        )
        root.append(self._build_header())

        # The drawer and the status bar come first: every workspace gets
        # them in its ``ShellContext``.
        self._jobs_drawer = JobsDrawer()
        self._status_bar = StatusBar()
        self._status_bar.follow(self.session)

        # Only the workspace in view sets the window's size (issue
        # #406): GTK's homogeneous default would size the stack for the
        # largest workspace, shown or not.
        self._workspace_stack = Gtk.Stack()
        self._workspace_stack.set_hhomogeneous(False)
        self._workspace_stack.set_vhomogeneous(False)
        self._workspace_stack.set_hexpand(True)
        self._workspace_stack.set_vexpand(True)
        self._workspace_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        for workspace_class in registry.WORKSPACES:
            self._add_workspace(workspace_class())

        # The Jobs drawer's pane is today's Queue pane; it is in no
        # workspace, so the window builds it, after the workspaces' panes.
        self._build_jobs_pane()
        self._jobs_drawer.set_content(self._workspace_stack)
        self._jobs_drawer.set_pane(self._pages[registry.JOBS_PANE])
        self._jobs_drawer.get_split_view().bind_property(
            "show-sidebar",
            self._jobs_button,
            "active",
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )

        # The loading overlay (issue #176) is stacked over the
        # workspaces and the drawer while the startup checks run. The
        # header, the bottom switcher and the status bar stay outside
        # it, so the window can always be closed and navigated.
        self._content_overlay = Gtk.Overlay()
        self._content_overlay.set_child(self._jobs_drawer)
        self._content_overlay.set_vexpand(True)
        root.append(self._content_overlay)

        self._switcher.bottom.set_visible(False)
        root.append(self._switcher.bottom)

        root.append(self._status_bar)

        self._add_breakpoints()

        # Keyboard shortcuts (issue #8, #257). Actions are window-scoped
        # and work with or without an attached application; the key
        # accelerators are attached separately, guarded on application
        # presence (tests build the window without one).
        self._install_shortcut_actions()
        self._install_accels()

        # Plain launch lands on Capture, on its Scan view (D-boot).
        self.show_workspace(registry.START_WORKSPACE)

    @staticmethod
    def _workspace_key(position):
        """``Ctrl+1``: how the table writes the key of workspace ``position``."""
        action = f"win.workspace-{position}"
        for shortcut in shortcuts.BOUND:
            if shortcut.action == action:
                return shortcut.label
        raise KeyError(action)

    def _add_workspace(self, workspace):
        """Build ``workspace`` with its own ``ShellContext`` and put its widget in the stack."""
        widget = workspace.build(self._shell_context(workspace.id))
        self._workspaces[workspace.id] = workspace
        self._workspace_widgets[workspace.id] = widget
        if isinstance(workspace, LegacyWorkspace):
            # The window's routes still reach today's panes by id.
            self._pages.update(workspace.panes)
        self._workspace_stack.add_titled(widget, workspace.id, workspace.title)

    def _shell_context(self, workspace_id):
        """The ``ShellContext`` of the workspace ``workspace_id`` (the plan's Joins §1).

        Its calls look the window's methods up when they run, exactly as
        the window's own handlers did before a workspace made them.
        """
        return ShellContext(
            settings=self.settings,
            session=self.session,
            status=self._status_bar,
            jobs=self._jobs_drawer,
            show_toast=lambda message: self.show_toast(message),
            show_workspace=lambda workspace_id: self.show_workspace(workspace_id),
            reveal=lambda widget: self.reveal(widget),
            route_action=functools.partial(self._claim_action, workspace_id),
        )

    def _claim_action(self, workspace_id, name, handler):
        """``ctx.route_action``: the workspace ``workspace_id`` answers the action ``name``.

        ``ValueError`` for an action no workspace may claim, and for a
        second owner of an action that switches workspaces first (only
        undo and redo, which go to the workspace on screen, may have
        several).
        """
        if name not in ROUTED_ACTIONS:
            raise ValueError(
                f"{name!r} is not a shared action (claimable: {', '.join(ROUTED_ACTIONS)})"
            )
        if not callable(handler):
            raise ValueError(f"the handler for {name!r} is not callable")
        claims = self._action_claims.setdefault(name, {})
        others = [owner for owner in claims if owner != workspace_id]
        if others and name not in ON_SCREEN_ACTIONS:
            raise ValueError(f"{name!r} is already claimed by {others[0]!r}")
        claims[workspace_id] = handler

    def _add_breakpoints(self):
        """The drawer lies over the workspace below 1,500 px; the switcher moves below 900 px."""
        split = self._jobs_drawer.get_split_view()
        over = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f"max-width: {BESIDE_FROM_WIDTH - 1}px")
        )
        over.add_setter(split, "collapsed", True)
        self.add_breakpoint(over)
        # Added last, so it wins where both match.
        narrow = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f"max-width: {BOTTOM_SWITCHER_BELOW - 1}px")
        )
        narrow.add_setter(split, "collapsed", True)
        narrow.add_setter(self._switcher.header, "visible", False)
        narrow.add_setter(self._switcher.bottom, "visible", True)
        self.add_breakpoint(narrow)

    # --- Workspaces and the Jobs drawer (issue #257) ---

    def show_workspace(self, workspace_id):
        """Show the workspace ``workspace_id`` (``KeyError`` when there is none).

        A Jobs drawer lying over the workspace (a window under 1,500 px)
        closes, so the workspace asked for is in view; beside it, the
        drawer stays open.
        """
        workspace = self._workspaces[workspace_id]
        widget = self._workspace_widgets[workspace_id]
        if workspace is not self._shown_workspace:
            if self._shown_workspace is not None:
                self._shown_workspace.hidden()
            self._workspace_stack.set_visible_child(widget)
            self._shown_workspace = workspace
            workspace.shown()
        self._switcher.set_active(workspace_id)
        if self.is_jobs_open() and not self._jobs_drawer.is_beside():
            self.close_jobs()
        return widget

    def visible_workspace(self):
        """The id of the workspace in view."""
        return self._shown_workspace.id

    def get_workspace(self, workspace_id):
        """The widget of the workspace ``workspace_id`` (``KeyError`` when there is none)."""
        return self._workspace_widgets[workspace_id]

    def open_jobs(self):
        """Open the Jobs drawer."""
        self._jobs_drawer.open()

    def close_jobs(self):
        """Close the Jobs drawer."""
        self._jobs_drawer.close()

    def toggle_jobs(self):
        """Open the Jobs drawer when closed, close it when open (Ctrl+J)."""
        self._jobs_drawer.toggle()

    def is_jobs_open(self):
        """True while the Jobs drawer is open."""
        return self._jobs_drawer.is_open()

    def reveal(self, widget):
        """Show whatever holds ``widget``: its workspace and view, or the Jobs drawer.

        Returns True when ``widget`` is in the window's workspaces or
        drawer, False otherwise.
        """
        for workspace_id, holder in self._workspace_widgets.items():
            if widget is holder or widget.is_ancestor(holder):
                self.show_workspace(workspace_id)
                # A workspace with views (a ``LegacyWorkspace``) shows
                # the one that holds the widget.
                view_of = getattr(holder, "view_of", None)
                view_id = view_of(widget) if callable(view_of) else None
                if view_id is not None:
                    holder.show_view(view_id)
                return True
        if widget.is_ancestor(self._jobs_drawer):
            self.open_jobs()
            return True
        return False

    # --- Startup checks and the loading overlay (issue #176) ---

    def _start_startup_checks(self):
        """Show the loading overlay and start the startup checks.

        The probes (:meth:`_build_startup_checks`) each run on their
        own worker thread (``studio.startup.StartupChecks``), so
        the main loop stays free and the desktop never sees a hung
        window. Until every check has reported, the overlay darkens the
        workspaces and the Jobs drawer, they are insensitive and the
        pane actions are disabled. The header, the switcher, the status
        bar and the navigation actions stay live (River R6).
        """
        self._loading_overlay = LoadingOverlay(startup.OVERLAY_HEADING)
        self._content_overlay.add_overlay(self._loading_overlay)
        self._jobs_drawer.set_sensitive(False)
        self._set_shortcut_actions_enabled(False)

        self._startup_checks = startup.StartupChecks(
            self._build_startup_checks(),
            report=self._post_startup_event,
            deadline_seconds=startup.CHECK_DEADLINE_SECONDS,
        )
        self._pending_startup_check_ids = set(self._startup_checks.get_check_ids())
        self._startup_checks.start()

    def _build_startup_checks(self):
        """The five startup checks, with their probes bound on the UI thread."""
        adapters = self._pages["convert"].get_adapters() + self._pages["queue"].get_adapters()

        def probe_converters():
            return startup.check_converter_availability(adapters)

        return [
            startup.StartupCheck(
                check_id=startup.CHECK_SCANNER,
                label="Scanner",
                started_text=startup.SCANNER_STARTED_TEXT,
                probe=create_scanner_probe(),
                describe=startup.describe_scanner_result,
            ),
            startup.StartupCheck(
                check_id=startup.CHECK_CONVERTERS,
                label="Converter",
                started_text=startup.CONVERTERS_STARTED_TEXT,
                probe=probe_converters,
                describe=startup.describe_converter_result,
            ),
            startup.StartupCheck(
                check_id=startup.CHECK_OUTPUT_DEPTHS,
                label="48/64-bit output",
                started_text=startup.OUTPUT_DEPTHS_STARTED_TEXT,
                probe=create_output_depth_probe(),
                describe=startup.describe_output_depth_result,
            ),
            startup.StartupCheck(
                check_id=startup.CHECK_NOISE_REDUCTION,
                label="Noise reduction",
                started_text=startup.NOISE_REDUCTION_STARTED_TEXT,
                probe=denoise.check,
                describe=startup.describe_noise_reduction_result,
            ),
            startup.StartupCheck(
                check_id=startup.CHECK_LOCAL_CONTRAST,
                label="Local contrast",
                started_text=startup.LOCAL_CONTRAST_STARTED_TEXT,
                probe=venv_worker.opencv_check.run,
                describe=startup.describe_local_contrast_result,
            ),
        ]

    def _post_startup_event(self, event):
        """Startup report callback: called from worker threads, so hop to the UI thread."""
        GLib.idle_add(self._on_startup_event, event)

    def _on_startup_event(self, event):
        """Show one startup event on the overlay and apply its result."""
        if self._is_destroyed or not self.is_starting_up():
            return GLib.SOURCE_REMOVE
        self._loading_overlay.add_message(event.kind, event.text)
        if event.kind == startup.EVENT_STARTED:
            return GLib.SOURCE_REMOVE
        try:
            self._apply_startup_result(event)
        except Exception as error:
            traceback.print_exc()
            self._loading_overlay.add_message(
                startup.EVENT_FAILED,
                f"Could not show the {event.check_id} result: {error}",
            )
        self._pending_startup_check_ids.discard(event.check_id)
        if not self._pending_startup_check_ids:
            self._finish_startup()
        return GLib.SOURCE_REMOVE

    def _apply_startup_result(self, event):
        """Store one check's final answer and hand it to whoever needs it.

        The answer (the ``startup.StartupEvent``) goes to
        ``session.capabilities`` under its check id, then to every
        workspace's ``apply_startup``: a ``LegacyWorkspace`` forwards it
        to its panes (the Scan pane's answer also sets
        ``session.scanner``, in the Scan pane's words). The Jobs
        drawer's Queue is in no workspace, so the converters' answer
        reaches it from here. A failed check leaves no answer: every
        converter shows as unavailable rather than guessing.
        """
        self.session.set_capability(event.check_id, event)
        capabilities = self.session.capabilities
        for workspace in self._workspaces.values():
            workspace.apply_startup(capabilities)
        if event.check_id == startup.CHECK_CONVERTERS:
            finished = event.kind == startup.EVENT_FINISHED
            self._pages[registry.JOBS_PANE].apply_adapter_availability(
                event.result if finished else {}
            )

    def _finish_startup(self):
        """Remove the overlay and give the panes and shortcuts back."""
        self._content_overlay.remove_overlay(self._loading_overlay)
        self._jobs_drawer.set_sensitive(True)
        self._set_shortcut_actions_enabled(True)

    def is_starting_up(self):
        """True while the loading overlay is shown."""
        return self._loading_overlay.get_parent() is not None

    def get_loading_overlay(self):
        """The loading overlay widget (shown only while starting up)."""
        return self._loading_overlay

    def _set_shortcut_actions_enabled(self, enabled):
        """Enable or disable the pane actions (:data:`PANE_ACTIONS`).

        Navigation (Ctrl+1 to Ctrl+4, Ctrl+J, help and close) is never
        disabled: it works while the app starts (River R6).
        """
        for name in PANE_ACTIONS:
            action = self.lookup_action(name)
            if isinstance(action, Gio.SimpleAction):
                action.set_enabled(enabled)

    def _on_destroy(self, window):
        """Drop late startup events once the window is gone."""
        self._is_destroyed = True

    def _build_header(self) -> Adw.HeaderBar:
        """The header: the switcher, then the ``Jobs`` and ``Menu`` buttons."""
        header = Adw.HeaderBar()
        header.set_title_widget(self._switcher.header)

        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text(MENU_BUTTON_TOOLTIP)
        set_accessible_label(menu_button, MENU_BUTTON_NAME)

        menu_model = Gio.Menu()
        section = Gio.Menu()
        section.append("About", "app.about")
        menu_model.append_section(None, section)
        section_quit = Gio.Menu()
        section_quit.append("Quit", "app.quit")
        menu_model.append_section(None, section_quit)

        menu_button.set_menu_model(menu_model)
        header.pack_end(menu_button)

        # The drawer's open state and this button are bound together
        # (``_build_ui``), so Ctrl+J, the drawer's close button and this
        # button always agree.
        self._jobs_button = Gtk.ToggleButton()
        self._jobs_button.set_child(
            Adw.ButtonContent(icon_name=JOBS_BUTTON_ICON, label=JOBS_BUTTON_NAME)
        )
        self._jobs_button.set_tooltip_text(JOBS_BUTTON_TOOLTIP)
        set_accessible_label(self._jobs_button, JOBS_BUTTON_NAME)
        header.pack_end(self._jobs_button)

        return header

    def _build_jobs_pane(self) -> Gtk.Widget:
        """Build today's Queue pane, the Jobs drawer's, and keep it in ``_pages``."""
        # The Jobs drawer's pane runs the shared scan-job queue (issue
        # #103); its job-manager seam takes the queue as ``job_queue``
        # (QueuePage's contract). A pane built before that seam still
        # builds, without the parameter.
        if "job_queue" in inspect.signature(QueuePage.__init__).parameters:
            page = QueuePage(settings=self.settings, job_queue=self.scan_jobs)
        else:
            page = QueuePage(settings=self.settings)
        self._pages[registry.JOBS_PANE] = page
        return page

    # --- Keyboard shortcuts (issue #8, #257) ---

    def _install_shortcut_actions(self):
        """Register the window-scoped actions behind the shortcuts.

        Actions are activatable directly (window.activate_action) even
        when no Gtk.Application is attached; only the key bindings
        need one (see _install_accels).
        """
        handlers = [
            *(
                (f"workspace-{position}", self._on_action_workspace)
                for position in range(1, len(registry.WORKSPACES) + 1)
            ),
            ("jobs", self._on_action_jobs),
            ("open-file", self._on_routed_action),
            ("scan", self._on_routed_action),
            ("preview", self._on_routed_action),
            ("export", self._on_routed_action),
            ("cancel", self._on_action_cancel),
            ("help", self._on_action_help),
            ("undo", self._on_routed_action),
            ("redo", self._on_routed_action),
            ("close", self._on_action_close),
        ]
        for name, handler in handlers:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)

    def _install_accels(self):
        """Attach the key accelerators for the window's actions.

        Accelerators need the attached Gtk.Application (tests build
        the window without one and activate actions directly). The
        keys come from the one shortcut table
        (``studio.ui.shell.shortcuts``); the app binds its own
        ``app.`` keys.
        """
        app = self.get_application()
        if app is None:
            return
        for action_name, accels in shortcuts.accels_for_actions().items():
            if action_name.startswith("win."):
                app.set_accels_for_action(action_name, accels)

    def _on_action_workspace(self, action, param):
        """Ctrl+1 to Ctrl+4 — show the numbered workspace."""
        position = int(action.get_name().rsplit("-", 1)[1])
        self.show_workspace(registry.WORKSPACES[position - 1].id)

    def _on_action_jobs(self, action, param):
        """Ctrl+J — show or hide the Jobs drawer, from every workspace."""
        self.toggle_jobs()

    def _on_routed_action(self, action, param):
        """A shared action: Ctrl+O, Ctrl+S, Ctrl+P, Ctrl+E, Ctrl+Z or Ctrl+Shift+Z.

        It goes to the workspace that claimed it (``ctx.route_action``;
        the plan's Joins §2). Undo and redo go to the workspace on
        screen, and do nothing when it hasn't claimed them. The others
        switch to their owner first, then run its handler: in #257,
        Develop opens files in its Edit view, Capture scans and
        previews, and Export exports, each behind its pane's readiness
        gate (``workspace.LegacyWorkspace``).
        """
        claims = self._action_claims.get(action.get_name(), {})
        if action.get_name() in ON_SCREEN_ACTIONS:
            handler = claims.get(self.visible_workspace())
            if handler is not None:
                handler()
            return
        for workspace_id, handler in claims.items():
            self.show_workspace(workspace_id)
            handler()

    def _on_action_cancel(self, action, param):
        """Escape — ask the running conversion/queue to stop.

        A harmless no-op when nothing is running: the flags are
        cleared again at the next batch start. When something was
        running, a toast confirms the stop request (issue #56).
        """
        convert_page = self._pages["convert"]
        queue_page = self._pages["queue"]
        was_running = bool(
            getattr(convert_page, "_converting", False)
            or getattr(queue_page, "_running", False)
        )
        convert_page.request_stop()
        queue_page.request_stop()
        if was_running:
            self.show_toast("Stopping after the current conversion…")

    def _on_action_help(self, action, param):
        """F1 or Ctrl+? — the shortcuts dialog, built from the one table."""
        shortcuts_dialog.present(self)

    def _on_action_close(self, action, param):
        """Ctrl+W — close the window (with one window, the app then ends, as before)."""
        self.close()

    # --- Cross-page communication ---
    #
    # The panes call these routes through ``get_ancestor(Gtk.Window)``
    # (duck-typed, so their names never change). Each only writes the
    # session; the listeners in ``_listen_to_session`` feed the panes,
    # exactly as the routes used to (issue #257).

    def _listen_to_session(self):
        """Feed the panes from the session, as the routes did before #257."""
        self.session.listen("original", self._feed_convert_input)
        self.session.listen("convert_results", self._feed_compare)
        self.session.listen("selected_positive", self._feed_export)

    def _feed_convert_input(self, path):
        """A new original (a scan, or a file opened) is Convert's input."""
        convert_page = self._pages.get("convert")
        if path and isinstance(convert_page, ConvertPage):
            convert_page.set_input_path(path)

    def _feed_compare(self, results):
        """A conversion's results go to Compare."""
        compare_page = self._pages.get("compare")
        if compare_page and hasattr(compare_page, "set_results"):
            # Register the selection callback BEFORE set_results, so the
            # output Compare auto-selects reaches Export too (#206).
            compare_page.selection_callback = self.on_compare_selection_changed
            compare_page.set_results(results)

    def _feed_export(self, selected_path):
        """The chosen positive goes to Export, with the file it came from."""
        export_page = self._pages.get("export")
        if isinstance(export_page, ExportPage):
            export_page.set_export_data(
                original_path=self.session.convert_input,
                selected_output=selected_path,
                adapter_results=self.session.convert_results,
            )

    def on_scan_complete(self, scan_path):
        """Called by ScanPage — remembers the path; Convert gets it as input."""
        self.session.set("original", scan_path)

    def add_scan_job(self, job):
        """Queue one scan job from the Preview window (issue #103).

        The Preview window's "Add to Scan Jobs" button hands over one
        ``studio.jobs.ScanJob`` snapshot of its ticked exposures; the
        queue is shared with the Queue pane's scan-jobs mode. The
        confirmation is a toast on the main overlay, like every other
        cross-pane notice (issue #56).
        """
        self.session.scan_jobs.add(job)
        self.show_toast(f'Added "{job.name}" to Scan Jobs')

    def on_convert_complete(self, results, input_path=None):
        """Called by ConvertPage — feeds the Compare and Export pages.

        ``input_path`` is the file the conversion read. Export archives
        it as the original beside the chosen positive, never the last
        file scanned or opened, which may be a different frame
        (issue #206).
        """
        # The input first: Compare's auto-selection reads it for Export.
        self.session.set("convert_input", input_path)
        self.session.set("convert_results", results)

    def on_compare_selection_changed(self, selected_path):
        """Called by ComparePage when the user picks an output — feeds Export."""
        self.session.set("selected_positive", selected_path)

    def _tiffs_only(self, paths):
        """The TIFFs among ``paths``; the rest are skipped with a toast (issue #14).

        The toasts' words are quoted in the manual: keep them word for
        word.
        """
        tiffs = [p for p in paths if Path(p).suffix.lower() in (".tif", ".tiff")]
        skipped = len(paths) - len(tiffs)
        if skipped:
            if skipped > 1:
                title = (
                    f"{skipped} files skipped — "
                    "only .tif/.tiff scans can be opened"
                )
            else:
                title = "Not a TIFF scan — only .tif/.tiff files can be opened"
            self.show_toast(title)
        return tiffs

    def _add_to_jobs(self, paths):
        """Add ``paths`` to Jobs › Convert (today's Queue pane)."""
        queue_page = self._pages[registry.JOBS_PANE]
        for path in paths:
            queue_page._add_to_queue(path)

    def handle_opened_files(self, paths):
        """Route files opened via the file manager ("Open With").

        TIFF files only (issue #14). One TIFF opens in Develop's Edit
        view and is also the original: Convert's input, which Export
        archives beside the positive (River R4). Several TIFFs go to Jobs
        › Convert, and the Jobs drawer opens to show them. Files that
        are not TIFFs are skipped with a toast explaining why. Returns
        the number of files routed.
        """
        tiffs = self._tiffs_only(paths)
        if len(tiffs) == 1:
            self.session.set("original", tiffs[0])
            self._open_in_edit_view(tiffs)
        elif tiffs:
            self._add_to_jobs(tiffs)
            self.open_jobs()
        return len(tiffs)

    def route_scan_outputs(self, paths):
        """Where finished scans go (issue #257, River R3).

        One scan is Convert's input, exactly as before
        (``on_scan_complete``). Several (a multi-exposure scan) wait in
        Jobs › Convert, with a toast: the window stays on Capture and the
        Jobs drawer stays closed. Returns the number of scans routed.
        """
        paths = [path for path in paths if path]
        if len(paths) == 1:
            self.on_scan_complete(paths[0])
        elif paths:
            self._add_to_jobs(paths)
            self.show_toast(SCANS_TO_JOBS_TOAST.format(count=len(paths)))
        return len(paths)

    def open_in_develop(self, paths) -> int:
        """Send TIFFs to Develop's Edit view and show it (issue #75, #257).

        Non-TIFFs are skipped with the same toasts
        ``handle_opened_files`` uses. Returns the number routed.
        """
        tiffs = self._tiffs_only(paths)
        if tiffs:
            self._open_in_edit_view(tiffs)
        return len(tiffs)

    #: The panes' older name for :meth:`open_in_develop`, kept until they
    #: stop calling it (#264 Library and Compare, #266 Convert).
    open_in_edit = open_in_develop

    def _open_in_edit_view(self, tiffs):
        self._pages["edit"].open_files(tiffs)
        self.reveal(self._pages["edit"])

    def show_toast(self, message):
        """Raise a brief, non-intrusive notification over the content.

        The window is the app's toast host (issue #255): every pane and
        the Preview window raise toasts through ``kit.show_toast``,
        which lands here. Plain text, never markup: toasts name files
        and errors (#219).
        """
        self._toast_overlay.add_toast(kit.make_toast(message))

    def report_scanner(self, state, words, detail=""):
        """Store the scanner's light in the session; the status bar shows it.

        The window is the host of ``kit.report_scanner``: the Scan page
        reports each check's answer here (issue #257, River R8).
        """
        self.session.set_scanner(state, words, detail)

    def report_activity(self, key, kind, text, running):
        """Store a long run's start, progress or end in the session.

        The window is the host of ``kit.report_activity``: each pane's
        run reports the sentence it already shows, and the status bar
        shows the newest run (issue #257).
        """
        self.session.report_activity(key, kind, text, running)
