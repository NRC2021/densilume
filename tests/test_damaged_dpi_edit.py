"""Issue #385 — a TIFF with a damaged resolution tag opens in the Edit pane.

A TIFF from another program can record its resolution as 0/0 or 1/0.
Reading such a tag raises ``ZeroDivisionError`` on a Pillow whose
``IFDRational`` has no ``__float__`` of its own (12.1.1 falls back on
numerator / denominator) and gives NaN on others (13.0.0). The Edit pane's
loader (``_dpi_pair``) failed with "Could not open <file>: division by
zero" on the first and passed (nan, nan) on to the canvas on the second;
``descreen.picture_dpi`` (a small file with a ``Descreen`` step) raised on
the first. Both now follow one rule, ``depth.usable_dpi``: every value
positive and finite, else the whole resolution counts as none. The Edit
pane then uses its default resolution, and the edited copy is saved
without a dpi, as for any file with no usable one. A normal 1600 dpi scan
is unchanged. The archive catalogue reads the same tag (PR #387 review):
it lost a dated file's date and scanner name on the first reading and
stored NaN as the resolution on the second; it now keeps the date,
scanner name, size and mode and records no resolution.

Each reading is forced on whichever Pillow runs the tests by patching
``IFDRational.__float__``, and the file is also read as this Pillow reads
it. GUI tests skip without a display. No scanner or installed tool is
touched, and no file is modified.

Issue: https://github.com/NRC2021/densilume/issues/385

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_damaged_dpi_edit -v
"""

import contextlib
import json
import math
import numbers
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, TiffImagePlugin  # noqa: E402
from PIL.TiffImagePlugin import IFDRational  # noqa: E402

from studio import archive_db, depth, edit_io, render  # noqa: E402
from studio.ops import descreen  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk

    GTK_AVAILABLE = bool(Gtk.init_check())
    if GTK_AVAILABLE:
        Gtk.Window()  # canary: some setups pass init_check but fail here
except Exception:  # pragma: no cover - env dependent
    GTK_AVAILABLE = False

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

SIZE = (64, 48)  # well under 1200 px: the preview is not reduced
DAMAGED = ((0, 0), (1, 0))
INCHES, CENTIMETRES = 2, 3
DESCREEN = {"op": "descreen", "v": 1, "lpi": 100, "resharpen": 0.0}
LEVELS = {"op": "levels", "v": 1, "black": 12, "mid": 1.3, "white": 235}
DEFAULT_DPI = (300.0, 300.0)


DATED = {271: "EPSON", 272: "Perfection V550", 306: "2026:12:01 09:30:00"}


def make_scan(path, numerator, denominator, unit=INCHES, tags=None):
    """A small TIFF whose resolution tags hold ``numerator/denominator``,
    plus any other TIFF ``tags`` (such as :data:`DATED`)."""
    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[282] = IFDRational(numerator, denominator)
    ifd[283] = IFDRational(numerator, denominator)
    ifd[296] = unit
    for tag, value in (tags or {}).items():
        ifd[tag] = value
    Image.new("RGB", SIZE, (70, 90, 110)).save(path, format="TIFF", tiffinfo=ifd)
    return Path(path)


#: ``float()`` of a tag on Pillow 12.1.1: raises ZeroDivisionError.
raises_on_reading = numbers.Rational.__float__


def reads_nan(self):
    """``float()`` of a tag on Pillow 13.0.0: NaN for a zero denominator."""
    if self.denominator == 0:
        return math.nan
    return numbers.Rational.__float__(self)


def reading(float_of_tag):
    return mock.patch.object(IFDRational, "__float__", float_of_tag)


#: The readings every damaged-tag test runs under.
READINGS = (
    ("raises", lambda: reading(raises_on_reading)),
    ("nan", lambda: reading(reads_nan)),
    ("as this Pillow reads it", contextlib.nullcontext),
)


class _Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-damaged-dpi-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def scan(self, numerator, denominator, unit=INCHES):
        return make_scan(
            self.tmp / f"{numerator}-{denominator}-{unit}.tiff",
            numerator,
            denominator,
            unit,
        )


class UsableDpiTests(unittest.TestCase):
    """The shared rule: positive and finite, else no resolution at all."""

    def test_the_rule(self):
        self.assertEqual(depth.usable_dpi((1600.0, 1600.0)), (1600.0, 1600.0))
        self.assertEqual(depth.usable_dpi(300), (300.0,))
        for bad in (None, (), (0, 0), (-1, 5), (math.nan, 5), (5, math.inf), ("x", 1)):
            with self.subTest(raw=bad):
                self.assertIsNone(depth.usable_dpi(bad))

    def test_one_bad_value_spoils_the_pair(self):
        self.assertIsNone(depth.usable_dpi((1600.0, math.nan)))
        self.assertIsNone(depth.usable_dpi((1600.0, 0.0)))


class DescreenSmallFileTests(_Scratch):
    """A small damaged-tag file with a Descreen step previews and saves."""

    def preview(self, path):
        before = path.read_bytes()
        with Image.open(path) as im:
            picture = render.render_proxy(im, Recipe(ops=[DESCREEN]))
            self.assertIsNone(descreen.picture_dpi(im))
        self.assertEqual(picture.size, SIZE)
        self.assertEqual(path.read_bytes(), before)

    def test_preview_never_fails_for_a_damaged_tag(self):
        for name, context in READINGS:
            for numerator, denominator in DAMAGED:
                with self.subTest(reading=name, resolution=f"{numerator}/{denominator}"):
                    scan = self.scan(numerator, denominator)
                    with context():
                        self.preview(scan)

    def test_save_with_descreen_gives_a_copy_without_dpi(self):
        for name, context in READINGS:
            for numerator, denominator in DAMAGED:
                with self.subTest(reading=name, resolution=f"{numerator}/{denominator}"):
                    scan = self.scan(numerator, denominator)
                    scan = scan.rename(self.tmp / f"{name[:3]}-{scan.name}")
                    with context():
                        result = edit_io.save_edit(str(scan), Recipe(ops=[DESCREEN]))
                        self.assertTrue(result["ok"], result["message"])
                        self.assertIsNone(depth.recorded_dpi(result["render"]))


class ArchiveCatalogueTests(_Scratch):
    """A dated file with a damaged tag keeps its details in the catalogue."""

    def ingest(self, folder):
        db = archive_db.open_archive(self.tmp / f"{folder.name}.sqlite")
        try:
            report = db.ingest_folder(folder)
            return report, [dict(frame) for frame in db.frames()]
        finally:
            db.close()

    def test_date_scanner_size_and_mode_are_kept_without_a_resolution(self):
        for name, context in READINGS:
            for numerator, denominator in DAMAGED:
                with self.subTest(reading=name, resolution=f"{numerator}/{denominator}"):
                    folder = self.tmp / f"roll-{name[:3]}-{numerator}-{denominator}"
                    folder.mkdir()
                    scan = make_scan(
                        folder / "dated.tiff", numerator, denominator, tags=DATED
                    )
                    before = scan.read_bytes()
                    with context():
                        report, frames = self.ingest(folder)
                    self.assertEqual(report["added"], [str(scan)])
                    self.assertEqual(len(frames), 1)
                    frame = frames[0]
                    self.assertEqual(frame["capture_time"], "2026-12-01T09:30:00+00:00")
                    self.assertEqual(frame["device"], "EPSON Perfection V550")
                    self.assertEqual(
                        json.loads(frame["scan_settings"]),
                        {"size": list(SIZE), "mode": "RGB"},
                    )
                    self.assertEqual(scan.read_bytes(), before)


class NormalResolutionTests(_Scratch):
    def test_a_1600_dpi_scan_keeps_its_dpi_in_the_preview_and_the_copy(self):
        scan = self.scan(1600, 1)
        for name, context in READINGS:
            with self.subTest(reading=name), context():
                with Image.open(scan) as im:
                    self.assertEqual(descreen.picture_dpi(im), 1600.0)
                result = edit_io.save_edit(str(scan), Recipe(ops=[LEVELS]))
                self.assertTrue(result["ok"], result["message"])
                self.assertEqual(depth.recorded_dpi(result["render"]), (1600.0, 1600.0))


@unittest.skipUnless(GTK_AVAILABLE, "GTK4/libadwaita with a display required")
class EditPaneOpensDamagedFileTests(_Scratch):
    def setUp(self):
        super().setUp()
        from studio.ui.edit_page import EditPage

        patch = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.page = EditPage(presets_dir=self.tmp / "presets")
        self.toasts = []
        self.page.show_toast = self.toasts.append
        self.addCleanup(self._spin, lambda: False, 0.2)

    def _spin(self, done, timeout=5.0):
        context = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if done():
                return True
            if not context.iteration(False):
                time.sleep(0.005)
        return done()

    def open_and_wait(self, path):
        before = Path(path).read_bytes()
        self.assertEqual(self.page.open_files([str(path)]), 1)
        loaded = self._spin(
            lambda: self.page.get_current_base() is not None
            or any("Could not open" in t for t in self.toasts)
        )
        self.assertTrue(loaded, "the load never finished")
        self.assertEqual(self.toasts, [], "the file failed to open")
        self.assertIsNotNone(self.page.get_current_base())
        self.assertEqual(Path(path).read_bytes(), before)
        return self.page._docs[str(path)]["dpi"]

    def test_a_damaged_tag_opens_at_the_default_resolution(self):
        for name, context in READINGS:
            for numerator, denominator in DAMAGED:
                with self.subTest(reading=name, resolution=f"{numerator}/{denominator}"):
                    scan = self.scan(numerator, denominator)
                    scan = scan.rename(self.tmp / f"{name[:3]}-{scan.name}")
                    self.toasts.clear()
                    with context():
                        self.assertEqual(self.open_and_wait(scan), DEFAULT_DPI)

    def test_a_1600_dpi_scan_opens_at_1600_dpi(self):
        for name, context in READINGS:
            with self.subTest(reading=name), context():
                scan = self.scan(1600, 1)
                scan = scan.rename(self.tmp / f"{name[:3]}-{scan.name}")
                self.assertEqual(self.open_and_wait(scan), (1600.0, 1600.0))


if __name__ == "__main__":
    unittest.main()
