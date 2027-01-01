"""Main window for Densilume Studio.

GTK4/libadwaita shell with sidebar navigation and a Gtk.Stack for
content pages. Scan, Convert, and Export pages are functional;
Compare is wired to accept results; other pages are placeholders.

Once per start, ``StudioApp`` asks the window to check GitHub for a newer
release (issue #389, ADR-0014): see :meth:`StudioWindow.start_update_check`.
"""

import inspect
import threading
import traceback
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gio, GLib, Gtk

from . import kit
from .a11y import set_accessible_label
from .loading_overlay import LoadingOverlay
from . import screen_fit
from .scan_page import ScanPage, create_output_depth_probe, create_scanner_probe
from .convert_page import ConvertPage
from .export_page import ExportPage
from .calibration_page import CalibrationPage
from .library_page import LibraryPage
from .queue_page import QueuePage
from .compare_page import ComparePage
from .edit_page import EditPage
from .. import denoise, jobs, startup, update_check, venv_worker
from ..settings import Settings


#: The main window's opening size on a screen big enough for it. A
#: smaller screen makes it smaller (issue #406, ``screen_fit``).
DEFAULT_WIDTH = 1200
DEFAULT_HEIGHT = 800


# Page definitions: (id, title, icon_name). Icons are consistent
# ``*-symbolic`` names from the Adwaita icon theme (issue #56).
PAGES = [
    ("scan", "Scan", "scanner-symbolic"),
    ("library", "Library", "folder-pictures-symbolic"),
    ("convert", "Convert", "preferences-color-symbolic"),
    ("compare", "Compare", "zoom-fit-best-symbolic"),
    ("export", "Export", "document-save-symbolic"),
    ("queue", "Queue", "view-list-symbolic"),
    ("calibration", "Calibration", "color-select-symbolic"),
    ("edit", "Edit", "document-edit-symbolic"),
]


# Keyboard shortcuts (issue #8). SHORTCUT_ACCELS maps each window
# action to its key binding and is consumed by
# StudioWindow._install_accels; SHORTCUT_HELP_TEXT is shown verbatim
# by the F1 dialog. Every key appears at most once, so the shortcuts
# cannot conflict.
SHORTCUT_ACCELS = {
    "win.open-file": ["<primary>o"],
    "win.scan": ["<primary>s"],
    "win.preview": ["<primary>p"],
    "win.export": ["<primary>e"],
    **{
        f"win.page-{position}": [f"<primary>{position}"]
        for position in range(1, len(PAGES) + 1)
    },
    "win.cancel": ["Escape"],
    "win.help": ["F1"],
    "win.undo": ["<primary>z"],
    "win.redo": ["<primary><shift>z"],
}

SHORTCUT_HELP_HEADING = "Keyboard Shortcuts"
SHORTCUT_HELP_TEXT = (
    "Ctrl+O — Open a scan file in the Convert pane\n"
    "Ctrl+S — Start a scan\n"
    "Ctrl+P — Preview the scan\n"
    "Ctrl+E — Export the archive\n"
    "Ctrl+1 — Switch to the Scan pane\n"
    "Ctrl+2 — Switch to the Library pane\n"
    "Ctrl+3 — Switch to the Convert pane\n"
    "Ctrl+4 — Switch to the Compare pane\n"
    "Ctrl+5 — Switch to the Export pane\n"
    "Ctrl+6 — Switch to the Queue pane\n"
    "Ctrl+7 — Switch to the Calibration pane\n"
    "Ctrl+8 — Switch to the Edit pane\n"
    "Ctrl+Z — Undo the last settings change in the Edit pane\n"
    "Ctrl+Shift+Z — Redo the settings change you undid in the Edit pane\n"
    "Escape — Cancel the running conversion or queue (stops before the "
    "next conversion; the one already running finishes)\n"
    "F1 — Show this shortcut list"
)


# The update check (issue #389): the main menu's tickable item is this
# stateful window action, bound to the ``check_for_updates`` setting; the
# check itself runs on a daemon thread with this name.
UPDATE_ACTION = "check-for-updates"
UPDATE_THREAD_NAME = "update-check"


class StudioWindow(Adw.ApplicationWindow):
    """Main application window with sidebar navigation and content stack."""

    def __init__(self, settings=None, **kwargs):
        super().__init__(**kwargs)
        self.set_title("Densilume Studio")
        self.set_default_size(*screen_fit.fit_to_screen(DEFAULT_WIDTH, DEFAULT_HEIGHT))

        # User settings (issue #3): load once, share with every page.
        self.settings = settings if settings is not None else Settings()

        self._pages = {}
        self._last_scan_path = None
        self._last_convert_results = None
        #: The file the last conversion read: Export's original (#206).
        self._last_convert_input = None
        #: One shared queue of scan jobs (issue #103): the Preview
        #: window's "Add to Scan Jobs" lands here and the Queue pane
        #: runs it through ``studio.jobs.run_jobs``.
        self.scan_jobs = jobs.JobQueue()
        self._is_destroyed = False
        # The update check (issue #389): started at most once; its answer
        # is wanted until the setting is turned off; a newer release that
        # arrives during startup waits here for the loading screen to close.
        self._update_check_started = False
        self._update_answer_wanted = False
        self._pending_update = None
        self._shortcut_action_names = []
        self.connect("destroy", self._on_destroy)
        self._build_ui()
        self._start_startup_checks()

    def _build_ui(self):
        """Construct the window layout."""
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # A ToastOverlay hosts the layout so the window can raise
        # non-intrusive notifications, e.g. when "Open With" delivers
        # files the workflow cannot use (issue #14).
        self._toast_overlay = Adw.ToastOverlay()
        self._toast_overlay.set_child(root)
        self.set_content(self._toast_overlay)

        header = self._build_header()
        root.append(header)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        body.set_vexpand(True)
        self._body = body

        # The loading overlay (issue #176) is stacked over the sidebar
        # and panes while the startup checks run. The header bar stays
        # outside it, so the window can always be closed.
        self._content_overlay = Gtk.Overlay()
        self._content_overlay.set_child(body)
        self._content_overlay.set_vexpand(True)
        root.append(self._content_overlay)

        sidebar = self._build_sidebar()
        body.append(sidebar)

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)
        # Only the pane in view sets the window's minimum size (issue
        # #406). GTK's homogeneous default made the stack as wide as the
        # widest pane and as tall as the tallest, shown or not.
        self._stack.set_hhomogeneous(False)
        self._stack.set_vhomogeneous(False)
        self._stack.set_transition_type(Gtk.StackTransitionType.SLIDE_LEFT_RIGHT)
        body.append(self._stack)

        for page_id, title, icon in PAGES:
            page = self._build_page(page_id, title)
            self._stack.add_named(page, page_id)

        self._list_box.connect("row-selected", self._on_nav_selected)

        # Keyboard shortcuts (issue #8). Actions are window-scoped and
        # work with or without an attached application; the key
        # accelerators are attached separately, guarded on application
        # presence (tests build the window without one).
        self._install_shortcut_actions()
        self._install_accels()
        self._install_update_setting_action()

    # --- Startup checks and the loading overlay (issue #176) ---

    def _start_startup_checks(self):
        """Show the loading overlay and start the startup checks.

        The probes (:meth:`_build_startup_checks`) each run on their
        own worker thread (``studio.startup.StartupChecks``), so
        the main loop stays free and the desktop never sees a hung
        window. Until every check has reported, the overlay darkens the
        panes, the panes are insensitive and the shortcut actions are
        disabled.
        """
        self._loading_overlay = LoadingOverlay(startup.OVERLAY_HEADING)
        self._content_overlay.add_overlay(self._loading_overlay)
        self._body.set_sensitive(False)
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
        """Hand one check's final result to the panes that need it."""
        finished = event.kind == startup.EVENT_FINISHED
        if event.check_id == startup.CHECK_SCANNER:
            if finished:
                self._pages["scan"].apply_scanner_result(event.result)
            else:
                self._pages["scan"].apply_scanner_check_failure(event.text)
        elif event.check_id == startup.CHECK_CONVERTERS:
            # A failed check leaves no answer: every converter shows
            # as unavailable rather than guessing.
            availability = event.result if finished else {}
            self._pages["convert"].apply_adapter_availability(availability)
            self._pages["queue"].apply_adapter_availability(availability)
        elif event.check_id == startup.CHECK_OUTPUT_DEPTHS:
            if finished:
                self._pages["scan"].apply_output_depths(event.result)
        elif event.check_id == startup.CHECK_LOCAL_CONTRAST:
            # The Edit pane's panel was built before the answer was in.
            # The Preview window opens later and reads it for itself. A
            # failed check counts as no OpenCV: never promise CLAHE on it.
            self._pages["edit"].apply_local_contrast_check(
                finished and bool(event.result)
            )

    def _finish_startup(self):
        """Remove the overlay and give the panes and shortcuts back.

        A newer release found while the overlay was up is shown now
        (issue #389).
        """
        self._content_overlay.remove_overlay(self._loading_overlay)
        self._body.set_sensitive(True)
        self._set_shortcut_actions_enabled(True)
        pending, self._pending_update = self._pending_update, None
        if pending is not None and self.settings.get(update_check.SETTING):
            self._show_update_toast(pending)

    def is_starting_up(self):
        """True while the loading overlay is shown."""
        return self._loading_overlay.get_parent() is not None

    def get_loading_overlay(self):
        """The loading overlay widget (shown only while starting up)."""
        return self._loading_overlay

    def _set_shortcut_actions_enabled(self, enabled):
        """Enable or disable every window-scoped shortcut action.

        Only the shortcut actions: the main menu's update-check item
        stays usable while the loading screen is up (issue #389).
        """
        for name in self._shortcut_action_names:
            action = self.lookup_action(name)
            if isinstance(action, Gio.SimpleAction):
                action.set_enabled(enabled)

    def _on_destroy(self, window):
        """Drop late startup events and update answers once the window is gone."""
        self._is_destroyed = True
        self.settings.unlisten(self._on_setting_changed)

    def _build_header(self) -> Adw.HeaderBar:
        """Build the header bar with menu."""
        header = Adw.HeaderBar()

        menu_button = Gtk.MenuButton()
        menu_button.set_icon_name("open-menu-symbolic")
        menu_button.set_tooltip_text("Main menu")
        set_accessible_label(menu_button, "Main menu")

        menu_model = Gio.Menu()
        # A tickable item: its action is stateful (issue #389).
        section_updates = Gio.Menu()
        section_updates.append(update_check.MENU_LABEL, f"win.{UPDATE_ACTION}")
        menu_model.append_section(None, section_updates)
        section = Gio.Menu()
        section.append("About", "app.about")
        menu_model.append_section(None, section)
        section_quit = Gio.Menu()
        section_quit.append("Quit", "app.quit")
        menu_model.append_section(None, section_quit)

        menu_button.set_menu_model(menu_model)
        header.pack_end(menu_button)

        return header

    def _build_sidebar(self) -> Gtk.ListBox:
        """Build the navigation sidebar."""
        self._list_box = Gtk.ListBox()
        self._list_box.set_size_request(200, -1)
        self._list_box.add_css_class("navigation-sidebar")
        self._list_box.set_vexpand(True)

        self._nav_rows = {}
        for position, (page_id, title, icon) in enumerate(PAGES, start=1):
            row = self._build_nav_row(title, icon, position)
            self._list_box.append(row)
            self._nav_rows[page_id] = row

        self._list_box.select_row(self._nav_rows["scan"])

        return self._list_box

    def _build_nav_row(self, title: str, icon_name: str, position: int) -> Gtk.ListBoxRow:
        """Build a single navigation row for the sidebar."""
        row = Gtk.ListBoxRow()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(20)
        box.append(icon)

        label = Gtk.Label(label=title, halign=Gtk.Align.START, hexpand=True)
        box.append(label)

        row.set_child(box)

        row.set_tooltip_text(f"Switch to {title} (Ctrl+{position})")
        # The name begins with the words the row shows (issue #384).
        set_accessible_label(row, f"{title} pane")
        return row

    def _build_page(self, page_id: str, title: str) -> Gtk.Widget:
        """Build a content page — real pages for functional panes, placeholders for the rest."""
        settings = self.settings
        if page_id == "scan":
            page = ScanPage(settings=settings)
        elif page_id == "convert":
            page = ConvertPage(settings=settings)
        elif page_id == "export":
            page = ExportPage(settings=settings)
        elif page_id == "calibration":
            page = CalibrationPage()
        elif page_id == "library":
            page = LibraryPage(settings=settings)
        elif page_id == "queue":
            # The Queue pane runs the shared scan-job queue (issue
            # #103); its job-manager seam takes the queue as
            # ``job_queue`` (QueuePage's contract). A pane built before
            # that seam still builds, without the parameter.
            if "job_queue" in inspect.signature(QueuePage.__init__).parameters:
                page = QueuePage(settings=settings, job_queue=self.scan_jobs)
            else:
                page = QueuePage(settings=settings)
        elif page_id == "compare":
            page = ComparePage()
        elif page_id == "edit":
            page = EditPage(settings=settings)
        else:
            page = self._build_placeholder_page(title, page_id)

        self._pages[page_id] = page
        return page

    def _build_placeholder_page(self, title: str, page_id: str) -> Gtk.Box:
        """Build a placeholder for pages not yet implemented."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        page.set_margin_top(24)
        page.set_margin_bottom(24)
        page.set_margin_start(24)
        page.set_margin_end(24)
        page.set_valign(Gtk.Align.CENTER)
        page.set_halign(Gtk.Align.CENTER)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.set_halign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name("emblem-ok-symbolic")
        icon.add_css_class("page-title-icon")
        icon.set_pixel_size(24)
        header.append(icon)
        title_label = Gtk.Label(label=title)
        title_label.add_css_class("page-title")
        header.append(title_label)
        page.append(header)

        note = Gtk.Label()
        note.set_text("This section is on its way — nothing to see here yet.")
        note.add_css_class("dim-label")
        page.append(note)

        return page

    def _on_nav_selected(self, list_box, row):
        """Handle sidebar navigation selection."""
        if row is None:
            return
        for page_id, nav_row in self._nav_rows.items():
            if nav_row is row:
                self._stack.set_visible_child_name(page_id)
                break

    # --- Keyboard shortcuts (issue #8) ---

    def _install_shortcut_actions(self):
        """Register the window-scoped actions behind the shortcuts.

        Actions are activatable directly (window.activate_action) even
        when no Gtk.Application is attached; only the key bindings
        need one (see _install_accels).
        """
        handlers = [
            ("open-file", self._on_action_open_file),
            ("scan", self._on_action_scan),
            ("preview", self._on_action_preview),
            ("export", self._on_action_export),
            ("cancel", self._on_action_cancel),
            ("help", self._on_action_help),
            ("undo", self._on_action_undo),
            ("redo", self._on_action_redo),
        ]
        handlers.extend(
            (f"page-{position}", self._on_action_page)
            for position in range(1, len(PAGES) + 1)
        )
        for name, handler in handlers:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
            self._shortcut_action_names.append(name)

    def _install_accels(self):
        """Attach the key accelerators for the shortcut actions.

        Accelerators need the attached Gtk.Application (tests build
        the window without one and activate actions directly). The
        binding table is SHORTCUT_ACCELS.
        """
        app = self.get_application()
        if app is None:
            return
        for action_name, accels in SHORTCUT_ACCELS.items():
            app.set_accels_for_action(action_name, accels)

    def _on_action_open_file(self, action, param):
        """Ctrl+O — open a file into the Convert pane."""
        self._list_box.select_row(self._nav_rows["convert"])
        self._pages["convert"].choose_input()

    def _on_action_scan(self, action, param):
        """Ctrl+S — start a scan, only when the scanner is ready.

        The scan button's sensitivity is the existing readiness gate;
        it is never bypassed. A blocked attempt is not silent (issue
        #56): a toast explains why nothing happened.
        """
        self._list_box.select_row(self._nav_rows["scan"])
        scan_page = self._pages["scan"]
        if scan_page._scan_button.get_sensitive():
            scan_page._on_scan(None)
        else:
            self.show_toast("The scanner isn't ready yet — check the Scan pane")

    def _on_action_preview(self, action, param):
        """Ctrl+P — preview the scan, only when the preview is ready.

        The preview button's sensitivity is the readiness gate; it is
        never bypassed (same gating pattern as Ctrl+S).
        """
        self._list_box.select_row(self._nav_rows["scan"])
        scan_page = self._pages["scan"]
        if scan_page._preview_button.get_sensitive():
            scan_page._on_preview(None)
        else:
            self.show_toast("Preview needs a ready scanner — check the Scan pane")

    def _on_action_export(self, action, param):
        """Ctrl+E — export, only when the export button is ready."""
        self._list_box.select_row(self._nav_rows["export"])
        export_page = self._pages["export"]
        if export_page._export_button.get_sensitive():
            export_page._on_export(None)
        else:
            self.show_toast("Nothing to export yet — convert a scan first")

    def _on_action_page(self, action, param):
        """Ctrl+1..Ctrl+7 — select the numbered sidebar pane."""
        position = int(action.get_name().rsplit("-", 1)[1])
        if 1 <= position <= len(PAGES):
            page_id = PAGES[position - 1][0]
            self._list_box.select_row(self._nav_rows[page_id])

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
        """F1 — show the keyboard shortcut list (an ``Adw.AlertDialog``)."""
        kit.show_message(self, SHORTCUT_HELP_HEADING, SHORTCUT_HELP_TEXT)

    def _on_action_undo(self, action, param):
        """Ctrl+Z — undo the last settings change, Edit pane only."""
        if self._stack.get_visible_child_name() == "edit":
            self._pages["edit"].undo()

    def _on_action_redo(self, action, param):
        """Ctrl+Shift+Z — redo the settings change, Edit pane only."""
        if self._stack.get_visible_child_name() == "edit":
            self._pages["edit"].redo()

    # --- The update check (issue #389, ADR-0014) ---

    def _install_update_setting_action(self):
        """The main menu's tickable ``Check for New Versions at Startup``.

        A stateful window action bound to the ``check_for_updates``
        setting, which is the one truth: ticking the item writes the
        setting, and the item follows the setting (``Settings.listen``),
        so a later Preferences switch for it keeps the menu right. It is
        not a shortcut action, so it stays usable while the loading
        screen is up.
        """
        on = bool(self.settings.get(update_check.SETTING))
        action = Gio.SimpleAction.new_stateful(
            UPDATE_ACTION, None, GLib.Variant.new_boolean(on)
        )
        action.connect("change-state", self._on_update_item_changed)
        self.add_action(action)
        self._update_action = action
        self.settings.listen(self._on_setting_changed)

    def _on_update_item_changed(self, action, value):
        """The menu item was ticked or unticked: write the setting."""
        action.set_state(value)
        self.settings.set(update_check.SETTING, value.get_boolean())

    def _on_setting_changed(self, key, value):
        """Keep the menu item on the setting; turned off, drop a running check's answer."""
        if key != update_check.SETTING:
            return
        on = bool(value)
        if self._update_action.get_state().get_boolean() != on:
            self._update_action.set_state(GLib.Variant.new_boolean(on))
        if not on:
            self._update_answer_wanted = False
            self._pending_update = None

    def start_update_check(self):
        """Ask GitHub once, in the background, whether a newer release is out.

        ``StudioApp`` calls this when it builds its window, so the check
        runs once per start; building a window alone checks nothing. A
        second call does nothing, so opening more files into the running
        app never checks again. With ``check_for_updates`` off nothing is
        requested. The check is not one of the startup checks: it runs on
        its own daemon thread, so the loading screen never waits for it
        and it never holds up quitting; its result comes back through
        ``GLib.idle_add``. Returns the thread, or None when nothing was
        started.
        """
        if self._update_check_started or self._is_destroyed:
            return None
        self._update_check_started = True
        if not self.settings.get(update_check.SETTING):
            return None
        self._update_answer_wanted = True
        thread = threading.Thread(
            target=self._run_update_check, name=UPDATE_THREAD_NAME, daemon=True
        )
        thread.start()
        return thread

    def _run_update_check(self):
        """Worker thread: run the check and hand its result to the UI thread."""
        result = update_check.check_for_update()
        GLib.idle_add(self._on_update_check_result, result)

    def _on_update_check_result(self, result):
        """UI thread: one toast for a newer release; nothing otherwise.

        The answer is ignored when the window is gone or the setting was
        turned off while the check ran (even if it was turned on again).
        A newer release found during startup waits for the loading screen
        to close.
        """
        wanted = (
            self._update_answer_wanted
            and not self._is_destroyed
            and bool(self.settings.get(update_check.SETTING))
        )
        self._update_answer_wanted = False
        if wanted and result.is_newer:
            if self.is_starting_up():
                self._pending_update = result
            else:
                self._show_update_toast(result)
        return GLib.SOURCE_REMOVE

    def _show_update_toast(self, result):
        """``Version <version> is available`` with ``Open Release Page``.

        It stays until it is closed. The button opens the page built from
        the repository constant and the checked tag, never an address
        taken from GitHub's answer.
        """
        url = result.release_page_url
        self.show_toast(
            update_check.NEWER_TOAST_TEXT.format(version=result.version),
            button_label=update_check.RELEASE_PAGE_BUTTON,
            on_button=lambda: kit.open_uri(self, url),
            timeout=kit.TOAST_STAYS,
        )

    # --- Cross-page communication ---

    def on_scan_complete(self, scan_path):
        """Called by ScanPage — feeds the Convert page and remembers the path."""
        self._last_scan_path = scan_path
        convert_page = self._pages.get("convert")
        if convert_page and isinstance(convert_page, ConvertPage):
            convert_page.set_input_path(scan_path)

    def add_scan_job(self, job):
        """Queue one scan job from the Preview window (issue #103).

        The Preview window's "Add to Scan Jobs" button hands over one
        ``studio.jobs.ScanJob`` snapshot of its ticked exposures; the
        queue is shared with the Queue pane's scan-jobs mode. The
        confirmation is a toast on the main overlay, like every other
        cross-pane notice (issue #56).
        """
        self.scan_jobs.add(job)
        self.show_toast(f'Added "{job.name}" to Scan Jobs')

    def on_convert_complete(self, results, input_path=None):
        """Called by ConvertPage — feeds the Compare and Export pages.

        ``input_path`` is the file the conversion read. Export archives
        it as the original beside the chosen positive, never the last
        file scanned or opened, which may be a different frame
        (issue #206).
        """
        self._last_convert_results = results
        self._last_convert_input = input_path
        compare_page = self._pages.get("compare")
        if compare_page and hasattr(compare_page, "set_results"):
            # Register the selection callback BEFORE set_results, so the
            # output Compare auto-selects reaches Export too (#206).
            compare_page.selection_callback = self.on_compare_selection_changed
            compare_page.set_results(results)

    def on_compare_selection_changed(self, selected_path):
        """Called by ComparePage when the user picks an output — feeds Export."""
        export_page = self._pages.get("export")
        if export_page and isinstance(export_page, ExportPage):
            export_page.set_export_data(
                original_path=self._last_convert_input,
                selected_output=selected_path,
                adapter_results=self._last_convert_results,
            )

    def handle_opened_files(self, paths):
        """Route files opened via the file manager ("Open With").

        TIFF files only. A single TIFF feeds the Convert page (same path
        as a completed scan, so Export has the original); several TIFFs
        feed the Queue page. Files that are not TIFFs are skipped with
        a toast explaining why (issue #14). Returns the number of files
        routed.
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

        if not tiffs:
            return 0

        if len(tiffs) == 1:
            path = tiffs[0]
            self._last_scan_path = path
            self._pages["convert"].set_input_path(path)
            self._list_box.select_row(self._nav_rows["convert"])
        else:
            for path in tiffs:
                self._pages["queue"]._add_to_queue(path)
            self._list_box.select_row(self._nav_rows["queue"])
        return len(tiffs)

    def open_in_edit(self, paths) -> int:
        """Send TIFFs to the Edit pane and show it (issue #75).

        Non-TIFFs are skipped with the same toasts
        ``handle_opened_files`` uses (which keeps its own "Open With"
        routing untouched — decision E7). Returns the number routed.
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

        if not tiffs:
            return 0

        self._pages["edit"].open_files(tiffs)
        self._list_box.select_row(self._nav_rows["edit"])
        return len(tiffs)

    def show_toast(
        self, message, button_label=None, on_button=None, timeout=kit.TOAST_TIMEOUT_SECONDS
    ):
        """Raise a brief, non-intrusive notification over the content.

        The window is the app's toast host (issue #255): every pane and
        the Preview window raise toasts through ``kit.show_toast``,
        which lands here. Plain text, never markup: toasts name files
        and errors (#219). ``button_label``, ``on_button`` and
        ``timeout`` are as for ``kit.make_toast`` (issue #389).
        """
        self._toast_overlay.add_toast(
            kit.make_toast(
                message, button_label=button_label, on_button=on_button, timeout=timeout
            )
        )
