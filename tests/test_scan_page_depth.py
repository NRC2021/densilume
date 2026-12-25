"""Issue #35/46 — Scan page wiring: output depth, preview button, quality.

GUI-wiring tests in the house style of tests/test_settings.py and
tests/test_framedetect.py: a real ``ScanPage`` widget tree against a
temp settings file, with the acquire and depth layers stubbed — no
test ever touches the real scanner (a hard project constraint).

Coverage:

- the Output Bit Depth ComboRow: restore from / persist to
  ``depth_index``, model contents from ``depth.available_depths()``,
  honest ``DEPTH_NOTE`` subtitle;
- the post-scan depth hook: depth != "8" captures to a
  ``<stem>_capture8.tiff``, converts to the chosen path, names BOTH
  files in the completion status and routes the chosen path to
  ``on_scan_complete``; depth "8" is byte-identical to the legacy
  flow; a failed conversion is honest and preserves the capture;
- the "Preview" button (issue #46 — the dialog is gone, the preview
  is embedded): gated on scanner health exactly like Start Scan,
  locks both scan controls while its scan runs and re-enables them
  after; a second click while running is ignored;
- the "Preview Quality" ComboRow (issue #46): ``preview_quality``
  persists as "detailed"/"fast" and restores; and the
  multiexposure_* defaults still round-trip and seed new exposures.

Issue: https://github.com/NRC2021/densilume/issues/35
Issue: https://github.com/NRC2021/densilume/issues/46

Run from the repo root:

    python3 -m unittest tests.test_scan_page_depth -v
"""

import json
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

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-scandepth-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def wait_until(predicate, timeout=10.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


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
    import studio.depth as depth_module
    import studio.ui.scan_page as scan_module
    from studio.settings import Settings
    from studio.ui.scan_page import ScanPage


HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041",
    model="Epson Perfection V550 Photo",
)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanPageDepthTests(unittest.TestCase):
    """Depth selector, post-scan hook and preview wiring; scanner stubbed."""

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
        self.tmp = make_scratch_dir()
        self.path = self.tmp / "settings.json"

        # The scanner layer is ALWAYS stubbed: the idle-queued device
        # probe must never run `scanimage -L` from a test.
        for name, stub in (
            ("list_scanners", lambda timeout=30: [HEALTHY_SCANNER]),
        ):
            patcher = mock.patch.object(scan_module, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

        # Insurance: the preview flow must never reach a real scanner
        # even if a test forgets its own stub.
        patcher = mock.patch.object(
            acquire_module,
            "preview_scan",
            lambda output_path, **kw: {"never": "reached"},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self._windows = []
        self._pages = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        # Issue #55: the Scan page creates a preview window per test.
        for page in self._pages:
            if page._preview_window is not None:
                page._preview_window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- helpers -----------------------------------------------------------

    def make_page(self, settings=None):
        """A ScanPage inside a recording fake root window."""
        if settings is None:
            settings = Settings(path=self.path)

        class FakeRoot(self.Gtk.Window):
            """Records on_scan_complete like the real StudioWindow."""

            def __init__(self):
                super().__init__()
                self.scan_completes = []

            def on_scan_complete(self, scan_path):
                self.scan_completes.append(scan_path)

        root = FakeRoot()
        page = ScanPage(settings=settings)
        self._pages.append(page)
        root.set_child(page)
        self._windows.append(root)
        # The window runs the scanner probe at startup (issue #176);
        # a standalone page gets the stubbed answer applied directly.
        page.apply_scanner_result(scan_module.create_scanner_probe()())
        return page, root

    def install_scan_stub(self):
        """Fake scan_8bit: writes a real small TIFF, standard result."""
        calls = []

        def fake_scan_8bit(output_path, **kwargs):
            calls.append(dict(kwargs, output_path=output_path))
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 30), (110, 120, 130)).save(path, format="TIFF")
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": path.stat().st_size,
            }

        patcher = mock.patch.object(scan_module, "scan_8bit", fake_scan_8bit)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def install_convert_stub(self, result=None):
        """Fake depth.convert_depth: copies input -> output, records calls."""
        calls = []

        def fake_convert_depth(input_path, output_path, depth_id):
            calls.append((str(input_path), str(output_path), depth_id))
            if result is not None:
                return dict(result)
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth_id,
                "backend": "stub",
                "bits_per_sample": 16,
                "output_path": str(output_path),
                "input_unchanged": True,
            }

        patcher = mock.patch.object(
            depth_module, "convert_depth", fake_convert_depth
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def on_disk(self):
        return json.loads(self.path.read_text())

    # -- depth row: settings ----------------------------------------------

    def test_depth_row_defaults_and_restores(self):
        """depth_index persists on change and restores on construction."""
        page, _root = self.make_page()
        self.assertEqual(page._depth_row.get_selected(), 0)
        self.assertEqual(page._depth_id, "8")
        self.assertEqual(
            page._depth_row.get_subtitle(), depth_module.DEPTH_NOTE
        )

        page._depth_row.set_selected(1)  # 16-bit grayscale
        self.assertEqual(page._depth_id, "16-gray")
        self.assertEqual(self.on_disk()["depth_index"], 1)

        second, _ = self.make_page()  # fresh page, same settings file
        self.assertEqual(second._depth_row.get_selected(), 1)
        self.assertEqual(second._depth_id, "16-gray")

    def test_depth_index_clamps_to_the_available_list(self):
        """A stale/large depth_index clamps into the model's range."""
        Settings(path=self.path).set("depth_index", 99)
        with mock.patch.object(
            depth_module, "available_depths", lambda: ("8", "16-gray")
        ):
            page, _ = self.make_page()
        self.assertEqual(page._depth_row.get_selected(), 1)
        self.assertEqual(page._depth_id, "16-gray")

    def test_depth_model_lists_available_depths(self):
        """Only available depths appear, labeled with DEPTH_LABELS."""
        with mock.patch.object(
            depth_module, "available_depths", lambda: ("8", "16-gray")
        ):
            page, _ = self.make_page()

        self.assertEqual(page._depth_ids, ["8", "16-gray"])
        model = page._depth_row.get_model()
        labels = [
            model.get_string(i) for i in range(model.get_n_items())
        ]
        self.assertEqual(
            labels,
            [
                depth_module.DEPTH_LABELS["8"],
                depth_module.DEPTH_LABELS["16-gray"],
            ],
        )
        # The honest capture-is-8-bit note is the row's subtitle.
        self.assertEqual(page._depth_row.get_subtitle(), depth_module.DEPTH_NOTE)

    # -- post-scan depth hook ----------------------------------------------

    def test_scan_applies_depth_capture8_and_conversion(self):
        """Depth != 8: capture to _capture8, deep file at the chosen path."""
        scan_calls = self.install_scan_stub()
        convert_calls = self.install_convert_stub()

        page, root = self.make_page()
        chosen = self.tmp / "roll.tiff"
        page._output_path = str(chosen)
        page._depth_row.set_selected(1)  # 16-gray

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        # The capture went to <stem>_capture8.tiff, NOT the chosen path.
        capture = self.tmp / "roll_capture8.tiff"
        self.assertEqual(len(scan_calls), 1)
        self.assertEqual(scan_calls[0]["output_path"], str(capture))
        self.assertEqual(scan_calls[0]["resolution"], 400)
        self.assertEqual(scan_calls[0]["source"], "Flatbed")
        self.assertIsNone(scan_calls[0]["film_type"])
        self.assertTrue(capture.is_file(), "the 8-bit capture must be kept")

        # The conversion wrote the deep file at the chosen path.
        self.assertEqual(
            convert_calls, [(str(capture), str(chosen), "16-gray")]
        )
        self.assertTrue(chosen.is_file())

        # The completion status names BOTH files.
        status = page._status_label.get_text()
        self.assertIn(str(chosen), status)
        self.assertIn(str(capture), status)
        self.assertIn("upconverted", status)

        # And the Convert pane receives the chosen (deep) path.
        self.assertEqual(root.scan_completes, [str(chosen)])
        self.assertEqual(page._last_scan_path, str(chosen))

    def test_scan_depth_8_is_exactly_the_legacy_flow(self):
        """Depth 8: scan straight to the chosen path, no conversion."""
        scan_calls = self.install_scan_stub()
        convert_calls = self.install_convert_stub()

        page, root = self.make_page()
        chosen = self.tmp / "plain.tiff"
        page._output_path = str(chosen)
        # depth stays at the default index 0 == "8".

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        self.assertEqual(scan_calls[0]["output_path"], str(chosen))
        self.assertEqual(convert_calls, [])
        self.assertTrue(chosen.is_file())
        self.assertFalse(
            (self.tmp / "plain_capture8.tiff").exists(),
            "no _capture8 sidecar at depth 8",
        )

        # Status is today's plain completion message.
        status = page._status_label.get_text()
        self.assertTrue(status.startswith(f"Scan complete: {chosen}"))
        self.assertNotIn("capture8", status)
        self.assertEqual(root.scan_completes, [str(chosen)])

    def test_failed_depth_conversion_is_honest(self):
        """A failed conversion: honest status, capture preserved, no crash."""
        self.install_scan_stub()
        self.install_convert_stub(
            result={
                "success": False,
                "error": "the filmscan venv is missing (stubbed)",
                "depth": "16-gray",
                "backend": None,
                "bits_per_sample": None,
                "output_path": str(self.tmp / "roll.tiff"),
                "input_unchanged": True,
            }
        )

        page, root = self.make_page()
        chosen = self.tmp / "roll.tiff"
        page._output_path = str(chosen)
        page._depth_row.set_selected(1)

        page._scan_button.emit("clicked")
        # Issue #255: the failure is the pane's banner, with its next step.
        ok = wait_until(lambda: harness.banner_texts(page))
        self.assertTrue(ok)

        capture = self.tmp / "roll_capture8.tiff"
        self.assertEqual(
            harness.banner_texts(page),
            [
                "The depth conversion failed: the filmscan venv is missing "
                "(stubbed). "
                + scan_module.DEPTH_FAILED_NEXT_STEP.format(capture=capture)
            ],
        )
        self.assertIn("untouched", scan_module.DEPTH_FAILED_NEXT_STEP)
        self.assertEqual(
            page._status_label.get_text(), f"Scan captured (8-bit) at {capture}"
        )

        # The capture survived; nothing was routed to Convert.
        self.assertTrue((self.tmp / "roll_capture8.tiff").is_file())
        self.assertFalse(chosen.exists())
        self.assertEqual(root.scan_completes, [])
        # The pane recovers: the scan button is usable again.
        self.assertTrue(page._scan_button.get_sensitive())

    def test_scan_failure_reenables_buttons_and_is_honest(self):
        """A scanner error is reported honestly and the pane recovers."""
        def broken_scan(output_path, **kwargs):
            raise acquire_module.AcquisitionError("scanimage exploded (stubbed)")

        with mock.patch.object(scan_module, "scan_8bit", broken_scan):
            page, _root = self.make_page()
            page._output_path = str(self.tmp / "roll.tiff")
            page._scan_button.emit("clicked")
            ok = wait_until(lambda: harness.banner_texts(page))
            self.assertTrue(ok)

        self.assertEqual(
            harness.banner_texts(page),
            [
                "Scan failed: scanimage exploded (stubbed). "
                + scan_module.SCAN_FAILED_NEXT_STEP
            ],
        )
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())

    # -- preview button ------------------------------------------------------

    def test_preview_button_gates_on_scanner_health(self):
        """Preview shares Start Scan's readiness sensitivity."""
        page, _ = self.make_page()
        # The window runs the probe at startup (issue #176); here the
        # page stands alone, so run the stubbed probe and apply it.
        page.apply_scanner_result(scan_module.create_scanner_probe()())
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())

        # An unhealthy scanner gates BOTH buttons.
        with mock.patch.object(scan_module, "list_scanners", lambda timeout=30: []):
            page.apply_scanner_result(scan_module.create_scanner_probe()())
        self.assertFalse(page._scan_button.get_sensitive())
        self.assertFalse(page._preview_button.get_sensitive())

    def test_preview_busy_locks_both_buttons_until_done(self):
        """While the preview scan runs, both scan controls are locked."""
        release = threading.Event()
        self.addCleanup(release.set)
        calls = []

        def gated_preview(output_path, **kwargs):
            calls.append(dict(kwargs, output_path=output_path))
            release.wait(timeout=5)
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 30), (90, 90, 90)).save(path, format="TIFF")
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(path),
                "command": "stubbed preview",
                "file_size": path.stat().st_size,
                "dpi": (400.0, 400.0),
                "dpi_tag": (400.0, 400.0),
                "requested_mm": (0.0, 0.0, 215.9, 297.18),
                "width": 40,
                "height": 30,
            }

        with mock.patch.object(acquire_module, "preview_scan", gated_preview), \
             mock.patch.object(scan_module, "PREVIEW_FILE", self.tmp / "preview.tiff"):
            page, _root = self.make_page()
            page.apply_scanner_result(scan_module.create_scanner_probe()())
            page._preview_button.emit("clicked")

            # Busy (single-scanner contract): both controls locked.
            self.assertTrue(page._preview_running)
            self.assertFalse(page._scan_button.get_sensitive())
            self.assertFalse(page._preview_button.get_sensitive())

            release.set()
            ok = wait_until(lambda: not page._preview_running)
            self.assertTrue(ok, "the stubbed preview never completed")
            self.assertTrue(page._scan_button.get_sensitive())
            self.assertTrue(page._preview_button.get_sensitive())

        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["quality"], "detailed")

    def test_second_preview_click_while_running_is_ignored(self):
        """While a preview is running, another click must not start one."""
        calls = []
        with mock.patch.object(
            acquire_module, "preview_scan", lambda *a, **kw: calls.append(kw)
        ):
            page, _root = self.make_page()
            page._preview_running = True
            page._on_preview(None)
        self.assertEqual(calls, [])
        page._preview_running = False

    def test_preview_quality_row_roundtrip(self):
        """preview_quality persists as "detailed"/"fast" and restores."""
        page, _root = self.make_page()
        self.assertEqual(page._quality_row.get_selected(), 0)
        self.assertEqual(page._preview_quality, "detailed")

        page._quality_row.set_selected(1)  # Fast (preview mode)
        self.assertEqual(self.on_disk()["preview_quality"], "fast")

        second, _ = self.make_page()  # fresh page, same settings file
        self.assertEqual(second._quality_row.get_selected(), 1)
        self.assertEqual(second._preview_quality, "fast")

        # An unknown persisted value falls back to Detailed.
        Settings(path=self.path).set("preview_quality", "bogus")
        third, _ = self.make_page()
        self.assertEqual(third._quality_row.get_selected(), 0)
        self.assertEqual(third._preview_quality, "detailed")

    def test_multiexposure_defaults_still_round_trip(self):
        """The multiexposure_* settings survive and seed new exposures.

        The per-exposure machinery moved into the preview window
        (issue #55), so the seeding is checked there — through the
        Scan page's created-once window, whose canvas still takes the
        defaults from the same settings.
        """
        settings = Settings(path=self.path)
        settings.set("multiexposure_enabled", True)
        settings.set("multiexposure_offset", -55)

        # A fresh Settings instance reads them back.
        restored = Settings(path=self.path)
        self.assertIs(restored.get("multiexposure_enabled"), True)
        self.assertEqual(restored.get("multiexposure_offset"), -55)

        # And a new exposure seeds its multi-pass state from them.
        page, _root = self.make_page(settings=Settings(path=self.path))
        window = page._get_preview_window()
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        index = window._canvas.add_exposure_px((0, 0, 100, 100))
        exposure = window._canvas.exposures[index]
        self.assertEqual(exposure["multipass"], -55)
        self.assertEqual(int(window._offset_row.get_value()), -55)

        # Multi-pass off: new exposures default to a single pass and
        # the offset row still defaults from multiexposure_offset.
        settings.set("multiexposure_enabled", False)
        page2, _ = self.make_page(settings=Settings(path=self.path))
        window2 = page2._get_preview_window()
        window2._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        index2 = window2._canvas.add_exposure_px((0, 0, 100, 100))
        self.assertIsNone(window2._canvas.exposures[index2]["multipass"])
        self.assertEqual(window2._offset_default, -55)


if __name__ == "__main__":
    unittest.main()
