"""Issue #206 — Export archives the file that was converted, from the first result on.

Export pairs the positive picked in Compare with an "original scan". It
used to take the last file scanned or opened, not the file the Convert
pane converted, and it missed the result Compare selects automatically
after the first conversion. These tests drive the real StudioWindow:

- scan A, then convert B from the Convert pane's chooser: the export
  manifest's original is B;
- a fresh session that converts a file chosen in Convert can export the
  automatically selected result without clicking a card;
- with no original, Export never shows "Ready to export".

Display-gated like tests/test_open_with.py. Adapter discovery and
``run_with_recovery`` are stubbed, so no converter runs; the startup
probes are stubbed, so the scanner is never touched.

Issue: https://github.com/NRC2021/densilume/issues/206

Run from the repo root:

    python3 -m unittest tests.test_export_original -v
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

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

ADAPTER_NAMES = ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-export-original-", dir=_SCRATCH_BASE)).resolve()


def fake_run_with_recovery(adapter, input_path, out_dir, options):
    """Stand-in converter: writes one tiny positive, reports success."""
    from PIL import Image

    output = Path(out_dir) / f"{Path(input_path).stem}_positive.tiff"
    Image.new("RGB", (8, 6), (200, 180, 160)).save(output, format="TIFF")
    return SimpleNamespace(
        exit_code=0,
        outputs=[str(output)],
        image_stats={},
        warnings=[],
        duration_seconds=0.01,
    )


class ExportOriginalTests(unittest.TestCase):
    """Export's original is the converted file, and it arrives at once."""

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
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def setUp(self):
        from PIL import Image

        self.tmp = make_scratch_dir()
        self.scan_a = self.tmp / "frame_a.tiff"
        self.scan_b = self.tmp / "frame_b.tiff"
        Image.new("RGB", (8, 6), (10, 20, 30)).save(self.scan_a, format="TIFF")
        Image.new("RGB", (8, 6), (40, 50, 60)).save(self.scan_b, format="TIFF")
        self.out_dir = self.tmp / "archives"
        self.out_dir.mkdir()
        self.originals = {
            path: path.read_bytes() for path in (self.scan_a, self.scan_b)
        }

        fake_adapters = lambda: [
            SimpleNamespace(name=name, description=f"stub {name}", is_available=lambda: True)
            for name in ADAPTER_NAMES
        ]
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            convert_module, "run_with_recovery", fake_run_with_recovery
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        toast_patcher = mock.patch.object(self.Adw.ToastOverlay, "add_toast")
        toast_patcher.start()
        self.addCleanup(toast_patcher.stop)

        from studio.settings import Settings
        from studio.ui.window import StudioWindow

        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        for path, data in self.originals.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- helpers

    def make_window(self):
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        window = self.StudioWindow(settings=self.Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        # One adapter keeps the run (and the archive) to one positive.
        convert = window._pages["convert"]
        for name, info in convert._adapter_rows.items():
            info["check"].set_active(name == "negpy")
        window._pages["export"]._output_dir = str(self.out_dir)
        return window

    def pump_until(self, predicate, timeout=10.0):
        from gi.repository import GLib

        context = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                return False
            if not context.iteration(False):
                time.sleep(0.001)
        return True

    def convert_in_convert_pane(self, window, path):
        """Pick ``path`` in the Convert pane's chooser and click Convert."""
        convert = window._pages["convert"]
        convert.set_input_path(str(path))  # what the chooser's response does
        convert._on_convert(None)
        self.assertTrue(
            self.pump_until(lambda: not convert._converting),
            "conversion never finished",
        )

    def export_and_read_manifest(self, export):
        export._on_export(None)
        self.assertTrue(
            self.pump_until(lambda: not export._exporting), "export never finished"
        )
        manifests = list(self.out_dir.glob("lumenosity_*/export_manifest.json"))
        self.assertEqual(len(manifests), 1, export._status_label.get_text())
        return json.loads(manifests[0].read_text())

    # ------------------------------------------------------------------ tests

    def test_scan_a_then_convert_b_archives_b(self):
        """Scan A, convert B from the chooser: the manifest's original is B."""
        window = self.make_window()
        window.on_scan_complete(str(self.scan_a))  # frame A scanned/opened
        self.convert_in_convert_pane(window, self.scan_b)

        export = window._pages["export"]
        self.assertEqual(export._original_path, str(self.scan_b))
        self.assertIn("frame_b.tiff", export._summary_row.get_subtitle())

        manifest = self.export_and_read_manifest(export)
        self.assertEqual(manifest["original_scan"]["path"], str(self.scan_b))
        self.assertEqual(manifest["original_scan"]["archived_as"], "frame_b.tiff")

    def test_card_click_after_scan_a_still_pairs_with_b(self):
        """Reselecting a card in Compare keeps B, not the last scan A."""
        window = self.make_window()
        window.on_scan_complete(str(self.scan_a))
        self.convert_in_convert_pane(window, self.scan_b)

        compare = window._pages["compare"]
        selected = compare.get_selected_output()
        compare._select_output(None)
        compare._select_output(selected)
        self.assertEqual(window._pages["export"]._original_path, str(self.scan_b))

    def test_fresh_session_exports_the_auto_selected_result(self):
        """Convert a chooser-picked file in a fresh session: Export is ready at once."""
        window = self.make_window()
        self.convert_in_convert_pane(window, self.scan_b)

        compare = window._pages["compare"]
        export = window._pages["export"]
        auto_selected = compare.get_selected_output()
        self.assertIsNotNone(auto_selected, "Compare auto-selects the first result")
        self.assertEqual(export._selected_output, auto_selected)
        self.assertEqual(export._summary_row.get_title(), "Ready to export")
        self.assertTrue(export._export_button.get_sensitive())

        manifest = self.export_and_read_manifest(export)
        self.assertEqual(manifest["original_scan"]["path"], str(self.scan_b))

    def test_no_original_is_never_ready_to_export(self):
        """A positive without a known original: not "Ready", button off."""
        window = self.make_window()
        positive = self.tmp / "positive.tiff"
        positive.write_bytes(self.scan_b.read_bytes())
        results = {"negpy": {"status": "pass", "outputs": [str(positive)], "stats": {}}}

        # A caller that does not say which file was converted.
        window.on_convert_complete(results)
        export = window._pages["export"]
        self.assertEqual(export._selected_output, str(positive))
        self.assertIsNone(export._original_path)
        self.assertNotEqual(export._summary_row.get_title(), "Ready to export")
        self.assertFalse(export._export_button.get_sensitive())

        # Directly on the page, too.
        export.set_export_data(None, str(positive), results)
        self.assertNotEqual(export._summary_row.get_title(), "Ready to export")
        self.assertFalse(export._export_button.get_sensitive())


if __name__ == "__main__":
    unittest.main()
