"""Issue #371 — the live preview works for a large file with a damaged
resolution tag.

A TIFF from another program can record its resolution as 0/0 or 1/0. For
a picture over 1200 px on its long edge, ``render.proxy_image`` makes the
reduced copy that the live preview (``render_proxy``) renders and the
densitometer's "before" reading samples, and ``_scale_dpi`` scales that
copy's ``dpi``. Reading such a tag raises ``ZeroDivisionError`` on a
Pillow whose ``IFDRational`` has no ``__float__`` of its own (12.1.1
falls back on numerator / denominator) and gives NaN on others (13.0.0).
The first failed the preview with "division by zero"; the second copied
the NaN into the preview's ``dpi``. A resolution that is not a positive,
finite number now counts as none: the reduced picture has no ``dpi``. A
normal resolution is still scaled as before.

Each reading is forced on whichever Pillow runs the tests by patching
``IFDRational.__float__``, and the file is also read as this Pillow reads
it. Pure PIL, no GTK. No scanner or installed tool is touched, and the
file is never modified.

Issue: https://github.com/NRC2021/densilume/issues/371

Run from the repo root:

    python3 -m unittest tests.test_preview_damaged_dpi -v
"""

import contextlib
import math
import numbers
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, TiffImagePlugin  # noqa: E402
from PIL.TiffImagePlugin import IFDRational  # noqa: E402

from studio import render  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The issue's file: over 1200 px on its long edge, so the preview is reduced.
SIZE = (1600, 1000)
PREVIEW_SIZE = (1200, 750)
DAMAGED = ((0, 0), (1, 0))
INCHES, CENTIMETRES = 2, 3
LEVELS = {"op": "levels", "v": 1, "black": 12, "mid": 1.3, "white": 235}


def make_scan(path, numerator, denominator, unit=INCHES):
    """A 1600x1000 TIFF whose resolution tags hold ``numerator/denominator``.

    Densilume never writes a 0/0 or 1/0 tag, but TIFFs from other programs
    can (as ``tests/test_edit_dpi.py`` builds them, at the issue's size).
    """
    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[282] = IFDRational(numerator, denominator)  # XResolution
    ifd[283] = IFDRational(numerator, denominator)  # YResolution
    ifd[296] = unit  # ResolutionUnit
    Image.new("RGB", SIZE, (70, 90, 110)).save(path, format="TIFF", tiffinfo=ifd)
    return Path(path)


#: ``float()`` of a tag on Pillow 12.1.1: ``IFDRational`` has no
#: ``__float__`` of its own, so ``numbers.Rational``'s numerator /
#: denominator runs, which raises ZeroDivisionError for a 0/0 or 1/0 tag.
raises_on_reading = numbers.Rational.__float__


def reads_nan(self):
    """``float()`` of a tag on Pillow 13.0.0: NaN for a 0/0 or 1/0 tag."""
    if self.denominator == 0:
        return math.nan
    return numbers.Rational.__float__(self)


def reading(float_of_tag):
    """Read every resolution tag with ``float_of_tag``, whatever the Pillow."""
    return mock.patch.object(IFDRational, "__float__", float_of_tag)


class _Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-preview-dpi-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def scan(self, numerator, denominator, unit=INCHES):
        name = f"{numerator}-{denominator}-{unit}.tiff"
        return make_scan(self.tmp / name, numerator, denominator, unit)

    def previews(self, path):
        """``(render_proxy, proxy_image)`` pictures of ``path``; the file is untouched."""
        before = path.read_bytes()
        with Image.open(path) as im:
            tag = im.info.get("dpi")
            rendered = render.render_proxy(im, Recipe(ops=[LEVELS]))
            unrendered = render.proxy_image(im)  # the densitometer's "before"
            self.assertIs(im.info.get("dpi"), tag)  # the opened image is untouched
        self.assertEqual(path.read_bytes(), before)
        for picture in (rendered, unrendered):
            self.assertIsInstance(picture, Image.Image)
            self.assertEqual(picture.size, PREVIEW_SIZE)
        return rendered, unrendered

    def assert_preview_without_dpi(self, path):
        for picture in self.previews(path):
            self.assertNotIn("dpi", picture.info)


class DamagedResolutionTests(_Scratch):
    """A 0/0 or 1/0 tag: a picture with no ``dpi``, never an error."""

    def test_a_tag_that_raises_on_reading_gives_a_preview_without_dpi(self):
        for numerator, denominator in DAMAGED:
            with self.subTest(resolution=f"{numerator}/{denominator}"):
                scan = self.scan(numerator, denominator)
                with reading(raises_on_reading):
                    self.assert_preview_without_dpi(scan)

    def test_a_tag_read_as_nan_gives_a_preview_without_dpi(self):
        for numerator, denominator in DAMAGED:
            with self.subTest(resolution=f"{numerator}/{denominator}"):
                scan = self.scan(numerator, denominator)
                with reading(reads_nan):
                    self.assert_preview_without_dpi(scan)

    def test_the_tag_as_this_pillow_reads_it_gives_a_preview_without_dpi(self):
        """No patch: inches and centimetres, as the installed Pillow reads them."""
        for unit in (INCHES, CENTIMETRES):
            for numerator, denominator in DAMAGED:
                with self.subTest(resolution=f"{numerator}/{denominator}", unit=unit):
                    self.assert_preview_without_dpi(self.scan(numerator, denominator, unit))


class NormalResolutionTests(_Scratch):
    """A normal tag is still scaled to the reduced copy, as before."""

    def test_a_1600_dpi_scan_gives_a_1200_dpi_preview(self):
        scan = self.scan(1600, 1)
        for name, context in (
            ("as this Pillow reads it", contextlib.nullcontext()),
            ("numerator / denominator", reading(raises_on_reading)),
            ("NaN for a zero denominator", reading(reads_nan)),
        ):
            with self.subTest(reading=name), context:
                for picture in self.previews(scan):
                    self.assertEqual(picture.info.get("dpi"), (1200.0, 1200.0))


if __name__ == "__main__":
    unittest.main()
