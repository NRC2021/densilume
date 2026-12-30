"""Issue #283 — adjusted and multi-pass exposures keep the scan's dpi.

#208 made the 16/48/64-bit files keep the capture's dpi, but only when
they are made straight from the capture. An exposure with software
adjustments gets its deep file from ``<stem>_adjusted.tiff``
(``jobs.write_adjusted_outputs``), and a multi-pass or multi-sampled
exposure from the merged capture (``hdr``); both were saved without a
resolution, so the deep file said 1 dpi. Now both keep the dpi the
capture (or the reference pass) records, on the PIL path and on the
filmscan venv path, and a file without a resolution still gives files
without one. Pixels are unchanged.

Tests never touch the scanner. Venv classes skip without the filmscan
venv (``hdr.venv_available()`` / ``depth.venv_available()``).

Run from the repo root:

    python3 -m unittest tests.test_deep_output_dpi -v
"""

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

from PIL import Image, ImageDraw  # noqa: E402

from studio import depth, hdr, jobs  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

DPI = (2400.0, 2400.0)


def make_pass(path, shift=0, brightness=0, dpi=DPI):
    """An 8-bit RGB pass with some structure, saved with ``dpi`` (or none)."""
    image = Image.new("RGB", (96, 64), (60 + brightness, 80 + brightness, 100 + brightness))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20 + shift, 16, 50 + shift, 44), fill=(200, 150, 90))
    draw.ellipse((60 + shift, 10, 80 + shift, 30), fill=(30, 200, 60))
    extra = {"dpi": dpi} if dpi else {}
    image.save(path, format="TIFF", **extra)
    return Path(path)


def has_resolution_tags(path):
    with Image.open(path) as im:
        return 282 in im.tag_v2 and 283 in im.tag_v2


class _Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-dpi-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def assert_dpi(self, path, expected=DPI):
        self.assertEqual(depth.recorded_dpi(path), expected, f"{Path(path).name}")

    def snapshot(self, *paths):
        return {p: Path(p).read_bytes() for p in paths}

    def assert_unchanged(self, before):
        for path, data in before.items():
            self.assertEqual(Path(path).read_bytes(), data, f"{Path(path).name} was modified")


# --- the shared reader -----------------------------------------------------------


class RecordedDpiTests(_Scratch):
    def test_reads_the_recorded_dpi(self):
        self.assert_dpi(make_pass(self.tmp / "a.tiff"))

    def test_no_resolution_tags_is_none_not_one_dpi(self):
        path = make_pass(self.tmp / "a.tiff", dpi=None)
        with Image.open(path) as im:
            self.assertEqual(im.info.get("dpi"), (1, 1))  # what PIL alone would claim
        self.assertIsNone(depth.recorded_dpi(path))

    def test_an_unreadable_file_is_none(self):
        junk = self.tmp / "junk.tiff"
        junk.write_bytes(b"not a tiff")
        self.assertIsNone(depth.recorded_dpi(junk))
        self.assertIsNone(depth.recorded_dpi(self.tmp / "missing.tiff"))


# --- acceptance 1: the adjusted exposure -----------------------------------------


class AdjustedExposureTests(_Scratch):
    """The ``_adjusted.tiff`` and its 16-bit file keep the capture's dpi."""

    EXPOSURE = {"sharpen": 1.0, "levels": (10, 1.0, 240)}

    def write_adjusted(self, capture):
        with Image.open(capture) as im:
            im.load()
            adjusted_image, steps = jobs.apply_exposure_adjustments(im, self.EXPOSURE)
        adjusted = self.tmp / "scan_exposure01_adjusted.tiff"
        jobs.write_adjusted_outputs(self.EXPOSURE, str(capture), adjusted_image, str(adjusted), steps)
        return adjusted, adjusted_image

    def test_adjusted_file_and_its_16_bit_output_keep_the_dpi(self):
        capture = make_pass(self.tmp / "scan_exposure01.tiff")
        before = self.snapshot(capture)
        adjusted, _image = self.write_adjusted(capture)
        self.assert_dpi(adjusted)
        deep = self.tmp / "scan_exposure01_16.tiff"
        self.assertTrue(depth.convert_depth(str(adjusted), str(deep), "16-gray")["success"])
        self.assert_dpi(deep)
        self.assert_unchanged(before)

    def test_pixels_are_unchanged(self):
        capture = make_pass(self.tmp / "scan_exposure01.tiff")
        adjusted, image = self.write_adjusted(capture)
        with Image.open(adjusted) as written:
            self.assertEqual(written.tobytes(), image.tobytes())

    def test_a_capture_without_a_resolution_gives_an_adjusted_file_without_one(self):
        capture = make_pass(self.tmp / "scan_exposure01.tiff", dpi=None)
        adjusted, _image = self.write_adjusted(capture)
        self.assertFalse(has_resolution_tags(adjusted))

    @unittest.skipUnless(depth.venv_available(), "filmscan venv (tifffile/numpy) not available")
    def test_the_48_bit_output_keeps_the_dpi(self):
        capture = make_pass(self.tmp / "scan_exposure01.tiff")
        adjusted, _image = self.write_adjusted(capture)
        deep = self.tmp / "scan_exposure01_48.tiff"
        self.assertTrue(depth.convert_depth(str(adjusted), str(deep), "48-rgb")["success"])
        self.assert_dpi(deep)


# --- acceptance 2: merged and averaged passes, PIL path ----------------------------


class PilMergeTests(_Scratch):
    """Without the venv, merged/averaged/aligned files keep pass 0's dpi."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(hdr, "venv_available", lambda: False)
        patch.start()
        self.addCleanup(patch.stop)
        self.p0 = make_pass(self.tmp / "p0.tiff")
        self.p1 = make_pass(self.tmp / "p1.tiff", shift=2, brightness=20)
        self.before = self.snapshot(self.p0, self.p1)

    def tearDown(self):
        self.assert_unchanged(self.before)

    def test_merged_capture_and_its_16_bit_output_keep_the_dpi(self):
        merged = self.tmp / "merged.tiff"
        result = hdr.merge_passes([self.p0, self.p1], merged)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["method"], "pil")
        self.assert_dpi(merged)
        deep = self.tmp / "merged_16.tiff"
        self.assertTrue(depth.convert_depth(str(merged), str(deep), "16-gray")["success"])
        self.assert_dpi(deep)

    def test_averaged_capture_keeps_the_dpi(self):
        averaged = self.tmp / "averaged.tiff"
        self.assertTrue(hdr.average_passes([self.p0, self.p1], averaged)["success"])
        self.assert_dpi(averaged)

    def test_aligned_pass_keeps_the_dpi(self):
        aligned = self.tmp / "aligned.tiff"
        self.assertTrue(hdr.align_passes(self.p0, self.p1, aligned)["success"])
        self.assert_dpi(aligned)

    def test_the_reference_pass_decides(self):
        p2 = make_pass(self.tmp / "p2.tiff", dpi=(1200.0, 1200.0))
        merged = self.tmp / "merged.tiff"
        self.assertTrue(hdr.merge_passes([p2, self.p1], merged)["success"])
        self.assert_dpi(merged, (1200.0, 1200.0))

    def test_passes_without_a_resolution_give_a_merge_without_one(self):
        q0 = make_pass(self.tmp / "q0.tiff", dpi=None)
        q1 = make_pass(self.tmp / "q1.tiff", shift=2, dpi=None)
        merged = self.tmp / "merged.tiff"
        self.assertTrue(hdr.merge_passes([q0, q1], merged)["success"])
        self.assertFalse(has_resolution_tags(merged))

    def test_merged_pixels_are_unchanged(self):
        """Only the tags change: the pixels equal a merge saved without dpi."""
        merged = self.tmp / "merged.tiff"
        hdr.merge_passes([self.p0, self.p1], merged)
        q0 = make_pass(self.tmp / "q0.tiff", dpi=None)
        q1 = make_pass(self.tmp / "q1.tiff", shift=2, brightness=20, dpi=None)
        plain = self.tmp / "plain.tiff"
        hdr.merge_passes([q0, q1], plain)
        with Image.open(merged) as a, Image.open(plain) as b:
            self.assertEqual(a.tobytes(), b.tobytes())


# --- acceptance 2: the venv path ---------------------------------------------------


@unittest.skipUnless(hdr.venv_available(), "filmscan venv (cv2/numpy/tifffile) not available")
class VenvMergeTests(_Scratch):
    """With the venv, merged/averaged/aligned files keep the reference pass's dpi."""

    def setUp(self):
        super().setUp()
        self.p0 = make_pass(self.tmp / "p0.tiff")
        self.p1 = make_pass(self.tmp / "p1.tiff", shift=2, brightness=20)
        self.before = self.snapshot(self.p0, self.p1)

    def tearDown(self):
        self.assert_unchanged(self.before)

    def test_merged_capture_and_its_deep_outputs_keep_the_dpi(self):
        merged = self.tmp / "merged.tiff"
        result = hdr.merge_passes([self.p0, self.p1], merged)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["method"], "venv")
        self.assert_dpi(merged)
        for depth_id in ("16-gray", "48-rgb"):
            with self.subTest(depth=depth_id):
                deep = self.tmp / f"merged_{depth_id}.tiff"
                self.assertTrue(depth.convert_depth(str(merged), str(deep), depth_id)["success"])
                self.assert_dpi(deep)

    def test_averaged_capture_keeps_the_dpi(self):
        averaged = self.tmp / "averaged.tiff"
        result = hdr.average_passes([self.p0, self.p1], averaged, mode="median")
        self.assertTrue(result["success"], result)
        self.assert_dpi(averaged)

    def test_aligned_pass_keeps_the_dpi(self):
        aligned = self.tmp / "aligned.tiff"
        self.assertTrue(hdr.align_passes(self.p0, self.p1, aligned)["success"])
        self.assert_dpi(aligned)

    def test_passes_without_a_resolution_give_a_merge_without_one(self):
        """tifffile writes its 1/1 no-unit default, which reads as no dpi."""
        q0 = make_pass(self.tmp / "q0.tiff", dpi=None)
        q1 = make_pass(self.tmp / "q1.tiff", shift=2, dpi=None)
        merged = self.tmp / "merged.tiff"
        self.assertTrue(hdr.merge_passes([q0, q1], merged)["success"])
        with Image.open(merged) as im:
            unit = im.tag_v2.get(296)
            xres = im.tag_v2.get(282)
        self.assertIn(unit, (None, 1))  # no unit: not a real resolution
        self.assertIn(xres, (None, 1))


if __name__ == "__main__":
    unittest.main()
