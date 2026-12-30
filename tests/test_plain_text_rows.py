"""Issue #219 — file and folder names with & show in full, not as a blank row.

Adw rows read their title and subtitle as Pango markup by default, so a
name such as "Rolls & Scans" or "Roll <3>.tif" failed to parse: the
row's label stayed empty and GTK logged a markup warning. These tests
read the text each row's label actually SHOWS (``get_title()`` would
return the stored string even when nothing is displayed), for the
Library folder row, the Calibration file row, the Convert pane's input
and result rows, the Scan Jobs list and the main window's toasts.

Display-gated GUI-wiring tests over scratch folders; adapter discovery
is stubbed, so no converter, scanner or user folder is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/219

Run from the repo root:

    python3 -m unittest tests.test_plain_text_rows -v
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

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: A folder name and a file name that are invalid as Pango markup.
FOLDER_NAME = "Rolls & Scans <2026>"
FILE_NAME = "Roll 3 & 4.tif"


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def shown_texts(widget):
    """The text of every Gtk.Label inside ``widget``, as displayed."""
    from gi.repository import Gtk

    texts = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label):
            texts.append(child.get_text())
        texts.extend(shown_texts(child))
        child = child.get_next_sibling()
    return texts


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NamesWithMarkupCharactersShowInFullTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk

    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-plain-text-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.folder = self.tmp / FOLDER_NAME
        self.folder.mkdir()
        self.scan = self.folder / FILE_NAME
        Image.new("RGB", (64, 48), (120, 110, 100)).save(self.scan, format="TIFF")
        self.scan_bytes = self.scan.read_bytes()
        self.addCleanup(
            lambda: self.assertEqual(self.scan.read_bytes(), self.scan_bytes)
        )

    def in_window(self, widget):
        root = self.Gtk.Window()
        root.set_child(widget)
        self.addCleanup(root.destroy)
        return widget

    def assertShown(self, row, text):
        self.assertIn(text, shown_texts(row))
        self.assertFalse(row.get_use_markup())

    def test_library_folder_row_shows_the_folder_name_in_full(self):
        from studio.settings import Settings
        from studio.ui.library_page import LibraryPage

        settings = Settings(path=self.tmp / "settings.json")
        settings.set("library_dir", str(self.folder))
        page = self.in_window(LibraryPage(settings=settings))

        self.assertShown(page._dir_row, str(self.folder))

    def test_calibration_file_row_shows_the_file_name_and_path_in_full(self):
        from studio.ui.calibration_page import CalibrationPage

        page = self.in_window(CalibrationPage())
        page.set_input_path(str(self.scan))

        self.assertShown(page._input_row, FILE_NAME)
        self.assertIn(str(self.scan), shown_texts(page._input_row))

    def test_calibration_error_text_shows_in_full(self):
        from studio.ui.calibration_page import CalibrationPage

        broken = self.folder / "Broken & <bad>.tif"
        broken.write_bytes(b"not a tiff")
        page = self.in_window(CalibrationPage())
        page.set_input_path(str(broken))

        subtitle = page._input_row.get_subtitle()
        self.assertTrue(subtitle.startswith("Error loading preview: "))
        self.assertShown(page._input_row, subtitle)

    def test_convert_input_and_result_rows_show_text_in_full(self):
        import studio.ui.convert_page as convert_module
        from studio.settings import Settings

        for name, value in (
            ("get_all_adapters", lambda: []),
            ("_notify", mock.Mock()),
        ):
            patcher = mock.patch.object(convert_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        page = self.in_window(
            convert_module.ConvertPage(
                settings=Settings(path=self.tmp / "settings.json")
            )
        )
        page.set_input_path(str(self.scan))
        self.assertShown(page._input_row, FILE_NAME)
        self.assertIn(str(self.scan), shown_texts(page._input_row))

        message = f"cannot read {self.scan} <exit 2> & gave up"
        page._add_result_row("negpy", {"status": "error", "message": message})
        row = page._result_rows[-1]
        self.assertShown(row, "negpy")
        self.assertIn(message, shown_texts(row))

    def test_scan_job_row_shows_the_job_name_in_full(self):
        from studio import jobs
        from studio.ui.scan_jobs_view import ScanJobsView

        queue = jobs.JobQueue()
        view = self.in_window(ScanJobsView(settings=None, job_queue=queue))
        queue.add(jobs.ScanJob(name=FOLDER_NAME, exposures=[], output={}))
        view.refresh()

        self.assertShown(view._job_list.get_first_child(), FOLDER_NAME)

    def test_toasts_are_plain_text(self):
        from studio.ui.window import StudioWindow

        fake = mock.Mock()
        StudioWindow._show_toast(fake, f"Opened {FILE_NAME}")

        toast = fake._toast_overlay.add_toast.call_args.args[0]
        self.assertEqual(toast.get_title(), f"Opened {FILE_NAME}")
        self.assertFalse(toast.get_use_markup())


if __name__ == "__main__":
    unittest.main()
