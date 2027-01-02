"""Issue #176 — the loading overlay while the app starts.

GUI-wiring tests against the real ``StudioWindow`` (built without an
application, as in tests/test_shortcuts.py). Every startup probe is a
stub that waits on a ``threading.Event``, so each test decides when the
scanner, converter, 48/64-bit output, noise-reduction (issue #97) and
local-contrast (issue #180) checks answer. No test touches the scanner, the filmscan venv or an
installed converter.

Covers the issue's acceptance criteria: the window opens with the
overlay up while the checks are still blocked; no probe runs on the UI
thread; each check adds a "started" line and then its result line; the
overlay closes after the last check and not before; failed and hung
checks still close it; panes and their shortcuts are blocked only while
it is up, and it never covers the header, the switcher or the status
bar, whose navigation stays live (issue #257, River R6); the Scan pane's status row and Refresh, which keeps the scanner to
itself; the restored 48/64-bit depth; the converter rows and one probe
per converter; and the ``Gtk.Spinner`` fallback.

Issue: https://github.com/NRC2021/densilume/issues/176
Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    python3 -m unittest tests.test_loading_overlay -v
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

READY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041", model="Epson Perfection V550 Photo"
)
UNKNOWN_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041", model="Epson V550 unknown model"
)
ALL_DEPTHS = ("8", "16-gray", "48-rgb", "64-rgba")
#: Window actions that reach into a pane: they wait while the app starts.
PANE_ACTIONS = ("open-file", "scan", "preview", "export", "undo", "redo", "cancel")
#: Navigation stays live while the app starts (issue #257, River R6).
NAVIGATION_ACTIONS = (
    "workspace-1", "workspace-2", "workspace-3", "workspace-4", "jobs", "help", "close",
)
WORKSPACE_TITLES = ("Capture", "Library", "Develop", "Export")
NOISE_AVAILABLE = {"available": True, "engine": "cv2-nlmeans", "reason": None}
CONVERTERS = {
    "negpy": True,
    "darktable": True,
    "negative_vibes": False,
    "minilab": True,
    "filmscankit": False,
}


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def wait_until(predicate, timeout=5.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


def pump(seconds=0.05):
    """Pump the main loop for a while, whatever happens."""
    wait_until(lambda: False, timeout=seconds)


class Gate:
    """A stubbed probe that blocks until released, recording its threads."""

    def __init__(self, answer):
        self.answer = answer
        self.release = threading.Event()
        self.threads = []

    def probe(self, *args, **kwargs):
        self.threads.append(threading.current_thread())
        self.release.wait(5)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LoadingOverlayWindowTests(unittest.TestCase):
    """The overlay on the real window, with gated startup probes."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def setUp(self):
        import studio.denoise as denoise_module
        import studio.depth as depth_module
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module
        import studio.ui.scan_page as scan_module
        import studio.venv_worker as venv_worker_module
        from studio.settings import Settings
        from studio.ui.window import StudioWindow

        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-loading-overlay-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.settings_path = self.tmp / "settings.json"

        self.scanner_gate = Gate([READY_SCANNER])
        self.depth_gate = Gate(ALL_DEPTHS)
        self.converter_gate = Gate(None)
        self.noise_gate = Gate(NOISE_AVAILABLE)
        self.contrast_gate = Gate(True)
        self.converter_probes = []
        self.converter_threads = []
        self.gates = (
            self.scanner_gate,
            self.converter_gate,
            self.depth_gate,
            self.noise_gate,
            self.contrast_gate,
        )
        for gate in self.gates:
            self.addCleanup(gate.release.set)
        opencv_check = SimpleNamespace(run=self.contrast_gate.probe, get_answer=lambda: None)

        def fake_adapters():
            adapters = []
            for name, available in CONVERTERS.items():
                def is_available(name=name, available=available):
                    self.converter_probes.append(name)
                    self.converter_threads.append(threading.current_thread())
                    self.converter_gate.release.wait(5)
                    return available

                adapters.append(
                    SimpleNamespace(name=name, description=f"stub {name}", is_available=is_available)
                )
            return adapters

        for target, name, stub in (
            (scan_module, "list_scanners", self.scanner_gate.probe),
            (depth_module, "available_depths", self.depth_gate.probe),
            (convert_module, "get_all_adapters", fake_adapters),
            (queue_module, "get_all_adapters", fake_adapters),
            (denoise_module, "check", self.noise_gate.probe),
            (venv_worker_module, "opencv_check", opencv_check),
        ):
            patcher = mock.patch.object(target, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make_window(self, settings=None):
        settings = settings if settings is not None else self.Settings(path=self.settings_path)
        window = self.StudioWindow(settings=settings)
        self.addCleanup(window.destroy)
        return window

    def release_all(self):
        for gate in self.gates:
            gate.release.set()

    def messages(self, window):
        return window.get_loading_overlay().get_messages()

    # -- the overlay comes up at once and goes away at the end -------------

    def test_window_opens_with_the_overlay_while_the_checks_are_blocked(self):
        """Building the window does not wait for any check."""
        started = time.monotonic()
        window = self.make_window()
        self.assertLess(time.monotonic() - started, 3.0)

        overlay = window.get_loading_overlay()
        self.assertTrue(window.is_starting_up())
        self.assertIsInstance(overlay.get_parent(), self.Gtk.Overlay)
        self.assertIn("loading-scrim", overlay.get_css_classes())
        self.assertEqual(overlay.get_heading(), "Starting Lumenosity…")

        window.present()
        self.assertTrue(wait_until(lambda: len(self.messages(window)) == 5))
        pump()
        self.assertTrue(window.is_starting_up())
        self.assertEqual(
            self.messages(window),
            [
                ("started", "Looking for the scanner…"),
                ("started", "Checking the converters…"),
                ("started", "Checking 48/64-bit output support…"),
                ("started", "Checking noise reduction…"),
                ("started", "Checking local contrast…"),
            ],
        )

        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        self.assertIsNone(overlay.get_parent())

    def test_no_probe_runs_on_the_ui_thread(self):
        self.make_window()
        self.release_all()
        self.assertTrue(
            wait_until(
                lambda: self.scanner_gate.threads
                and self.depth_gate.threads
                and self.converter_threads
                and self.noise_gate.threads
                and self.contrast_gate.threads
            )
        )
        main = threading.main_thread()
        for thread in (
            self.scanner_gate.threads
            + self.depth_gate.threads
            + self.converter_threads
            + self.noise_gate.threads
            + self.contrast_gate.threads
        ):
            self.assertIsNot(thread, main)

    def test_results_follow_the_started_lines_in_arrival_order(self):
        window = self.make_window()
        self.assertTrue(wait_until(lambda: len(self.messages(window)) == 5))
        order = (
            (self.noise_gate, ("finished", "Noise reduction: edge-preserving (filmscan venv)")),
            (self.depth_gate, ("finished", "48/64-bit output: available")),
            (self.contrast_gate, ("finished", "Local contrast: CLAHE (filmscan venv)")),
            (self.scanner_gate, ("finished", "Scanner ready: Epson Perfection V550 Photo")),
            (self.converter_gate, ("finished", "Converters: 3 of 5 available")),
        )
        expected = list(self.messages(window))
        for gate, line in order:
            gate.release.set()
            self.assertTrue(wait_until(lambda line=line: line in self.messages(window)))
            expected.append(line)
            self.assertEqual(self.messages(window), expected)

    def test_overlay_closes_after_the_last_check_and_not_before(self):
        window = self.make_window()
        self.scanner_gate.release.set()
        self.depth_gate.release.set()
        self.noise_gate.release.set()
        self.contrast_gate.release.set()
        self.assertTrue(wait_until(lambda: len(self.messages(window)) == 9))
        pump()
        self.assertTrue(window.is_starting_up(), "one check is still running")

        self.converter_gate.release.set()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))

    def test_a_check_that_raises_still_closes_the_overlay(self):
        self.scanner_gate.answer = OSError("scanimage exploded (stubbed)")
        window = self.make_window()
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        self.assertIn(
            ("failed", "Scanner check failed: scanimage exploded (stubbed)"),
            self.messages(window),
        )
        scan = window._pages["scan"]
        self.assertEqual(scan._status_row.get_title(), "Scanner check failed")
        self.assertFalse(scan._scan_button.get_sensitive())
        # The rest of the app is usable.
        from studio.ui.convert_page import ConvertPage

        convert = window_support.show_home(window, ConvertPage)
        self.assertEqual(window.visible_workspace(), "develop")
        self.assertTrue(harness.is_usable(convert))

    def test_a_hung_check_times_out_and_the_overlay_closes(self):
        import studio.startup as startup_module

        with mock.patch.object(startup_module, "CHECK_DEADLINE_SECONDS", 0.2):
            window = self.make_window()
        self.converter_gate.release.set()
        self.depth_gate.release.set()
        self.noise_gate.release.set()
        self.contrast_gate.release.set()
        # The scanner gate is never released: the deadline answers for it.
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        self.assertIn(
            ("failed", "Scanner check failed: no answer after 0.2 s"), self.messages(window)
        )

    # -- nothing underneath works while the overlay is up ------------------

    def test_panes_and_shortcuts_are_blocked_only_while_loading(self):
        """The pane actions wait; navigation stays live (issue #257, River R6)."""
        from studio.ui.scan_page import ScanPage

        window = self.make_window()
        overlay = window.get_loading_overlay()
        scan = harness.find_instance(window, ScanPage)
        self.assertFalse(scan.is_sensitive())
        self.assertTrue(overlay.get_can_target())
        self.assertTrue(overlay.get_hexpand() and overlay.get_vexpand())
        for name in PANE_ACTIONS:
            self.assertFalse(window.lookup_action(name).get_enabled(), name)
        for name in NAVIGATION_ACTIONS:
            self.assertTrue(window.lookup_action(name).get_enabled(), name)

        # Navigation works while starting: Ctrl+3 shows Develop, Ctrl+J Jobs.
        window.activate_action("win.workspace-3", None)
        self.assertEqual(window.visible_workspace(), "develop")
        window.activate_action("win.jobs", None)
        self.assertTrue(window.is_jobs_open())
        window.activate_action("win.jobs", None)
        self.assertFalse(window.is_jobs_open())
        window.activate_action("win.workspace-1", None)
        self.assertEqual(window.visible_workspace(), "capture")

        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        self.assertTrue(scan.is_sensitive())
        for name in PANE_ACTIONS + NAVIGATION_ACTIONS:
            self.assertTrue(window.lookup_action(name).get_enabled(), name)
        window.activate_action("win.workspace-3", None)
        self.assertEqual(window.visible_workspace(), "develop")

    def test_overlay_never_covers_header_or_status_bar(self):
        """The header, the switcher, Jobs, Menu and the status bar stay out from under it."""
        from studio.ui.shell.status_bar import StatusBar

        window = self.make_window()
        host = window.get_loading_overlay().get_parent()
        covered = host.get_child()
        outside = [
            *(harness.find(window, "toggle-button", title) for title in WORKSPACE_TITLES),
            harness.find(window, "toggle-button", "Jobs"),
            harness.find(window, "button", "Menu"),
            harness.find_instance(window, StatusBar),
        ]
        for widget in outside:
            with self.subTest(widget=harness.accessible_name(widget) or type(widget).__name__):
                self.assertFalse(widget.is_ancestor(host), "it is under the loading overlay")
                self.assertTrue(harness.is_usable(widget), "it is not usable while starting")
        for cls in window_support.home_classes()[:-1]:  # every pane; not the Preview window
            with self.subTest(pane=cls.__name__):
                page = harness.find_instance(window, cls)
                self.assertTrue(page.is_ancestor(covered), "the pane is not under the overlay")
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))

    def test_the_overlay_blocks_pointer_clicks_on_the_panes(self):
        """A pick in the middle of the window lands on the overlay, not a pane."""
        window = self.make_window()
        window.present()
        content = window.get_loading_overlay().get_parent()
        self.assertTrue(wait_until(lambda: content.get_width() > 0))
        picked = content.pick(content.get_width() / 2, content.get_height() / 2, 0)
        overlay = window.get_loading_overlay()
        self.assertIsNotNone(picked)
        self.assertTrue(
            picked is overlay or picked.is_ancestor(overlay),
            f"the click landed on {picked!r}, below the overlay",
        )
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))

    # -- the Scan pane -----------------------------------------------------

    def test_scan_status_row_states_from_the_background_result(self):
        cases = (
            ([READY_SCANNER], "Epson Perfection V550 — Ready", True),
            ([UNKNOWN_SCANNER], "Scanner detected but not ready", False),
            ([], "No scanner detected", False),
        )
        for scanners, title, ready in cases:
            with self.subTest(title=title):
                self.scanner_gate.answer = scanners
                window = self.make_window()
                scan = window._pages["scan"]
                self.assertEqual(scan._status_row.get_title(), "Checking…")
                self.release_all()
                self.assertTrue(wait_until(lambda: not window.is_starting_up()))
                self.assertEqual(scan._status_row.get_title(), title)
                self.assertIs(scan._preview_button.get_sensitive(), ready)
                self.assertIs(scan._scan_button.get_sensitive(), ready)

    def test_refresh_runs_off_the_ui_thread(self):
        self.scanner_gate.answer = []
        window = self.make_window()
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        scan = window._pages["scan"]
        self.assertEqual(scan._status_row.get_title(), "No scanner detected")

        refresh_gate = Gate([READY_SCANNER])
        self.addCleanup(refresh_gate.release.set)
        import studio.ui.scan_page as scan_module

        with mock.patch.object(scan_module, "list_scanners", refresh_gate.probe):
            scan._refresh_button.emit("clicked")
            # The click returned at once: the probe is still blocked.
            self.assertTrue(scan.is_checking_scanner())
            self.assertEqual(scan._status_row.get_title(), "Checking…")
            self.assertFalse(scan._refresh_button.get_sensitive())
            scan._refresh_button.emit("clicked")  # a second click is ignored
            refresh_gate.release.set()
            self.assertTrue(wait_until(lambda: not scan.is_checking_scanner()))
        self.assertEqual(len(refresh_gate.threads), 1)
        self.assertIsNot(refresh_gate.threads[0], threading.main_thread())
        self.assertEqual(scan._status_row.get_title(), "Epson Perfection V550 — Ready")
        self.assertTrue(scan._refresh_button.get_sensitive())

    def test_refresh_holds_the_scanner_and_keeps_scanning_off(self):
        """Nothing can start a scan while Refresh's ``scanimage -L`` runs."""
        import studio.ui.scan_page as scan_module
        from studio import jobs

        window = self.make_window()
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        scan = window._pages["scan"]
        self.assertTrue(scan._scan_button.get_sensitive())  # ready at startup

        refresh_gate = Gate([READY_SCANNER])
        self.addCleanup(refresh_gate.release.set)
        with mock.patch.object(scan_module, "list_scanners", refresh_gate.probe), \
                mock.patch.object(scan_module, "scan_8bit") as scan_8bit:
            scan._refresh_button.emit("clicked")
            self.assertTrue(wait_until(lambda: bool(refresh_gate.threads)))
            self.assertTrue(jobs.SCANNER_LOCK.locked())
            self.assertTrue(scan.is_busy())
            self.assertFalse(scan._scan_button.get_sensitive())
            self.assertFalse(scan._preview_button.get_sensitive())
            window.activate_action("win.scan", None)  # Ctrl+S
            scan._on_scan(None)  # even straight past the button
            pump()
            self.assertFalse(scan._scan_running)
            refresh_gate.release.set()
            self.assertTrue(wait_until(lambda: not scan.is_checking_scanner()))
            pump()
        scan_8bit.assert_not_called()
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertTrue(scan._scan_button.get_sensitive())
        self.assertTrue(scan._preview_button.get_sensitive())

    def test_refresh_is_refused_while_something_scans(self):
        """A running scan here or a Scan Jobs run keeps Refresh off the scanner."""
        import studio.ui.scan_page as scan_module
        from studio import jobs

        window = self.make_window()
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        scan = window._pages["scan"]
        title = scan._status_row.get_title()

        refresh_gate = Gate([READY_SCANNER])
        refresh_gate.release.set()
        toasts = []
        with mock.patch.object(scan_module, "list_scanners", refresh_gate.probe), \
                mock.patch.object(window, "show_toast", toasts.append):
            scan._scan_running = True  # Start Scan is running
            try:
                scan._refresh_button.emit("clicked")
            finally:
                scan._scan_running = False
            self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))  # Scan Jobs
            try:
                scan._refresh_button.emit("clicked")
            finally:
                jobs.SCANNER_LOCK.release()
            pump()
        self.assertEqual(refresh_gate.threads, [])
        self.assertEqual(toasts, [scan_module.REFRESH_BUSY_TEXT] * 2)
        self.assertEqual(scan._status_row.get_title(), title)
        self.assertFalse(scan.is_checking_scanner())
        self.assertTrue(scan._refresh_button.get_sensitive())

    def test_a_ready_answer_never_turns_scanning_back_on_mid_scan(self):
        from studio import startup

        window = self.make_window()
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        scan = window._pages["scan"]
        scan._scan_running = True
        scan._scan_button.set_sensitive(False)
        scan._preview_button.set_sensitive(False)
        try:
            scan.apply_scanner_result(startup.create_scanner_check_result([READY_SCANNER]))
            self.assertEqual(scan._status_row.get_title(), "Epson Perfection V550 — Ready")
            self.assertFalse(scan._scan_button.get_sensitive())
            self.assertFalse(scan._preview_button.get_sensitive())
        finally:
            scan._scan_running = False
        scan._restore_scan_buttons()  # what the scan's completion does
        self.assertTrue(scan._scan_button.get_sensitive())

    def test_saved_deep_output_depth_is_restored_after_the_probe(self):
        settings = self.Settings(path=self.settings_path)
        settings.set("depth_index", 3)  # 64-bit RGBA
        window = self.make_window(settings=settings)
        scan = window._pages["scan"]
        self.assertEqual(scan._depth_ids, ["8", "16-gray"])
        self.assertEqual(scan._depth_id, "16-gray")  # clamped while unknown

        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        self.assertEqual(scan._depth_ids, list(ALL_DEPTHS))
        self.assertEqual(scan._depth_row.get_selected(), 3)
        self.assertEqual(scan._depth_id, "64-rgba")
        self.assertEqual(self.Settings(path=self.settings_path).get("depth_index"), 3)

    def test_without_the_venv_the_depth_list_stays_8_and_16_bit(self):
        self.depth_gate.answer = ("8", "16-gray")
        window = self.make_window()
        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        scan = window._pages["scan"]
        self.assertEqual(scan._depth_ids, ["8", "16-gray"])
        self.assertIn(("finished", "48/64-bit output: not available"), self.messages(window))

    # -- the converter rows ------------------------------------------------

    def test_converter_rows_and_one_probe_per_converter(self):
        window = self.make_window()
        convert = window._pages["convert"]
        queue = window._pages["queue"]
        for name, info in convert._adapter_rows.items():
            self.assertEqual(info["row"].get_subtitle(), f"{name} (checking…)")
            self.assertFalse(info["check"].get_sensitive())
            self.assertFalse(queue._adapter_checks[name].get_sensitive())

        self.release_all()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        self.assertEqual(sorted(self.converter_probes), sorted(CONVERTERS))

        for name, available in CONVERTERS.items():
            info = convert._adapter_rows[name]
            self.assertIs(info["available"], available)
            self.assertIs(info["check"].get_sensitive(), available)
            self.assertIs(info["check"].get_active(), available)
            self.assertEqual(
                info["row"].get_subtitle(), name + ("" if available else " (unavailable)")
            )
            check = queue._adapter_checks[name]
            self.assertIs(check.get_sensitive(), available)
            self.assertIs(check.get_active(), available and name in ("negpy", "darktable"))
        # Applying availability is not a user change: nothing was saved.
        saved = self.Settings(path=self.settings_path)
        self.assertFalse(saved.get("adapters"))
        self.assertFalse(saved.get("queue_adapters"))

    def test_failed_converter_check_shows_every_converter_unavailable(self):
        import studio.startup as startup_module

        with mock.patch.object(startup_module, "CHECK_DEADLINE_SECONDS", 0.2):
            window = self.make_window()
        self.scanner_gate.release.set()
        self.depth_gate.release.set()
        self.noise_gate.release.set()
        self.contrast_gate.release.set()
        self.assertTrue(wait_until(lambda: not window.is_starting_up()))
        self.assertIn(
            ("failed", "Converter check failed: no answer after 0.2 s"), self.messages(window)
        )
        for name, info in window._pages["convert"]._adapter_rows.items():
            self.assertFalse(info["check"].get_sensitive())
            self.assertEqual(info["row"].get_subtitle(), f"{name} (unavailable)")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LoadingOverlayWidgetTests(unittest.TestCase):
    """The overlay widget on its own: spinner choice and message rows."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def test_uses_adw_spinner_when_libadwaita_has_one(self):
        if not hasattr(self.Adw, "Spinner"):
            self.skipTest("this libadwaita has no Adw.Spinner (older than 1.6)")
        from studio.ui.loading_overlay import LoadingOverlay

        self.assertIsInstance(LoadingOverlay("Starting…").get_spinner(), self.Adw.Spinner)

    def test_falls_back_to_a_spinning_gtk_spinner(self):
        import studio.ui.loading_overlay as overlay_module

        with mock.patch.object(overlay_module, "Adw", SimpleNamespace()):
            overlay = overlay_module.LoadingOverlay("Starting…")
        spinner = overlay.get_spinner()
        self.assertIsInstance(spinner, self.Gtk.Spinner)
        self.assertTrue(spinner.get_spinning())

    def test_messages_keep_their_order_and_kind(self):
        from studio.ui.loading_overlay import LoadingOverlay

        overlay = LoadingOverlay("Starting…")
        overlay.add_message("started", "Looking for the scanner…")
        overlay.add_message("failed", "Scanner check failed: stubbed")
        self.assertEqual(
            overlay.get_messages(),
            [("started", "Looking for the scanner…"), ("failed", "Scanner check failed: stubbed")],
        )
        rows = []
        child = overlay._message_list.get_first_child()
        while child is not None:
            rows.append(child)
            child = child.get_next_sibling()
        self.assertEqual(len(rows), 2)
        self.assertIn("loading-message-failed", rows[1].get_css_classes())


if __name__ == "__main__":
    unittest.main()
