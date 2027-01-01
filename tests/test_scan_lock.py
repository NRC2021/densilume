"""Issue #183 — no two scans ever use the scanner at once.

``Start Scan`` and ``Preview`` in the Scan pane, and the preview
window's ``Test Scan`` and its ``Scan once, split into exposures``
session, hold ``jobs.SCANNER_LOCK`` for their whole scan: the same lock
the Queue's Scan Jobs run and the preview window's per-exposure session
hold. Whichever scan starts second is refused with
``jobs.SCANNER_BUSY_ERROR`` and scans nothing; the first finishes
normally and gives the lock back however it ends, before it reports
that it ended, so a click the moment it finishes finds the scanner free.

GUI-wiring tests on a real ``ScanPage`` and ``PreviewWindow`` (and, for
``Ctrl+S``, the real ``StudioWindow``). The scanner layer is always
stubbed: no test touches the scanner.

Issue: https://github.com/NRC2021/densilume/issues/183

Run from the repo root:

    python3 -m unittest tests.test_scan_lock -v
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

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

from tests.startup_support import stub_startup_probes, wait_for_startup  # noqa: E402

from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041",
    model="Epson Perfection V550 Photo",
)


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    import studio.acquire as acquire_module
    import studio.ui.preview_window as preview_module
    import studio.ui.scan_page as scan_module
    from studio import jobs
    from studio.settings import Settings
    from studio.ui.preview_window import PreviewWindow
    from studio.ui.scan_page import ScanPage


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


def make_exposure(**overrides):
    """An exposure dict exactly as PreviewCanvas.make_exposure builds it."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "multisample": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
    }
    exposure.update(overrides)
    return exposure


#: The callbacks a scan's worker hands to the main loop when the scan
#: has ended, one way or another.
SCAN_ENDINGS = {
    "_scan_complete",
    "_depth_scan_complete",
    "_scan_error",
    "_preview_done",
    "_preview_failed",
    "_test_scan_done",
    "_test_scan_failed",
    "_exposure_session_done",
}


class _GLibSpy:
    """Stands in for one module's ``GLib``.

    For every scan-ended callback handed to ``idle_add``, it records
    whether ``jobs.SCANNER_LOCK`` was still held at that moment. A scan
    must free the scanner BEFORE it reports that it ended, or a click on
    the finished scan can be turned away as busy. Everything else goes
    straight to the real ``GLib``.
    """

    def __init__(self, real, endings):
        self._real = real
        self._endings = endings

    def __getattr__(self, name):
        return getattr(self._real, name)

    def idle_add(self, function, *args, **kwargs):
        name = getattr(function, "__name__", "")
        if name in SCAN_ENDINGS:
            self._endings.append((name, jobs.SCANNER_LOCK.locked()))
        return self._real.idle_add(function, *args, **kwargs)


def preview_result(path):
    """What a successful ``acquire.preview_scan`` returns."""
    return {
        "exit_code": 0,
        "duration": 0.1,
        "output_path": str(path),
        "command": "stubbed preview",
        "file_size": Path(path).stat().st_size,
        "dpi": (400.0, 400.0),
        "dpi_tag": (400.0, 400.0),
        "requested_mm": (0.0, 0.0, 215.9, 297.18),
        "width": 40,
        "height": 30,
    }


class _GuiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk

    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-scan-lock-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # A test that fails half-way must never leave the lock held for
        # the tests after it.
        self.addCleanup(self._release_if_held)

        self.scan_calls = []
        self.preview_calls = []
        self.scan_release = threading.Event()
        self.scan_release.set()  # tests that need a running scan clear it
        self.addCleanup(self.scan_release.set)
        self.scan_error = None

        def fake_scan_8bit(output_path, **kwargs):
            self.scan_calls.append(output_path)
            self.scan_release.wait(5)
            if self.scan_error is not None:
                raise self.scan_error
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 30), (110, 120, 130)).save(path, format="TIFF")
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(path),
                "command": "stubbed scan",
                "file_size": path.stat().st_size,
            }

        def fake_preview_scan(output_path, **kwargs):
            self.preview_calls.append(output_path)
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 30), (90, 90, 90)).save(path, format="TIFF")
            return preview_result(path)

        for target, name, stub in (
            (scan_module, "list_scanners", lambda timeout=30: [HEALTHY_SCANNER]),
            (scan_module, "scan_8bit", fake_scan_8bit),
            (scan_module, "PREVIEW_FILE", self.tmp / "preview.tiff"),
            (acquire_module, "preview_scan", fake_preview_scan),
        ):
            patcher = mock.patch.object(target, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _release_if_held():
        if jobs.SCANNER_LOCK.locked():
            jobs.SCANNER_LOCK.release()

    def record_scan_endings(self, module):
        """[(callback name, lock still held?)] for each scan-ended report."""
        from gi.repository import GLib

        endings = []
        patcher = mock.patch.object(module, "GLib", _GLibSpy(GLib, endings))
        patcher.start()
        self.addCleanup(patcher.stop)
        return endings

    @staticmethod
    def refuse_new_threads(module):
        """Make ``module``'s next worker thread fail to start.

        The one realistic way a scan's setup can fail after it has
        taken the lock and before its worker owns it.
        """

        def refuse(*args, **kwargs):
            raise RuntimeError("can't start new thread")

        return mock.patch.object(module, "threading", SimpleNamespace(Thread=refuse))

    def assert_scan_jobs_are_turned_away(self):
        """A Scan Jobs run started now scans nothing and says it's busy."""
        frames = []
        job = jobs.ScanJob(
            name="roll",
            exposures=[make_exposure()],
            output={"dir": str(self.tmp / "jobs")},
        )
        with mock.patch.object(
            acquire_module, "scan_frame", lambda *a, **kw: frames.append(kw)
        ), mock.patch.object(
            acquire_module, "scan_frames", lambda *a, **kw: frames.append(kw)
        ):
            results = jobs.run_jobs([job])
        self.assertEqual(frames, [])  # nothing was scanned
        self.assertEqual([r["error"] for r in results], [jobs.SCANNER_BUSY_ERROR])

    def make_page(self):
        """A ScanPage in a plain window, with the scanner reported ready."""
        root = self.Gtk.Window()
        page = ScanPage(settings=Settings(path=self.tmp / "settings.json"))
        root.set_child(page)
        self.addCleanup(root.destroy)
        self.addCleanup(
            lambda: page._preview_window.destroy()
            if page._preview_window is not None
            else None
        )
        page.apply_scanner_result(scan_module.create_scanner_probe()())
        page._output_path = str(self.tmp / "scan.tiff")
        return page


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanPaneHoldsTheScannerLockTests(_GuiTestCase):
    """Start Scan and Preview share ``jobs.SCANNER_LOCK`` with Scan Jobs."""

    def test_start_scan_and_preview_are_refused_while_scan_jobs_hold_the_scanner(self):
        page = self.make_page()
        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))  # a Scan Jobs run
        try:
            page._on_scan(None)
            self.assertEqual(page._status_label.get_text(), jobs.SCANNER_BUSY_ERROR)
            page._status_label.set_text("")
            page._on_preview(None)
            self.assertEqual(page._status_label.get_text(), jobs.SCANNER_BUSY_ERROR)
            wait_until(lambda: False, timeout=0.1)
            self.assertFalse(page.is_busy())
            self.assertTrue(page._scan_button.get_sensitive())  # nothing started
        finally:
            jobs.SCANNER_LOCK.release()
        self.assertEqual(self.scan_calls, [])
        self.assertEqual(self.preview_calls, [])

    def test_scan_jobs_are_refused_while_start_scan_runs(self):
        page = self.make_page()
        self.scan_release.clear()  # the scan blocks until released
        page._on_scan(None)
        self.assertTrue(wait_until(lambda: bool(self.scan_calls)))
        self.assertTrue(jobs.SCANNER_LOCK.locked())
        self.assert_scan_jobs_are_turned_away()

        self.scan_release.set()
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertFalse(jobs.SCANNER_LOCK.locked())

    def test_the_lock_is_released_after_a_scan_however_it_ends(self):
        page = self.make_page()
        page._on_scan(None)  # succeeds
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertIn("Scan complete", page._status_label.get_text())

        self.scan_error = acquire_module.AcquisitionError("stub failure")
        page._on_scan(None)  # fails
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        # Issue #255: a failure is the pane's banner, with its next step.
        self.assertEqual(
            harness.banner_texts(page),
            [f"Scan failed: stub failure. {scan_module.SCAN_FAILED_NEXT_STEP}"],
        )

        # An unexpected error gives the lock back too, and is reported
        # like any other failure: the page never stays busy.
        self.scan_error = RuntimeError("unexpected")
        page._on_scan(None)
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertEqual(
            harness.banner_texts(page),
            [f"Scan failed: unexpected. {scan_module.SCAN_FAILED_NEXT_STEP}"],
        )
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertEqual(len(self.scan_calls), 3)

    def test_a_scan_or_preview_that_cannot_start_frees_the_scanner(self):
        page = self.make_page()
        with self.refuse_new_threads(scan_module):
            page._on_scan(None)
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertFalse(page.is_busy())
        self.assertEqual(
            harness.banner_texts(page),
            [
                "Scan failed: can't start new thread. "
                + scan_module.SCAN_FAILED_NEXT_STEP
            ],
        )
        self.assertTrue(page._scan_button.get_sensitive())

        with self.refuse_new_threads(scan_module):
            page._on_preview(None)
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertFalse(page.is_busy())
        preview_error = (
            "Preview scan failed: can't start new thread. "
            + scan_module.SCAN_FAILED_NEXT_STEP
        )
        self.assertEqual(harness.banner_texts(page), [preview_error])
        self.assertEqual(self.scan_calls, [])
        self.assertEqual(self.preview_calls, [])

        page._on_scan(None)  # the scanner is free for the next scan
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertIn("Scan complete", page._status_label.get_text())
        # The new scan cleared the scan's error, never the preview's.
        self.assertEqual(harness.banner_texts(page), [preview_error])
        harness.close_banner(page)
        self.assertEqual(harness.banner_texts(page), [])

    def test_the_lock_is_held_during_a_preview_and_released_after(self):
        page = self.make_page()
        held = []
        original = acquire_module.preview_scan

        def recording_preview(output_path, **kwargs):
            held.append(jobs.SCANNER_LOCK.locked())
            return original(output_path, **kwargs)

        with mock.patch.object(acquire_module, "preview_scan", recording_preview):
            page._on_preview(None)
            self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertEqual(held, [True])
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        page._on_scan(None)  # the next scan can start
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertEqual(len(self.scan_calls), 1)

    def test_the_page_hears_a_scan_ended_only_once_the_scanner_is_free(self):
        endings = self.record_scan_endings(scan_module)
        page = self.make_page()
        page._on_scan(None)  # succeeds
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.scan_error = acquire_module.AcquisitionError("stub failure")
        page._on_scan(None)  # fails
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        page._on_preview(None)
        self.assertTrue(wait_until(lambda: not page.is_busy()))
        self.assertEqual(
            endings,
            [
                ("_scan_complete", False),
                ("_scan_error", False),
                ("_preview_done", False),
            ],
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowHoldsTheScannerLockTests(_GuiTestCase):
    """Test Scan and the split session share the lock with Scan Jobs.

    The preview window's ``is_busy()`` sees its own scans and the Scan
    pane's, but not a Queue Scan Jobs run: only the lock keeps them
    apart.
    """

    #: Three mm boxes whose union is (10, 10, 46, 50) mm.
    THREE_BOXES = (
        (10.0, 10.0, 20.0, 15.0),
        (40.5, 10.0, 15.5, 15.0),
        (10.0, 40.25, 30.0, 19.75),
    )

    def setUp(self):
        super().setUp()
        self.frame_calls = []
        self.frame_release = threading.Event()
        self.frame_release.set()  # tests that need a running scan clear it
        self.addCleanup(self.frame_release.set)
        self.frame_error = None
        self.routed = []

        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.frame_calls.append(tuple(area_mm))
            self.frame_release.wait(5)
            if self.frame_error is not None:
                raise self.frame_error
            size = (
                max(1, int(round(float(area_mm[2]) * resolution / 25.4))),
                max(1, int(round(float(area_mm[3]) * resolution / 25.4))),
            )
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", size, (100, 120, 140)).save(path, format="TIFF")
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": path.stat().st_size,
                "clamped": False,
            }

        for target, name, stub in (
            (acquire_module, "scan_frame", fake_scan_frame),
            (preview_module, "TEST_SCAN_CAPTURE", self.tmp / "test_scan_capture.tiff"),
            (preview_module, "TEST_SCAN_RESULT", self.tmp / "scan_test.tiff"),
        ):
            patcher = mock.patch.object(target, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _make_window(self):
        threads_before = gui_harness.running_threads()
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            on_scan_completed=self.routed.append,
        )
        self.addCleanup(window.destroy)
        self.addCleanup(
            lambda: window._test_window.destroy()
            if window._test_window is not None
            else None
        )
        # The live preview's debounced render lands before the window
        # goes, never in a later test (#403).
        self.addCleanup(gui_harness.finish_work, self, threads_before, debounce=True)
        window.set_scan_config(
            {
                "resolution": 254,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
                "batch_name": "",
            }
        )
        return window

    def make_test_scan_window(self):
        """A window with one drawn exposure, selected, for Test Scan."""
        window = self._make_window()
        window._preview_image = Image.new("RGB", (500, 300), (120, 110, 100))
        window._canvas.set_preview(None, (500, 300), (200.0, 200.0))
        window._canvas.zoom_fit()
        window._on_add_exposure(None)  # adds the exposure and selects it
        return window

    def make_split_window(self):
        """A window with three ticked exposures and the split option on."""
        window = self._make_window()
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        window._canvas.set_exposures(
            [make_exposure(mm=box) for box in self.THREE_BOXES]
        )
        window._split_check.set_active(True)
        return window

    # -- Test Scan --------------------------------------------------------

    def test_test_scan_is_refused_while_scan_jobs_hold_the_scanner(self):
        window = self.make_test_scan_window()
        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))  # a Scan Jobs run
        try:
            window._test_scan_button.emit("clicked")
            wait_until(lambda: False, timeout=0.1)
            self.assertEqual(window._status_label.get_text(), jobs.SCANNER_BUSY_ERROR)
            self.assertFalse(window._test_running)
            self.assertTrue(window._test_scan_button.get_sensitive())
        finally:
            jobs.SCANNER_LOCK.release()
        self.assertEqual(self.frame_calls, [])

    def test_scan_jobs_are_refused_while_a_test_scan_runs(self):
        window = self.make_test_scan_window()
        self.frame_release.clear()  # the capture blocks until released
        window._test_scan_button.emit("clicked")
        self.assertTrue(wait_until(lambda: bool(self.frame_calls)))
        self.assertTrue(jobs.SCANNER_LOCK.locked())
        self.assert_scan_jobs_are_turned_away()

        self.frame_release.set()
        self.assertTrue(wait_until(lambda: not window._test_running))
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertIn("Test scan ready", window._status_label.get_text())

    def test_the_lock_is_released_after_a_failed_test_scan(self):
        window = self.make_test_scan_window()
        self.frame_error = acquire_module.AcquisitionError("stub failure")
        window._test_scan_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not window._test_running))
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        [banner] = harness.banner_texts(window)
        self.assertIn("Test scan failed", banner)
        self.assertEqual(len(self.frame_calls), 1)

    def test_a_test_scan_that_cannot_start_frees_the_scanner(self):
        window = self.make_test_scan_window()
        with self.refuse_new_threads(preview_module):
            window._test_scan_button.emit("clicked")
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertFalse(window._test_running)
        self.assertEqual(
            harness.banner_texts(window),
            [
                "Test scan failed: can't start new thread. "
                + preview_module.SCAN_FAILED_NEXT_STEP
            ],
        )
        self.assertTrue(window._test_scan_button.get_sensitive())
        self.assertEqual(self.frame_calls, [])

        window._test_scan_button.emit("clicked")  # the scanner is free again
        self.assertTrue(wait_until(lambda: not window._test_running))
        self.assertIn("Test scan ready", window._status_label.get_text())

    # -- Scan once, split into exposures ---------------------------------

    def test_a_split_session_scans_nothing_while_scan_jobs_hold_the_scanner(self):
        window = self.make_split_window()
        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))  # a Scan Jobs run
        try:
            window._scan_exposures_button.emit("clicked")
            self.assertTrue(wait_until(lambda: not window._session_running))
        finally:
            jobs.SCANNER_LOCK.release()
        self.assertEqual(self.frame_calls, [])
        # Exactly the line docs/USER_MANUAL.md quotes.
        self.assertEqual(
            window._status_label.get_text(),
            "No exposures were scanned; 3 of 3 exposure(s) failed — "
            f"exposure 1: {jobs.SCANNER_BUSY_ERROR}",
        )
        self.assertEqual(self.routed, [])

    def test_scan_jobs_are_refused_while_a_split_session_scans(self):
        window = self.make_split_window()
        self.frame_release.clear()  # the one capture blocks until released
        window._scan_exposures_button.emit("clicked")
        self.assertTrue(wait_until(lambda: bool(self.frame_calls)))
        self.assertTrue(jobs.SCANNER_LOCK.locked())
        self.assert_scan_jobs_are_turned_away()

        self.frame_release.set()
        self.assertTrue(wait_until(lambda: not window._session_running))
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertEqual(len(self.frame_calls), 1)
        self.assertIn(
            "one capture was split into 3 files", window._status_label.get_text()
        )

    def test_the_lock_is_released_after_a_failed_split_capture(self):
        window = self.make_split_window()
        self.frame_error = acquire_module.AcquisitionError("stub failure")
        window._scan_exposures_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not window._session_running))
        self.assertFalse(jobs.SCANNER_LOCK.locked())
        self.assertIn("session error: stub failure", window._status_label.get_text())
        self.assertEqual(len(self.frame_calls), 1)

    # -- every scan frees the scanner before it reports the end ---------

    def test_the_window_hears_a_scan_ended_only_once_the_scanner_is_free(self):
        endings = self.record_scan_endings(preview_module)
        window = self.make_test_scan_window()
        window._test_scan_button.emit("clicked")  # succeeds
        self.assertTrue(wait_until(lambda: not window._test_running))
        self.frame_error = acquire_module.AcquisitionError("stub failure")
        window._test_scan_button.emit("clicked")  # fails
        self.assertTrue(wait_until(lambda: not window._test_running))

        session = self.make_split_window()
        session._scan_exposures_button.emit("clicked")  # the capture fails
        self.assertTrue(wait_until(lambda: not session._session_running))
        self.frame_error = None
        session._scan_exposures_button.emit("clicked")  # succeeds
        self.assertTrue(wait_until(lambda: not session._session_running))

        # The per-exposure session's safety net reports the same way.
        session._split_check.set_active(False)
        with mock.patch.object(
            jobs, "_run_exposure", side_effect=RuntimeError("stub crash")
        ):
            session._scan_exposures_button.emit("clicked")
            self.assertTrue(wait_until(lambda: not session._session_running))
        self.assertIn("session error: stub crash", session._status_label.get_text())

        self.assertEqual(
            endings,
            [
                ("_test_scan_done", False),
                ("_test_scan_failed", False),
                ("_exposure_session_done", False),
                ("_exposure_session_done", False),
                ("_exposure_session_done", False),
            ],
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CtrlSWhileScanJobsRunTests(_GuiTestCase):
    """``Ctrl+S`` on the real window is refused while Scan Jobs scan."""

    def test_ctrl_s_starts_no_scan_while_the_lock_is_held(self):
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module
        from studio.ui.window import StudioWindow

        def fake_adapters():  # no converter probe ever runs a real tool
            return [
                SimpleNamespace(name=name, description=f"stub {name}", is_available=lambda: True)
                for name in ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")
            ]

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)
        stub_startup_probes(self, scanners=[HEALTHY_SCANNER])
        settings = Settings(path=self.tmp / "settings.json")
        # The Library lists an empty scratch folder, never the user's
        # ~/Pictures: the window must not depend on what that holds.
        library = self.tmp / "library"
        library.mkdir()
        settings.set("library_dir", str(library))
        window = StudioWindow(settings=settings)
        self.addCleanup(window.destroy)
        self.assertTrue(wait_for_startup(window))
        scan = window._pages["scan"]
        self.assertTrue(scan._scan_button.get_sensitive())

        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))  # a Scan Jobs run
        try:
            window.activate_action("win.scan", None)
            wait_until(lambda: False, timeout=0.1)
            self.assertFalse(scan.is_busy())
            self.assertEqual(scan._status_label.get_text(), jobs.SCANNER_BUSY_ERROR)
        finally:
            jobs.SCANNER_LOCK.release()
        self.assertEqual(self.scan_calls, [])


if __name__ == "__main__":
    unittest.main()
