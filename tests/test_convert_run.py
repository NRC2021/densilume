"""Issue #211 — the Convert pane runs its converters one at a time.

With several converters ticked, Convert used to start them all at once
and wrap up as soon as the LAST-LISTED one reported: "Done — 1/5",
Convert clickable again, and only that one result handed to Compare.
Escape could not stop anything (every converter had already started),
and a scan folder that can't be written froze the pane greyed out.

GUI tests against the real window (skipped without a display):

1. ``ConvertRunTests`` — five stub converters, each held by its own
   ``threading.Event`` so the test decides who finishes when:
   - the last-listed converter is released first, then the rest in
     reverse order; "Done" appears only after all five reported, the
     count is right, and Compare gets all five results;
   - Escape after the first converter starts: no further converter
     starts, the status says how many ran, and the pane is usable;
2. ``ReadOnlyFolderTests`` — a scan in a read-only folder (chmod 0o555)
   shows an error and leaves Convert clickable, for both `Convert` and
   `Convert Selected Frames`; a converter whose own folder can't be
   made becomes an error row and the run goes on.

Adapters are stubbed (``get_all_adapters``, ``run_with_recovery``), the
scanner probe is stubbed, and every test byte-compares the scan
afterwards (originals are never modified). No real converter tool and
no scanner is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/211
Issue: https://github.com/NRC2021/densilume/issues/255 (wording, banners)

Run from the repo root:

    python3 -m unittest tests.test_convert_run -v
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

from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The five stub converters, in row order (the real adapters' names).
NAMES = ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")

#: The stub converter that reports a failed run, so the count means
#: something: a correct run ends "Done — 4 of 5 converters finished, 1
#: failed" (the wording of issue #255).
FAILING = "darktable"

#: What the pane says once all five ran (issue #255's wording).
DONE_4_OF_5 = "Done — 4 of 5 converters finished, 1 failed"


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-convert-run-", dir=_SCRATCH_BASE)
    ).resolve()


def fake_adapters():
    """Adapter stand-ins — the installed converter tools are never read."""
    return [
        SimpleNamespace(
            name=name,
            description=f"stub {name}",
            is_available=lambda: True,
        )
        for name in NAMES
    ]


class GatedConverters:
    """A ``run_with_recovery`` stand-in: one Event per converter.

    A converter's run starts (it is recorded in ``started``) and then
    blocks until the test sets its gate, so the test controls the order
    in which converters finish. ``max_running`` records how many ran at
    the same moment.
    """

    def __init__(self, names):
        self.gates = {name: threading.Event() for name in names}
        self.started = []
        self.running = 0
        self.max_running = 0
        self._lock = threading.Lock()

    def open_all(self):
        for gate in self.gates.values():
            gate.set()

    def __call__(self, adapter, input_path, out_dir, options=None):
        with self._lock:
            self.started.append(adapter.name)
            self.running += 1
            self.max_running = max(self.max_running, self.running)
        try:
            if not self.gates[adapter.name].wait(10.0):
                raise RuntimeError(f"test gate for {adapter.name} never opened")
        finally:
            with self._lock:
                self.running -= 1
        failed = adapter.name == FAILING
        return SimpleNamespace(
            exit_code=1 if failed else 0,
            outputs=[],
            warnings=["stub failure"] if failed else [],
            image_stats={},
            duration_seconds=0.1,
        )


def pump_until(predicate, timeout=10.0):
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


def pump_for(seconds):
    """Pump the main loop for a while, letting idle callbacks run."""
    pump_until(lambda: False, timeout=seconds)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class _ConvertRunTestCase(unittest.TestCase):
    """Display canary plus the shared fixture: a window, a scan, stubs."""

    @classmethod
    def setUpClass(cls):
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")

    def setUp(self):
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module

        self.convert_module = convert_module
        # Registered first, so it runs last: after any chmod is undone.
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.fake = GatedConverters(NAMES)
        self.addCleanup(self.fake.open_all)  # never leave a worker blocked
        patcher = mock.patch.object(
            convert_module, "run_with_recovery", side_effect=self.fake
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_window(self):
        """Build the full window and wait for its startup checks."""
        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)  # also stubs the scanner probe
        window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(window.destroy)
        self.assertTrue(wait_for_startup(window), "startup never finished")

        # Record what Compare is handed, copied at the moment of the call.
        self.completed = []
        original = window.on_convert_complete

        def record(results, input_path=None):
            self.completed.append(dict(results))
            original(results, input_path=input_path)

        window.on_convert_complete = record

        # The window is the toast host (issue #255): record what it shows.
        self.toasts = []
        original_toast = window.show_toast

        def record_toast(title):
            self.toasts.append(title)
            original_toast(title)

        window.show_toast = record_toast
        return window

    def make_scan(self, folder):
        """A small TIFF scan in ``folder``; its bytes are checked later."""
        folder.mkdir(parents=True, exist_ok=True)
        scan = folder / "scan.tiff"
        Image.new("RGB", (64, 48), (120, 90, 60)).save(scan)
        before = scan.read_bytes()
        self.addCleanup(
            lambda: self.assertEqual(
                scan.read_bytes(), before, "the scan was modified"
            )
        )
        return scan

    def convert_page(self, window, scan):
        # Show the Convert pane: its banner is seen only there.
        from studio.ui.convert_page import ConvertPage

        convert = window_support.show_home(window, ConvertPage)
        convert.set_input_path(str(scan))
        self.assertEqual(convert._get_selected_adapters(), list(NAMES))
        self.assertTrue(convert._convert_button.get_sensitive())
        return convert


class ConvertRunTests(_ConvertRunTestCase):
    """Done waits for every converter; Escape stops between them."""

    def test_done_waits_for_every_converter(self):
        """Last-listed released first: Done only after all five, 4/5."""
        window = self.make_window()
        convert = self.convert_page(window, self.make_scan(self.tmp / "scans"))
        rows_before = len(convert._result_rows)

        convert._convert_button.emit("clicked")
        self.assertTrue(convert._converting)
        self.assertFalse(convert._convert_button.get_sensitive())

        # Release the converters last-listed first. Until the last
        # gate opens, the run must still be going and say nothing of
        # "Done", and Compare must have been handed nothing.
        release_order = list(reversed(NAMES))
        for name in release_order[:-1]:
            self.fake.gates[name].set()
            pump_for(0.25)
            label = convert._progress_label.get_text()
            self.assertTrue(
                convert._converting,
                f"the run ended after releasing {name}: {label!r}",
            )
            self.assertNotIn("Done", label)
            self.assertEqual(self.completed, [])

        self.fake.gates[release_order[-1]].set()
        self.assertTrue(pump_until(lambda: not convert._converting))
        pump_for(0.25)  # any straggler callback would land here

        self.assertEqual(convert._progress_label.get_text(), DONE_4_OF_5)
        self.assertIn(DONE_4_OF_5, self.toasts)
        # The failed converter raises the pane's banner (issue #255).
        self.assertEqual(
            harness.banner_texts(convert),
            [f"{FAILING} failed. {self.convert_module.CONVERSION_FAILED_NEXT_STEP}"],
        )
        # One converter at a time, in row order.
        self.assertEqual(self.fake.started, list(NAMES))
        self.assertEqual(self.fake.max_running, 1)
        # Compare is handed every result, once.
        self.assertEqual(len(self.completed), 1)
        self.assertEqual(set(self.completed[0]), set(NAMES))
        self.assertEqual(self.completed[0][FAILING]["status"], "fail")
        self.assertEqual(len(convert._result_rows) - rows_before, 5)
        # The pane is ready again.
        self.assertIsNone(convert._convert_batch)
        self.assertTrue(convert._convert_button.get_sensitive())
        self.assertFalse(convert._progress_bar.get_visible())

    def test_escape_stops_between_converters(self):
        """Escape during the first: nothing else starts; the status says so."""
        window = self.make_window()
        scan_dir = self.tmp / "scans"
        convert = self.convert_page(window, self.make_scan(scan_dir))

        convert._convert_button.emit("clicked")
        self.assertTrue(pump_until(lambda: self.fake.started))
        pump_for(0.25)  # give any wrongly started converter time to show
        self.assertEqual(self.fake.started, ["negpy"])

        window.activate_action("win.cancel", None)  # Escape
        self.assertTrue(convert._stop_requested)
        self.assertTrue(convert._converting, "the converter in flight finishes")

        self.fake.open_all()
        self.assertTrue(pump_until(lambda: not convert._converting))
        pump_for(0.25)

        self.assertEqual(self.fake.started, ["negpy"])
        stopped = (
            "Stopped — 1 of 5 converters finished. "
            "The converter already running finished first."
        )
        self.assertEqual(convert._progress_label.get_text(), stopped)
        self.assertIn(stopped, self.toasts)
        self.assertEqual(harness.banner_texts(convert), [])  # nothing failed
        # Compare is handed what ran — the one converter.
        self.assertEqual([set(r) for r in self.completed], [{"negpy"}])
        # No folder for the converters that never started.
        converted = scan_dir / "scan_converted"
        self.assertEqual(sorted(p.name for p in converted.iterdir()), ["negpy"])

        # The pane is usable again: a second run goes to the end.
        self.assertIsNone(convert._convert_batch)
        self.assertFalse(convert._progress_bar.get_visible())
        self.assertTrue(convert._convert_button.get_sensitive())
        convert._convert_button.emit("clicked")
        self.assertTrue(pump_until(lambda: not convert._converting))
        self.assertEqual(convert._progress_label.get_text(), DONE_4_OF_5)
        self.assertEqual(self.fake.started, ["negpy", *NAMES])


@unittest.skipIf(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    "root writes into read-only folders, so nothing would fail",
)
class ReadOnlyFolderTests(_ConvertRunTestCase):
    """A folder that can't be written ends with an error, pane ready."""

    def make_locked_scan(self):
        """A scan in a read-only folder; permissions restored at cleanup."""
        locked = self.tmp / "locked"
        scan = self.make_scan(locked)
        os.chmod(locked, 0o555)
        self.addCleanup(os.chmod, locked, 0o755)
        return locked, scan

    def assert_pane_ready(self, convert):
        self.assertFalse(convert._converting)
        self.assertIsNone(convert._convert_batch)
        self.assertIsNone(convert._frame_batch)
        self.assertFalse(convert._progress_bar.get_visible())
        self.assertTrue(convert._convert_button.get_sensitive())

    def test_convert_in_a_read_only_folder_shows_an_error(self):
        """Convert: an error banner; Convert clickable; nothing runs."""
        window = self.make_window()
        locked, scan = self.make_locked_scan()
        convert = self.convert_page(window, scan)
        self.fake.open_all()

        convert._convert_button.emit("clicked")
        pump_for(0.25)

        output_base = locked / "scan_converted"
        # Issue #255: the error is a banner with its next step.
        [banner] = harness.banner_texts(convert)
        self.assertTrue(
            banner.startswith(
                f"Conversion not started — can't create {output_base}: "
            ),
            banner,
        )
        self.assertTrue(
            banner.endswith(self.convert_module.FOLDER_FAILED_NEXT_STEP), banner
        )
        self.assertEqual(convert._progress_label.get_text(), "")
        self.assert_pane_ready(convert)
        self.assertEqual(self.fake.started, [])
        self.assertEqual(self.completed, [])
        self.assertFalse(output_base.exists())

    def test_frames_in_a_read_only_folder_shows_an_error(self):
        """Convert Selected Frames: the same error, the same ready pane."""
        window = self.make_window()
        locked, scan = self.make_locked_scan()
        convert = self.convert_page(window, scan)
        convert._show_frames_result(
            {
                "frames": [{"x0": 0, "y0": 0, "x1": 32, "y1": 48}],
                "axis": "horizontal",
            }
        )
        self.assertTrue(convert._frames_convert_button.get_sensitive())
        self.fake.open_all()

        convert._frames_convert_button.emit("clicked")
        pump_for(0.25)

        frames_dir = locked / "scan_frames"
        [banner] = harness.banner_texts(convert)
        self.assertTrue(
            banner.startswith(f"Frames not converted — can't create {frames_dir}: "),
            banner,
        )
        self.assertTrue(
            banner.endswith(self.convert_module.FOLDER_FAILED_NEXT_STEP), banner
        )
        self.assert_pane_ready(convert)
        self.assertTrue(convert._frames_convert_button.get_sensitive())
        self.assertEqual(self.fake.started, [])
        self.assertFalse(frames_dir.exists())

    def test_a_converter_whose_folder_fails_gets_an_error_row(self):
        """One converter's folder can't be made: its error row; the rest run."""
        window = self.make_window()
        scan_dir = self.tmp / "scans"
        convert = self.convert_page(window, self.make_scan(scan_dir))
        # minilab's folder can't be made. A file in the way no longer
        # does it: new_output_dir skips to minilab-2 (issue #212), so
        # the folder call itself fails, as a read-only disk would.
        from studio.ui import convert_page as convert_module

        real_new_output_dir = convert_module.new_output_dir

        def failing_new_output_dir(parent, name):
            if name == "minilab":
                raise PermissionError(f"can't create {name}")
            return real_new_output_dir(parent, name)

        patcher = mock.patch.object(
            convert_module, "new_output_dir", failing_new_output_dir
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fake.open_all()

        convert._convert_button.emit("clicked")
        self.assertTrue(pump_until(lambda: not convert._converting))

        self.assertEqual(
            convert._progress_label.get_text(),
            "Done — 3 of 5 converters finished, 2 failed",
        )
        self.assertEqual(
            harness.banner_texts(convert),
            [
                "2 converters failed: darktable, minilab. "
                + self.convert_module.CONVERSION_FAILED_NEXT_STEP
            ],
        )
        self.assertEqual(
            self.fake.started, [name for name in NAMES if name != "minilab"]
        )
        self.assertEqual(len(self.completed), 1)
        self.assertEqual(self.completed[0]["minilab"]["status"], "error")
        self.assertEqual(set(self.completed[0]), set(NAMES))
        self.assert_pane_ready(convert)


if __name__ == "__main__":
    unittest.main()
