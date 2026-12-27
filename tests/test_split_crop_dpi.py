"""Issue #334 — split crops keep the scan's dpi.

``framedetect.extract_frame`` saved each crop with no resolution tags,
so a crop of a 1600 dpi scan read as 1 dpi in other programs, and so
did the crop's adjusted file and its 16/48/64-bit outputs (they take
their dpi from the file they are made from, issue #283). The crop now
records the dpi its scan records; a scan with no resolution tags gives
a crop with none (no dpi is ever invented); the pixels and the scan
file are untouched. The end-to-end split-session checks (scanner
stubbed) are in ``tests/test_preview_window.py``
(``SplitScanSessionTests``).

Pure PIL, no GTK. Run from the repo root:

    python3 -m unittest tests.test_split_crop_dpi -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from studio import depth  # noqa: E402
from studio.framedetect import extract_frame  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

BOX = {"x0": 20, "y0": 10, "x1": 80, "y1": 50}


def make_scan(path, dpi=(1600.0, 1600.0), mode="RGB"):
    """A scan with some structure, saved with ``dpi`` (or none)."""
    image = Image.new("RGB", (120, 80), (60, 80, 100))
    draw = ImageDraw.Draw(image)
    draw.rectangle((30, 20, 70, 45), fill=(200, 150, 90))
    draw.ellipse((75, 10, 110, 40), fill=(30, 200, 60))
    if mode != "RGB":
        image = image.convert(mode)
    extra = {"dpi": dpi} if dpi else {}
    image.save(path, format="TIFF", **extra)
    return Path(path)


def has_resolution_tags(path):
    with Image.open(path) as im:
        return 282 in im.tag_v2 and 283 in im.tag_v2


class ExtractFrameDpiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-crop-dpi-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def crop(self, scan, name="crop.tiff", box=BOX):
        out = self.tmp / name
        result = extract_frame(str(scan), box, str(out))
        self.assertTrue(result["success"], result)
        return out

    def test_a_crop_of_a_1600_dpi_scan_records_1600_dpi(self):
        crop = self.crop(make_scan(self.tmp / "scan.tiff"))
        self.assertEqual(depth.recorded_dpi(crop), (1600.0, 1600.0))

    def test_a_crop_keeps_each_axis_of_the_scans_dpi(self):
        crop = self.crop(make_scan(self.tmp / "scan.tiff", dpi=(1200.0, 2400.0)))
        self.assertEqual(depth.recorded_dpi(crop), (1200.0, 2400.0))

    def test_a_crop_of_a_scan_without_resolution_tags_has_none(self):
        scan = make_scan(self.tmp / "scan.tiff", dpi=None)
        crop = self.crop(scan)
        self.assertFalse(has_resolution_tags(crop))
        self.assertIsNone(depth.recorded_dpi(crop))

    def test_a_grey_scan_crop_keeps_the_dpi_too(self):
        crop = self.crop(make_scan(self.tmp / "scan.tiff", mode="L"))
        self.assertEqual(depth.recorded_dpi(crop), (1600.0, 1600.0))

    def test_crop_pixels_are_unchanged_and_the_scan_is_byte_identical(self):
        scan = make_scan(self.tmp / "scan.tiff")
        before = scan.read_bytes()
        crop = self.crop(scan)
        plain = make_scan(self.tmp / "plain.tiff", dpi=None)
        with Image.open(crop) as got, Image.open(plain) as source:
            expected = source.crop((20, 10, 80, 50))
            self.assertEqual(got.size, expected.size)
            self.assertEqual(got.tobytes(), expected.tobytes())
        self.assertEqual(scan.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
