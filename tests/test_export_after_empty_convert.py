"""Issue #288 — Export stops offering the previous scan after a conversion that produced nothing.

When every converter fails, Compare clears its selection. Export used to
keep its earlier pair and go on saying ``Ready to export`` with the
previous scan's positive. These tests drive the real StudioWindow:

- convert A (a positive), then convert B with every converter failing:
  Export shows ``No positive selected`` and its button is off;
- with ``Raw archive`` on after that, Export pairs with B, the file the
  last conversion read, never with A;
- a later conversion that does produce output is auto-selected again,
  as before (issue #206).

Display-gated like tests/test_export_original.py. Adapter discovery and
``run_with_recovery`` are stubbed, so no converter runs; the startup
probes are stubbed, so the scanner is never touched.

Issue: https://github.com/NRC2021/densilume/issues/288

Run from the repo root:

    python3 -m unittest tests.test_export_after_empty_convert -v
"""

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


class ExportAfterEmptyConversionTests(unittest.TestCase):
    """A conversion with no output leaves Export with nothing selected."""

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

    def setUp(self):
        from PIL import Image

        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-export-empty-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.scan_a = self.tmp / "frame_a.tiff"
        self.scan_b = self.tmp / "frame_b.tiff"
        Image.new("RGB", (8, 6), (10, 20, 30)).save(self.scan_a, format="TIFF")
        Image.new("RGB", (8, 6), (40, 50, 60)).save(self.scan_b, format="TIFF")
        self.out_dir = self.tmp / "archives"
        self.out_dir.mkdir()
        self.originals = {p: p.read_bytes() for p in (self.scan_a, self.scan_b)}
        #: Whether the stub converter succeeds on its next run.
        self.converters_work = True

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
        patcher = mock.patch.object(convert_module, "run_with_recovery", self.fake_run)
        patcher.start()
        self.addCleanup(patcher.stop)
        toast_patcher = mock.patch.object(self.Adw.ToastOverlay, "add_toast")
        toast_patcher.start()
        self.addCleanup(toast_patcher.stop)
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        for path, data in self.originals.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def fake_run(self, adapter, input_path, out_dir, options):
        """Stand-in converter: one tiny positive, or a failure with no output."""
        from PIL import Image

        if not self.converters_work:
            return SimpleNamespace(
                exit_code=1, outputs=[], image_stats={}, warnings=[], duration_seconds=0.01
            )
        output = Path(out_dir) / f"{Path(input_path).stem}_positive.tiff"
        Image.new("RGB", (8, 6), (200, 180, 160)).save(output, format="TIFF")
        return SimpleNamespace(
            exit_code=0, outputs=[str(output)], image_stats={}, warnings=[],
            duration_seconds=0.01,
        )

    # ---------------------------------------------------------------- helpers

    def make_window(self):
        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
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

    def convert(self, window, path, works):
        self.converters_work = works
        convert = window._pages["convert"]
        convert.set_input_path(str(path))
        convert._on_convert(None)
        self.assertTrue(
            self.pump_until(lambda: not convert._converting), "conversion never finished"
        )

    def convert_a_then_fail_on_b(self):
        window = self.make_window()
        self.convert(window, self.scan_a, works=True)
        export = window._pages["export"]
        self.assertEqual(export._summary_row.get_title(), "Ready to export")
        self.convert(window, self.scan_b, works=False)
        return window, export

    # ------------------------------------------------------------------ tests

    def test_a_conversion_with_no_output_leaves_nothing_selected(self):
        window, export = self.convert_a_then_fail_on_b()
        self.assertIsNone(window._pages["compare"].get_selected_output())
        self.assertIsNone(export._selected_output)
        self.assertEqual(export._summary_row.get_title(), "No positive selected")
        self.assertEqual(
            export._summary_row.get_subtitle(), "Select an output in Library › Compare first"
        )
        self.assertFalse(export._export_button.get_sensitive())

    def test_raw_archive_pairs_with_the_last_converted_scan(self):
        window, export = self.convert_a_then_fail_on_b()
        export._raw_archive_row.set_active(True)
        self.assertEqual(export._original_path, str(self.scan_b))
        self.assertIsNone(export._selected_output)
        self.assertTrue(export._export_button.get_sensitive())

    def test_a_later_conversion_with_output_is_selected_again(self):
        window, export = self.convert_a_then_fail_on_b()
        self.convert(window, self.scan_a, works=True)
        selected = window._pages["compare"].get_selected_output()
        self.assertIsNotNone(selected)
        self.assertEqual(export._selected_output, selected)
        self.assertEqual(export._original_path, str(self.scan_a))
        self.assertEqual(export._summary_row.get_title(), "Ready to export")


if __name__ == "__main__":
    unittest.main()
