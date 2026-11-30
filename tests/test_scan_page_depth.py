"""Issue #35 — Scan page wiring: output depth + preview button.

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
- the "Preview & Select Frames…" button: gated on scanner health
  exactly like Start Scan, opens the dialog transient for the root
  window with the current scan settings, and locks both scan
  controls while it is open (single-scanner contract).

Issue: https://github.com/NRC2021/pickle-negatives/issues/35

Run from the repo root:

    python3 -m unittest tests.test_scan_page_depth -v
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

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
    from studio.ui.preview_dialog import PreviewDialog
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
            ("is_scanner_healthy", lambda timeout=30: True),
        ):
            patcher = mock.patch.object(scan_module, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

        # Insurance for the preview-dialog tests: its constructor
        # queues a preview refresh which must never reach a scanner.
        patcher = mock.patch.object(
            acquire_module,
            "preview_scan",
            lambda output_path, **kw: {"never": "reached"},
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self._windows = []
        self._dialogs = []

    def tearDown(self):
        for dialog in self._dialogs:
            # Freeze the dialog's queued idle refresh before destroy:
            # it was never presented, so unrealize/close-request never
            # fire and the queued callback must not reach a later
            # test's main-loop pump.
            dialog._destroyed = True
            dialog.destroy()
        for window in self._windows:
            window.destroy()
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
        root.set_child(page)
        self._windows.append(root)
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
        ok = wait_until(
            lambda: "conversion failed" in page._status_label.get_text()
        )
        self.assertTrue(ok)

        status = page._status_label.get_text()
        self.assertIn("depth conversion failed", status)
        self.assertIn("the filmscan venv is missing (stubbed)", status)
        self.assertIn(str(self.tmp / "roll_capture8.tiff"), status)
        self.assertIn("still available", status)

        # The capture survived; nothing was routed to Convert.
        self.assertTrue((self.tmp / "roll_capture8.tiff").is_file())
        self.assertFalse(chosen.exists())
        self.assertEqual(root.scan_completes, [])
        # The pane recovers: the scan button is usable again.
        self.assertTrue(page._scan_button.get_sensitive())

    def test_scan_failure_reenables_buttons_and_is_honest(self):
        """A scanner error is reported honestly and the pane recovers."""
        def broken_scan(output_path, **kwargs):
            raise scan_module.AcquisitionError("scanimage exploded (stubbed)")

        with mock.patch.object(scan_module, "scan_8bit", broken_scan):
            page, _root = self.make_page()
            page._output_path = str(self.tmp / "roll.tiff")
            page._scan_button.emit("clicked")
            ok = wait_until(
                lambda: page._status_label.get_text().startswith("Scan failed")
            )
            self.assertTrue(ok)

        self.assertIn("scanimage exploded (stubbed)", page._status_label.get_text())
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())

    # -- preview button ------------------------------------------------------

    def test_preview_button_gates_on_scanner_health(self):
        """Preview shares Start Scan's readiness sensitivity."""
        page, _ = self.make_page()
        # The idle-queued probe never ran (no pumping) — run it directly.
        page._check_scanner()
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())

        # An unhealthy scanner gates BOTH buttons.
        with mock.patch.object(scan_module, "list_scanners", lambda timeout=30: []), \
             mock.patch.object(scan_module, "is_scanner_healthy", lambda timeout=30: False):
            page._check_scanner()
        self.assertFalse(page._scan_button.get_sensitive())
        self.assertFalse(page._preview_button.get_sensitive())

    def test_preview_button_opens_dialog_and_locks_scan(self):
        """Opening the dialog locks both scan controls until it closes."""
        page, root = self.make_page()
        page._check_scanner()
        page._depth_row.set_selected(1)  # so scan_options carry 16-gray

        page._on_preview(page._preview_button)

        dialog = page._preview_dialog
        self.assertIsInstance(dialog, PreviewDialog)
        self._dialogs.append(dialog)

        # Transient for the root window; scan options carry the
        # current scan settings.
        self.assertIs(dialog.get_transient_for(), root)
        options = dialog._scan_options
        self.assertEqual(options["resolution"], 400)
        self.assertEqual(options["source"], "Flatbed")
        self.assertIsNone(options["film_type"])
        self.assertEqual(options["depth_id"], "16-gray")
        self.assertEqual(options["output_path"], "/tmp/pickle_negatives_scan.tiff")

        # Single-scanner contract: both scan controls are locked.
        self.assertFalse(page._scan_button.get_sensitive())
        self.assertFalse(page._preview_button.get_sensitive())

        # Closing the dialog re-enables them per scanner health.
        page._on_preview_close_request(dialog)
        self.assertIsNone(page._preview_dialog)
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())

    def test_a_second_preview_click_while_open_is_rejected(self):
        """With a dialog already open, the handler re-presents it."""
        page, _ = self.make_page()
        page._check_scanner()
        page._on_preview(page._preview_button)
        dialog = page._preview_dialog
        self._dialogs.append(dialog)

        page._on_preview(page._preview_button)
        self.assertIs(page._preview_dialog, dialog)


if __name__ == "__main__":
    unittest.main()
