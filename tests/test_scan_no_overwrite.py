"""Issue #286 — Start Scan never overwrites the previous scan without a batch name.

Without a batch name, Start Scan used to write the file chosen in the
save dialog every time, and at a deeper bit depth its
``<stem>_capture8.tiff`` too; the dialog confirms an overwrite only once,
so the next strip silently replaced the last. Now (River, 2026-12-21)
the first scan after a dialog choice may write that file (the dialog
asked), and every other scan to a file that exists takes the next free
``<stem>_NNN`` name (002, 003, ...), the ``_capture8`` companion on the
same base. The status line names the file actually written. Batch scans
(issue #105) are unchanged.

- ``FreeScanPathsTests`` — the naming rule, ``jobs.free_scan_paths``
  (headless);
- ``StartScanTests`` — the Scan pane: two Start Scans to the same file
  keep both scans (and both ``_capture8`` companions at 16-bit), the
  first scan's bytes are untouched, and the status names the new file.
  The scanner is always stubbed (GUI tests skip without a display).

Issue: https://github.com/NRC2021/densilume/issues/286

Run from the repo root:

    python3 -m unittest tests.test_scan_no_overwrite -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import jobs  # noqa: E402
from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402
from tests.test_scan_page_depth import (  # noqa: E402
    GTK_AVAILABLE,
    HEALTHY_SCANNER,
    wait_until,
)

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-scan-286-", dir=_SCRATCH_BASE)).resolve()


def touch(path):
    Path(path).write_bytes(b"earlier scan")


class FreeScanPathsTests(unittest.TestCase):
    """``jobs.free_scan_paths``: never an existing file, unless the dialog asked."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.chosen = self.tmp / "roll.tiff"

    def names(self, *args):
        return tuple(Path(p).name for p in jobs.free_scan_paths(*args))

    def test_a_free_chosen_file_is_used_as_it_is(self):
        self.assertEqual(self.names(self.chosen, "8"), ("roll.tiff", "roll.tiff"))
        self.assertEqual(
            self.names(self.chosen, "16-gray"), ("roll_capture8.tiff", "roll.tiff")
        )

    def test_an_existing_scan_moves_the_next_one_to_002_then_003(self):
        touch(self.chosen)
        self.assertEqual(self.names(self.chosen, "8"), ("roll_002.tiff", "roll_002.tiff"))
        touch(self.tmp / "roll_002.tiff")
        self.assertEqual(self.names(self.chosen, "8"), ("roll_003.tiff", "roll_003.tiff"))

    def test_the_capture8_companion_follows_the_same_base(self):
        touch(self.chosen)
        touch(self.tmp / "roll_capture8.tiff")
        self.assertEqual(
            self.names(self.chosen, "48"), ("roll_002_capture8.tiff", "roll_002.tiff")
        )

    def test_a_leftover_companion_alone_counts_as_taken(self):
        touch(self.tmp / "roll_capture8.tiff")  # the deep file is gone
        self.assertEqual(
            self.names(self.chosen, "16-gray"), ("roll_002_capture8.tiff", "roll_002.tiff")
        )
        touch(self.tmp / "roll_002_capture8.tiff")
        self.assertEqual(
            self.names(self.chosen, "16-gray"), ("roll_003_capture8.tiff", "roll_003.tiff")
        )

    def test_the_first_scan_after_the_dialog_may_write_the_chosen_file(self):
        touch(self.chosen)
        self.assertEqual(self.names(self.chosen, "8", True), ("roll.tiff", "roll.tiff"))

    def test_the_chosen_extension_is_kept(self):
        chosen = self.tmp / "strip.tif"
        touch(chosen)
        self.assertEqual(self.names(chosen, "8"), ("strip_002.tif", "strip_002.tif"))

    def test_nothing_is_written_or_created(self):
        touch(self.chosen)
        before = sorted(p.name for p in self.tmp.iterdir())
        jobs.free_scan_paths(self.chosen, "16-gray")
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), before)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class StartScanTests(unittest.TestCase):
    """Two Start Scans to the same file keep both; the scanner is stubbed."""

    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Gio, Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk
        cls.Gio = Gio

    def setUp(self):
        import studio.acquire as acquire_module
        import studio.depth as depth_module
        import studio.ui.scan_page as scan_module
        from studio.settings import Settings
        from studio.ui.scan_page import ScanPage

        self.scan_module = scan_module
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        for target, name, stub in (
            (scan_module, "list_scanners", lambda timeout=30: [HEALTHY_SCANNER]),
            (acquire_module, "preview_scan", lambda output_path, **kw: {"never": "reached"}),
            (scan_module, "scan_8bit", self.fake_scan_8bit),
            (depth_module, "convert_depth", self.fake_convert_depth),
        ):
            patcher = mock.patch.object(target, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.scans = []
        self.completes = []
        test = self

        class FakeRoot(self.Gtk.Window):
            def on_scan_complete(self, scan_path):
                test.completes.append(scan_path)

        self.root = FakeRoot()
        self.page = ScanPage(settings=Settings(path=self.tmp / "settings.json"))
        self.root.set_child(self.page)
        self.page.apply_scanner_result(scan_module.create_scanner_probe()())
        self.addCleanup(self.root.destroy)
        self.addCleanup(
            lambda: self.page._preview_window is not None and self.page._preview_window.destroy()
        )

    def fake_scan_8bit(self, output_path, **kwargs):
        path = Path(output_path)
        shade = 40 * (len(self.scans) + 1)
        Image.new("RGB", (40, 30), (shade, shade, shade)).save(path, format="TIFF")
        self.scans.append(str(path))
        return {
            "exit_code": 0, "duration": 0.1, "output_path": str(path),
            "command": "stubbed", "stdout": "", "stderr": "",
            "file_size": path.stat().st_size,
        }

    @staticmethod
    def fake_convert_depth(input_path, output_path, depth_id):
        shutil.copyfile(input_path, output_path)
        return {"success": True, "error": None, "depth": depth_id, "backend": "stub",
                "bits_per_sample": 16, "output_path": str(output_path),
                "input_unchanged": True}

    def start_scan(self):
        count = len(self.completes)
        self.page._scan_button.emit("clicked")
        self.assertTrue(wait_until(lambda: len(self.completes) > count), "scan never completed")
        return self.page._status_label.get_text()

    def choose_in_dialog(self, path):
        """Click "Save to…" and pick ``path`` in its save dialog (a stand-in)."""
        with file_dialog_support.fake_file_dialogs() as dialogs:
            harness.click(harness.find(self.page, "list-item", "Save to…"))
        self.assertEqual(dialogs.last.method, "save")
        dialogs.last.choose(path)

    def test_two_scans_to_the_same_file_keep_both(self):
        chosen = self.tmp / "roll.tiff"
        self.page._output_path = str(chosen)
        self.start_scan()
        first = chosen.read_bytes()
        status = self.start_scan()
        second = self.tmp / "roll_002.tiff"
        self.assertEqual(self.scans, [str(chosen), str(second)])
        self.assertEqual(chosen.read_bytes(), first, "the first scan was overwritten")
        self.assertTrue(second.is_file())
        self.assertTrue(status.startswith(f"Scan complete: {second}"))
        self.assertEqual(self.completes, [str(chosen), str(second)])

    def test_two_deep_scans_keep_both_pairs(self):
        chosen = self.tmp / "roll.tiff"
        self.page._output_path = str(chosen)
        self.page._depth_row.set_selected(1)  # 16-bit greyscale
        self.start_scan()
        first_capture = (self.tmp / "roll_capture8.tiff").read_bytes()
        status = self.start_scan()
        for name in ("roll.tiff", "roll_capture8.tiff", "roll_002.tiff", "roll_002_capture8.tiff"):
            self.assertTrue((self.tmp / name).is_file(), name)
        self.assertEqual((self.tmp / "roll_capture8.tiff").read_bytes(), first_capture)
        self.assertIn(str(self.tmp / "roll_002.tiff"), status)
        self.assertIn(str(self.tmp / "roll_002_capture8.tiff"), status)
        self.assertEqual(self.completes, [str(chosen), str(self.tmp / "roll_002.tiff")])

    def test_the_first_scan_after_the_dialog_writes_the_chosen_file(self):
        chosen = self.tmp / "roll.tiff"
        touch(chosen)  # the dialog asked before replacing it
        self.choose_in_dialog(chosen)
        self.start_scan()
        self.assertEqual(self.scans, [str(chosen)])
        self.start_scan()
        self.assertEqual(self.scans[-1], str(self.tmp / "roll_002.tiff"))

    def test_an_existing_file_is_kept_without_a_dialog_choice(self):
        """The default path (no dialog this session) never replaces a file."""
        chosen = self.tmp / "densilume_scan.tiff"
        touch(chosen)
        self.page._output_path = str(chosen)
        self.start_scan()
        self.assertEqual(chosen.read_bytes(), b"earlier scan")
        self.assertEqual(self.scans, [str(self.tmp / "densilume_scan_002.tiff")])


if __name__ == "__main__":
    unittest.main()
