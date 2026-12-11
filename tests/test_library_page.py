"""Issues #191 and #220 — the Library opens on a folder that holds scans,
and shows each file's own thumbnail.

The Library built each file's thumbnail placeholder with GTK 3's
``Gtk.Image.set_icon_name``, which GTK 4 does not have. Any scan or
image file in the Library's folder (``~/Pictures`` by default) made the
page raise while it was built, so the main window never appeared.

GUI-wiring tests on a real ``LibraryPage`` over a scratch folder; they
never read the user's own folders.

Issue #220: each thumbnail went through a temporary file named after the
first 30 characters of the file's name. Scans from one session share
those characters and are thumbnailed at the same time, so one file could
show another's picture or none.

Issues: https://github.com/NRC2021/densilume/issues/191
        https://github.com/NRC2021/densilume/issues/220

Run from the repo root:

    python3 -m unittest tests.test_library_page -v
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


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
    from studio.settings import Settings
    from studio.ui.library_page import LibraryPage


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


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LibraryOpensOnAFolderWithScansTests(unittest.TestCase):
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
            tempfile.mkdtemp(prefix="pn-library-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.library = self.tmp / "library"
        self.library.mkdir()

    def make_page(self):
        """A LibraryPage over the scratch folder, in a plain window."""
        settings = Settings(path=self.tmp / "settings.json")
        settings.set("library_dir", str(self.library))
        page = LibraryPage(settings=settings)
        root = self.Gtk.Window()
        root.set_child(page)
        self.addCleanup(root.destroy)
        return page

    def test_a_folder_with_scans_lists_them_with_thumbnails(self):
        scan = self.library / "roll_001.tiff"
        Image.new("RGB", (64, 48), (120, 110, 100)).save(scan, format="TIFF")
        (self.library / "notes.txt").write_text("not a scan")

        page = self.make_page()  # raised AttributeError before the fix

        self.assertEqual(page._visible_files, [str(scan)])
        self.assertEqual(
            page._count_label.get_text(), f"1 file(s) in {self.library}"
        )
        child = page._flow_box.get_child_at_index(0)
        self.assertIsNotNone(child)
        thumb = child.get_child().get_first_child()
        self.assertIsInstance(thumb, self.Gtk.Image)
        # The placeholder shows until the background thumbnail lands.
        self.assertTrue(
            wait_until(
                lambda: thumb.get_storage_type() != self.Gtk.ImageType.ICON_NAME
            )
        )
        self.assertNotEqual(thumb.get_storage_type(), self.Gtk.ImageType.EMPTY)

    def test_an_unreadable_file_keeps_an_icon_instead_of_a_thumbnail(self):
        (self.library / "broken.tif").write_bytes(b"not a tiff")

        page = self.make_page()

        thumb = page._flow_box.get_child_at_index(0).get_child().get_first_child()
        self.assertTrue(
            wait_until(lambda: thumb.get_icon_name() == "image-x-generic-symbolic")
        )


    def test_files_sharing_a_long_name_prefix_each_get_their_own_thumbnail(self):
        """Issue #220: two scans from one session, thumbnailed at once."""
        stem = "scan_20261210_093015_exposure"  # 29 characters, shared
        colours = {"01": (255, 0, 0), "02": (0, 0, 255)}
        paths = {}
        for nn, colour in colours.items():
            path = self.library / f"{stem}{nn}_long_suffix.tif"
            Image.new("RGB", (64, 48), colour).save(path)
            paths[nn] = str(path)

        # Hold each thread between writing its temporary PNG and reading
        # it back, so both are in that window together.
        barrier = threading.Barrier(2, timeout=5)
        real_save = Image.Image.save

        def save_then_wait(im, fp, *args, **kwargs):
            real_save(im, fp, *args, **kwargs)
            if str(fp).endswith(".png"):
                barrier.wait()

        results = {}

        def thumbnail(nn):
            results[nn] = LibraryPage._generate_thumbnail(None, paths[nn])

        with mock.patch.object(Image.Image, "save", save_then_wait):
            threads = [threading.Thread(target=thumbnail, args=(nn,)) for nn in colours]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)

        for nn, colour in colours.items():
            pixbuf = results.get(nn)
            self.assertIsNotNone(pixbuf, f"exposure {nn} got no thumbnail")
            pixel = tuple(pixbuf.get_pixels()[:3])
            self.assertEqual(pixel, colour, f"exposure {nn} shows the wrong picture")


if __name__ == "__main__":
    unittest.main()
