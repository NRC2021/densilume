"""Issue #353 — edited copies keep the scan's dpi.

A copy saved from the Edit pane (``Save Edited Copy``, ``Apply Preset to
All Files`` and a raw-archive re-edit, which all go through
``render.render_file``) recorded no resolution, so other programs read it
as 1 dpi. Now the 8-bit copy, the 16- and 48-bit copies written by the
filmscan venv worker, and the honest 8-bit fallback all record the dpi
the source file records (read with ``depth.recorded_dpi``, as #283 does).
A source without a resolution still gives a copy without one, and the
pixels and the description's recipe hash are exactly as before.

Tests never touch the scanner. The venv class skips without the filmscan
venv (``venv_worker.available()``); the fallback is forced by stubbing
``venv_worker.request``.

Run from the repo root:

    python3 -m unittest tests.test_edit_dpi -v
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

from PIL import Image, ImageDraw, TiffImagePlugin  # noqa: E402
from PIL.TiffImagePlugin import IFDRational  # noqa: E402

from studio import depth, edit_io, raw_archive, venv_worker  # noqa: E402
from studio import render as render_module  # noqa: E402
from studio.recipe import Recipe, recipe_hash  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

DPI = (1600.0, 1600.0)
LEVELS = {"op": "levels", "v": 1, "black": 12, "mid": 1.3, "white": 235}
NEEDS_VENV = unittest.skipUnless(venv_worker.available(), "filmscan venv unavailable")


def make_scan(path, dpi=DPI, mode="RGB"):
    """A small 8-bit scan with some structure, saved with ``dpi`` (or none)."""
    image = Image.new("RGB", (48, 32), (70, 90, 110))
    draw = ImageDraw.Draw(image)
    draw.rectangle((8, 6, 26, 24), fill=(210, 160, 80))
    draw.ellipse((30, 4, 44, 18), fill=(20, 190, 70))
    if mode != "RGB":
        image = image.convert(mode)
    extra = {"dpi": dpi} if dpi else {}
    image.save(path, format="TIFF", **extra)
    return Path(path)


def make_bad_resolution_scan(path, numerator, denominator):
    """A scan whose resolution tags hold ``numerator/denominator`` (e.g. 0/0).

    Densilume never writes one, but TIFFs from other programs can. Pillow
    reads such a tag as NaN or fails on it, depending on its version.
    """
    ifd = TiffImagePlugin.ImageFileDirectory_v2()
    ifd[282] = IFDRational(numerator, denominator)
    ifd[283] = IFDRational(numerator, denominator)
    ifd[296] = 2  # inches
    Image.new("RGB", (48, 32), (70, 90, 110)).save(path, format="TIFF", tiffinfo=ifd)
    return Path(path)


def has_resolution_tags(path):
    with Image.open(path) as im:
        return 282 in im.tag_v2 and 283 in im.tag_v2


def pixels_and_description(path):
    with Image.open(path) as im:
        return im.mode, im.size, im.tobytes(), im.tag_v2.get(270)


class _Scratch(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-edit-dpi-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.recipe = Recipe(ops=[LEVELS])

    def assert_dpi(self, path, expected=DPI):
        self.assertEqual(depth.recorded_dpi(path), expected, Path(path).name)

    def assert_no_dpi(self, path):
        """No resolution at all (PIL), or tifffile's 1/1 no-unit default."""
        self.assertIsNone(depth.recorded_dpi(path), Path(path).name)
        with Image.open(path) as im:
            self.assertIn(im.tag_v2.get(296), (None, 1))
            self.assertIn(im.tag_v2.get(282), (None, 1))

    def render(self, src, out, depth="8", recipe=None):
        result = render_module.render_file(src, recipe or self.recipe, out, depth=depth)
        self.assertTrue(result["success"], result)
        return result

    def no_venv(self):
        return mock.patch.object(
            venv_worker, "request", side_effect=venv_worker.VenvWorkerError("no venv")
        )


class EightBitCopyTests(_Scratch):
    def test_save_edited_copy_of_a_1600_dpi_scan_records_1600_dpi(self):
        scan = make_scan(self.tmp / "scan.tiff")
        before = scan.read_bytes()
        result = edit_io.save_edit(str(scan), self.recipe)
        self.assertTrue(result["ok"], result)
        self.assert_dpi(result["render"])
        self.assertEqual(scan.read_bytes(), before)

    def test_a_16_bit_grey_source_gives_an_8_bit_copy_with_its_dpi(self):
        scan = self.tmp / "grey16.tiff"
        Image.linear_gradient("L").resize((48, 32)).convert("I;16").save(
            scan, format="TIFF", dpi=DPI
        )
        self.render(scan, self.tmp / "out.tiff")
        self.assert_dpi(self.tmp / "out.tiff")

    def test_apply_preset_to_all_files_keeps_each_files_dpi(self):
        a = make_scan(self.tmp / "a.tiff")
        b = make_scan(self.tmp / "b.tiff", dpi=(800.0, 800.0))
        results = edit_io.apply_preset_to_files([str(a), str(b)], [LEVELS])
        self.assertTrue(all(r["ok"] for r in results), results)
        self.assert_dpi(results[0]["render"])
        self.assert_dpi(results[1]["render"], (800.0, 800.0))

    def test_a_raw_archive_re_edit_keeps_the_captures_dpi(self):
        scan = make_scan(self.tmp / "scan.tiff")
        archive = self.tmp / "roll_01"
        exported = raw_archive.export_raw_archive(str(scan), str(archive))
        self.assertTrue(exported["ok"], exported)

        class FakePage:
            def register_opener(self, opener, *_args):
                self.opener = opener

            def get_working_space(self):
                return "srgb"

            def _toast(self, message):
                raise AssertionError(message)

        page = FakePage()
        raw_archive.attach_to_edit_page(page)
        target = page.opener(str(archive))
        result = target.save(self.recipe)
        self.assertTrue(result["ok"], result)
        self.assertTrue(Path(result["render"]).parent.name.endswith("_renders"))
        self.assert_dpi(result["render"])

    def test_a_source_without_a_resolution_gives_a_copy_without_one(self):
        scan = make_scan(self.tmp / "scan.tiff", dpi=None)
        self.render(scan, self.tmp / "out.tiff")
        self.assertFalse(has_resolution_tags(self.tmp / "out.tiff"))

    def test_a_source_with_a_zero_resolution_still_saves(self):
        """PR #366 review: a 0/0 or 1/0 resolution counts as none, never an error."""
        for numerator, denominator in ((0, 0), (1, 0), (0, 1)):
            with self.subTest(resolution=f"{numerator}/{denominator}"):
                scan = make_bad_resolution_scan(
                    self.tmp / f"bad-{numerator}-{denominator}.tiff",
                    numerator,
                    denominator,
                )
                before = scan.read_bytes()
                self.assertIsNone(depth.recorded_dpi(scan))
                result = edit_io.save_edit(str(scan), self.recipe)
                self.assertTrue(result["ok"], result)
                self.assertFalse(has_resolution_tags(result["render"]))
                self.assertEqual(scan.read_bytes(), before)

    def test_pixels_and_description_are_as_before(self):
        """Same pixels and recipe hash as a copy of the same scan with no dpi."""
        with_dpi = make_scan(self.tmp / "with.tiff")
        without = make_scan(self.tmp / "without.tiff", dpi=None)
        first = self.render(with_dpi, self.tmp / "a.tiff")
        second = self.render(without, self.tmp / "b.tiff")
        self.assertEqual(first["recipe_hash"], recipe_hash(self.recipe))
        self.assertEqual(first["recipe_hash"], second["recipe_hash"])
        self.assertEqual(
            pixels_and_description(self.tmp / "a.tiff"),
            pixels_and_description(self.tmp / "b.tiff"),
        )
        self.assertIn(recipe_hash(self.recipe), pixels_and_description(self.tmp / "a.tiff")[3])


class FallbackCopyTests(_Scratch):
    """The deep render is unavailable: the honest 8-bit copy keeps the dpi."""

    def test_the_8_bit_fallback_records_1600_dpi(self):
        scan = make_scan(self.tmp / "scan.tiff")
        before = scan.read_bytes()
        for depth_id in ("16-gray", "48-rgb"):
            with self.subTest(depth=depth_id), self.no_venv():
                out = self.tmp / f"fallback-{depth_id}.tiff"
                result = self.render(scan, out, depth=depth_id)
                self.assertEqual(result["backend"], "pil")
                self.assertIn("8-bit", result["error"])
                self.assert_dpi(out)
        self.assertEqual(scan.read_bytes(), before)

    def test_a_fallback_from_a_source_without_a_resolution_has_none(self):
        scan = make_scan(self.tmp / "scan.tiff", dpi=None)
        with self.no_venv():
            self.render(scan, self.tmp / "out.tiff", depth="48-rgb")
        self.assertFalse(has_resolution_tags(self.tmp / "out.tiff"))

    def test_fallback_pixels_and_description_are_as_before(self):
        with_dpi = make_scan(self.tmp / "with.tiff")
        without = make_scan(self.tmp / "without.tiff", dpi=None)
        with self.no_venv():
            self.render(with_dpi, self.tmp / "a.tiff", depth="16-gray")
            self.render(without, self.tmp / "b.tiff", depth="16-gray")
        self.assertEqual(
            pixels_and_description(self.tmp / "a.tiff"),
            pixels_and_description(self.tmp / "b.tiff"),
        )

    def test_the_worker_is_handed_a_staged_copy_with_the_dpi(self):
        """Headless: the staged 8-bit input carries the source's dpi.

        A 16-bit grey source is narrowed and converted to RGB on a new
        image, so its staged copy had no resolution before the fix.
        """
        colour = make_scan(self.tmp / "colour.tiff")
        grey16 = self.tmp / "grey16.tiff"
        Image.linear_gradient("L").resize((48, 32)).convert("I;16").save(
            grey16, format="TIFF", dpi=DPI
        )
        for src, depth_id in ((colour, "48-rgb"), (grey16, "48-rgb"), (grey16, "16-gray")):
            with self.subTest(source=src.name, depth=depth_id):
                seen = {}

                def fake_request(op, **kwargs):
                    seen["dpi"] = depth.recorded_dpi(kwargs["input"])
                    raise venv_worker.VenvWorkerError("stubbed")

                with mock.patch.object(venv_worker, "request", side_effect=fake_request):
                    self.render(src, self.tmp / "out.tiff", depth=depth_id)
                self.assertEqual(seen["dpi"], DPI)


@NEEDS_VENV
class DeepCopyTests(_Scratch):
    """16-bit grey and 48-bit colour copies written by the venv worker."""

    def test_16_bit_grey_and_48_bit_colour_copies_record_1600_dpi(self):
        colour = make_scan(self.tmp / "colour.tiff")
        grey = make_scan(self.tmp / "grey.tiff", mode="L")
        before = {p: p.read_bytes() for p in (colour, grey)}
        for name, src, depth_id, bits in (
            ("grey-from-colour", colour, "16-gray", 16),
            ("grey-from-grey", grey, "16-gray", 16),
            ("colour", colour, "48-rgb", [16, 16, 16]),
        ):
            with self.subTest(name):
                out = self.tmp / f"out-{name}.tiff"
                result = self.render(src, out, depth=depth_id)
                self.assertEqual(result["backend"], "venv", result)
                self.assertEqual(result["bits_per_sample"], bits)
                self.assert_dpi(out)
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_save_edited_copy_at_48_bit_records_1600_dpi(self):
        scan = make_scan(self.tmp / "scan.tiff")
        recipe = Recipe(ops=[LEVELS], output={"depth": "48-rgb"})
        result = edit_io.save_edit(str(scan), recipe)
        self.assertTrue(result["ok"], result)
        self.assert_dpi(result["render"])

    def test_a_source_without_a_resolution_gives_a_deep_copy_without_one(self):
        scan = make_scan(self.tmp / "scan.tiff", dpi=None)
        for depth_id in ("16-gray", "48-rgb"):
            with self.subTest(depth=depth_id):
                out = self.tmp / f"{depth_id}.tiff"
                self.assertEqual(self.render(scan, out, depth=depth_id)["backend"], "venv")
                self.assert_no_dpi(out)

    def test_deep_pixels_and_description_are_as_before(self):
        with_dpi = make_scan(self.tmp / "with.tiff")
        without = make_scan(self.tmp / "without.tiff", dpi=None)
        for depth_id in ("16-gray", "48-rgb"):
            with self.subTest(depth=depth_id):
                a = self.tmp / f"a-{depth_id}.tiff"
                b = self.tmp / f"b-{depth_id}.tiff"
                self.render(with_dpi, a, depth=depth_id)
                self.render(without, b, depth=depth_id)
                self.assertEqual(pixels_and_description(a), pixels_and_description(b))
                self.assertIn(recipe_hash(self.recipe), pixels_and_description(a)[3])


if __name__ == "__main__":
    unittest.main()
