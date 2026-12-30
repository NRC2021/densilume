"""Issue #99 — the ``descreen`` op (``studio/ops/descreen.py``).

The acceptance list of #99, one class each:

- ``ScreenEnergyTests``: on a synthetic halftone fixture, the energy of the
  Fourier component at the screen frequency drops by at least 80%. It is
  measured with a direct, windowed Fourier sum at the screen's own
  frequency vectors (pure Python: numpy is not in the app's environment),
  before and after, for every lpi preset, with and without re-sharpening,
  in grey and in colour.
- ``NoOpTests``: lpi 0 changes nothing.

Plus: the picture is kept (the tone under the dots survives), the op
contract every op follows (validation, a new image, the input untouched),
canonical-order registration, and a render of a file that leaves the
original's bytes alone.

After Luz's review of PR #294 the op stores only ``lpi`` and reads the
picture's resolution from its ``dpi`` tag:

- ``ResolutionTests``: the live preview (a reduced copy) and the saved file
  blur by the same physical distance, and one step pasted onto a 1200 dpi
  and a 2400 dpi scan of the page removes the screen from both.
- ``RegistrationTests``: descreen runs before Smart Heal
  (``defect_repair``), which takes the dots for dust.

Issue: https://github.com/NRC2021/densilume/issues/99

Run from the repo root:

    python3 -m unittest tests.test_descreen -v
"""

import cmath
import math
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image, ImageFilter  # noqa: E402

from studio import ops as oplib  # noqa: E402
from studio import render  # noqa: E402
from studio.ops import descreen  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

SIZE = 96
#: Required drop in the screen frequency's energy (the issue's 80%).
MAX_REMAINING = 0.20


def pixels(image):
    """The image's pixel values as a list (Pillow 12.1 renamed getdata)."""
    getter = getattr(image, "get_flattened_data", None) or image.getdata
    return list(getter())


def tone(x, y):
    """The picture under the screen: a smooth ramp from 0.3 to 0.7 across."""
    return 0.3 + 0.4 * (x + y) / (2 * (SIZE - 1))


def halftone(period, size=SIZE, dpi=None):
    """A 45-degree AM halftone screen of ``period`` px as an "L" image.

    Each dot is switched on where the picture's tone exceeds a cosine
    threshold, so the dot size follows the picture: black dots on white
    paper, like a printed page. ``dpi`` sets the picture's resolution tag
    (default: 100 lpi, so the screen is ``period`` px at ``100 * period``).
    """
    image = Image.new("L", (size, size))
    values = []
    root2 = math.sqrt(2)
    for y in range(size):
        for x in range(size):
            u, v = (x + y) / root2, (x - y) / root2
            threshold = 0.5 + 0.25 * (
                math.cos(2 * math.pi * u / period) + math.cos(2 * math.pi * v / period)
            )
            values.append(255 if tone(x, y) > threshold else 0)
    image.putdata(values)
    image.info["dpi"] = (dpi or 100 * period,) * 2
    return image


def screen_frequencies(period):
    """The screen's two fundamental frequency vectors, in cycles per pixel."""
    f = 1.0 / (period * math.sqrt(2))
    return [(f, f), (f, -f)]


def screen_energy(image, period):
    """Squared Fourier magnitude at the screen's frequencies (a Hann window
    keeps the picture's low frequencies from leaking into the measurement).
    Grey value of ``image``; for colour, the mean over the bands."""
    bands = [image] if image.mode == "L" else list(image.split())
    total = 0.0
    for band in bands:
        data = pixels(band)
        size = band.size[0]
        mean = sum(data) / len(data)
        for fx, fy in screen_frequencies(period):
            acc = 0j
            for y in range(size):
                wy = 0.5 - 0.5 * math.cos(2 * math.pi * y / (size - 1))
                for x in range(size):
                    wx = 0.5 - 0.5 * math.cos(2 * math.pi * x / (size - 1))
                    acc += (
                        wx * wy * (data[y * size + x] - mean)
                        * cmath.exp(-2j * math.pi * (fx * x + fy * y))
                    )
            total += abs(acc) ** 2
    return total / len(bands)


def mean_abs_error_to_tone(image):
    """How far the image is from the picture under the dots (0..255)."""
    data = pixels(image.convert("L"))
    size = image.size[0]
    inner = range(6, size - 6)  # away from the blurred edges
    return sum(
        abs(data[y * size + x] - 255 * tone(x, y)) for y in inner for x in inner
    ) / (len(inner) ** 2)


class ScreenEnergyTests(unittest.TestCase):
    """On a synthetic halftone fixture the screen frequency loses at least 80%."""

    def check(self, lpi, dpi, resharpen=0.0, mode="L"):
        period = dpi / lpi
        source = halftone(period, dpi=dpi)
        if mode == "RGB":
            source = Image.merge("RGB", (source, source.point(lambda v: 255 - v), source))
            source.info["dpi"] = (dpi, dpi)
        before = screen_energy(source, period)
        out = descreen.apply_pil(source, {"lpi": lpi, "resharpen": resharpen})
        after = screen_energy(out, period)
        self.assertGreater(before, 1e6, "the fixture has no screen to remove")
        self.assertLessEqual(
            after / before,
            MAX_REMAINING,
            f"lpi {lpi} @ {dpi} dpi, resharpen {resharpen}: "
            f"{100 * (1 - after / before):.1f}% removed",
        )
        return before, after

    def test_every_preset_drops_the_screen_energy_by_80_percent(self):
        for lpi in descreen.LPI_PRESETS:
            with self.subTest(lpi=lpi):
                self.check(lpi, dpi=lpi * 4)  # a screen 4 px across

    def test_the_drop_is_far_beyond_the_minimum(self):
        before, after = self.check(100, 400)
        self.assertLess(after / before, 0.02)

    def test_a_screen_that_is_not_a_whole_number_of_pixels(self):
        self.check(133, 400)  # 3.0075 px
        self.check(85, 400)  # 4.7059 px
        self.check(175, 600)  # 3.4286 px

    def test_re_sharpening_does_not_bring_the_screen_back(self):
        for resharpen in (0.5, 1.0):
            with self.subTest(resharpen=resharpen):
                self.check(100, 400, resharpen=resharpen)

    def test_colour_images_too(self):
        self.check(100, 400, mode="RGB")
        self.check(100, 400, resharpen=1.0, mode="RGB")

    def test_the_fixture_itself_has_its_energy_at_the_screen_frequency(self):
        """The measure is not blind: the screen frequency stands far above a
        frequency that is not in the picture."""
        period = 4.0
        source = halftone(period)
        peak = screen_energy(source, period)
        off = screen_energy(source, 4.0 * 1.37)  # a frequency the screen does not use
        self.assertGreater(peak, 20 * off)

    def test_the_picture_under_the_dots_is_kept(self):
        source = halftone(4.0)
        out = descreen.apply_pil(source, {"lpi": 100})
        # The raw halftone is far from the tone (it is only black or white);
        # the descreened picture is close to it.
        self.assertLess(mean_abs_error_to_tone(out), 20)
        self.assertGreater(mean_abs_error_to_tone(source), 60)
        mean_before = sum(pixels(source)) / SIZE**2
        mean_after = sum(pixels(out)) / SIZE**2
        self.assertAlmostEqual(mean_before, mean_after, delta=3)

    def test_a_wrong_screen_frequency_does_not_do_the_job(self):
        """The result depends on what you pick: a 65 lpi low-pass on a 200 lpi
        screen's scan is much gentler than the right one."""
        source = halftone(4.0)  # a 4 px screen
        right = descreen.apply_pil(source, {"lpi": 100})
        gentle = descreen.apply_pil(source, {"lpi": 200})
        self.assertLess(screen_energy(right, 4.0), screen_energy(gentle, 4.0))


class NoOpTests(unittest.TestCase):
    """A no-op at 0."""

    def test_lpi_zero_returns_the_same_pixels_in_a_new_image(self):
        source = halftone(4.0)
        for params in (
            {"lpi": 0},
            {},
            {"lpi": 0, "resharpen": 1.0},
        ):
            with self.subTest(params=params):
                out = descreen.apply_pil(source, params)
                self.assertIsNot(out, source)
                self.assertEqual(out.mode, source.mode)
                self.assertEqual(pixels(out), pixels(source))
                self.assertTrue(descreen.is_identity(params))

    def test_lpi_zero_in_colour_and_through_a_recipe(self):
        source = Image.merge("RGB", [halftone(4.0)] * 3)
        out, steps = oplib.apply_ops(source, [{"op": "descreen", "v": 1, "lpi": 0}])
        self.assertEqual(pixels(out), pixels(source))
        self.assertEqual(steps, ["descreen"])

    def test_the_default_op_is_off(self):
        self.assertEqual(descreen.validate({}), {"lpi": 0, "resharpen": 0.0})
        self.assertTrue(descreen.is_identity({}))
        self.assertFalse(descreen.is_identity({"lpi": 100}))


class OpContractTests(unittest.TestCase):
    """What every op promises."""

    def test_the_input_is_never_changed(self):
        source = halftone(4.0)
        before = (source.mode, source.size, source.tobytes())
        for params in ({"lpi": 100}, {"lpi": 100, "resharpen": 1.0}):
            descreen.apply_pil(source, params)
            self.assertEqual((source.mode, source.size, source.tobytes()), before)

    def test_bad_parameters_raise_value_error(self):
        cases = {
            "lpi below the presets": {"lpi": 64},
            "lpi 1": {"lpi": 1},
            "lpi above the presets": {"lpi": 201},
            "negative lpi": {"lpi": -100},
            "lpi a bool": {"lpi": True},
            "lpi text": {"lpi": "150"},
            "lpi fractional": {"lpi": 100.5},
            "lpi not finite": {"lpi": float("inf")},
            "dpi is no longer a parameter": {"lpi": 100, "dpi": 400},
            "resharpen negative": {"lpi": 100, "resharpen": -0.1},
            "resharpen too much": {"lpi": 100, "resharpen": 1.01},
            "resharpen nan": {"lpi": 100, "resharpen": float("nan")},
            "unknown parameter": {"lpi": 100, "radius": 2},
            "not a dict": [100],
        }
        for name, params in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    descreen.validate(params)
                with self.assertRaises(ValueError):
                    descreen.apply_pil(halftone(4.0), params)

    def test_every_preset_and_the_range_ends_are_accepted(self):
        for lpi in (*descreen.LPI_PRESETS, 65, 200, 0):
            self.assertEqual(descreen.validate({"lpi": lpi})["lpi"], lpi)
        self.assertEqual(descreen.validate({"lpi": 100.0})["lpi"], 100)
        self.assertEqual(descreen.LPI_PRESETS[0], 65)
        self.assertEqual(descreen.LPI_PRESETS[-1], 200)

    def test_the_screen_period_and_blur_follow_dpi_over_lpi(self):
        self.assertEqual(descreen.screen_period_px(100, 400), 4.0)
        self.assertAlmostEqual(descreen.blur_sigma(100, 400), 1.6)
        self.assertGreater(descreen.blur_sigma(65, 400), descreen.blur_sigma(200, 400))
        with self.assertRaises(ValueError):
            descreen.screen_period_px(0, 400)

    def test_modes(self):
        source = halftone(4.0)
        for mode in ("L", "RGB", "RGBA", "P", "1"):
            with self.subTest(mode):
                image = source.convert(mode)
                image.info["dpi"] = (400, 400)
                out = descreen.apply_pil(image, {"lpi": 100})
                self.assertIn(out.mode, ("L", "RGB"))
                self.assertEqual(out.size, image.size)

    def test_a_tiny_image_does_not_fail(self):
        tiny = Image.new("RGB", (1, 1), (9, 9, 9))
        tiny.info["dpi"] = (4800, 4800)
        out = descreen.apply_pil(tiny, {"lpi": 65})
        self.assertEqual(out.size, (1, 1))

    def test_the_op_declares_what_every_op_declares(self):
        self.assertEqual((descreen.ID, descreen.VERSION, descreen.LABEL), ("descreen", 1, "descreen"))
        self.assertIsNone(getattr(descreen, "lut", None))  # spatial: it breaks a LUT run


class RegistrationTests(unittest.TestCase):
    """The op sits in canonical order, on raw scan pixels."""

    def test_it_is_registered_and_ordered(self):
        order = oplib.CANONICAL_ORDER
        self.assertIs(oplib.REGISTRY["descreen"], descreen)
        self.assertEqual(order[order.index("geometry") + 1], "descreen")
        self.assertEqual(order[order.index("descreen") + 1], "defect_repair")
        self.assertEqual(order[order.index("defect_repair") + 1], "retouch")
        self.assertLess(order.index("descreen"), order.index("invert"))
        self.assertLess(order.index("descreen"), order.index("sharpen"))

    def test_a_recipe_validates_in_order_and_rejects_the_wrong_order(self):
        good = [
            {"op": "descreen", "v": 1, "lpi": 133},
            {"op": "defect_repair", "v": 1, "sensitivity": 50},
            {"op": "sharpen", "v": 1, "amount": 1.0},
        ]
        recipe = Recipe(ops=good)
        self.assertEqual(recipe.ops[0]["lpi"], 133)
        self.assertEqual(Recipe.from_dict(recipe.to_dict()).ops, recipe.ops)
        with self.assertRaises(ValueError):
            Recipe(ops=list(reversed(good)))
        with self.assertRaises(ValueError):
            Recipe(ops=[{"op": "descreen", "v": 2, "lpi": 100}])
        with self.assertRaises(ValueError):
            Recipe(ops=[{"op": "descreen", "v": 1, "lpi": 30}])

    def test_the_new_slot_does_not_disturb_older_recipes(self):
        old = [
            {"op": "defect_repair", "v": 1, "sensitivity": 50},
            {"op": "sharpen", "v": 1, "amount": 1.0},
        ]
        self.assertEqual([op["op"] for op in Recipe(ops=old).ops], ["defect_repair", "sharpen"])

    def test_render_runs_it_and_names_the_step(self):
        source = halftone(4.0)
        recipe = Recipe(ops=[{"op": "descreen", "v": 1, "lpi": 100}])
        out, steps = render.render(source, recipe)
        self.assertEqual(steps, ["descreen"])
        self.assertLess(screen_energy(out, 4.0), 0.2 * screen_energy(source, 4.0))


class ResolutionTests(unittest.TestCase):
    """The step is independent of resolution (Luz's review of PR #294)."""

    def test_the_resolution_comes_from_the_picture(self):
        self.assertEqual(descreen.picture_dpi(halftone(4.0, dpi=400)), 400.0)
        image = Image.new("L", (4, 4))
        self.assertIsNone(descreen.picture_dpi(image))
        for bad in (0, -300, (0, 0), "x", (float("nan"), 300)):
            image.info["dpi"] = bad
            with self.subTest(bad=bad):
                self.assertIsNone(descreen.picture_dpi(image))
        image.info["dpi"] = (300, 600)
        self.assertEqual(descreen.picture_dpi(image), 450.0)

    def test_a_picture_without_a_resolution_is_left_unchanged(self):
        source = halftone(4.0)
        del source.info["dpi"]
        out = descreen.apply_pil(source, {"lpi": 100, "resharpen": 1.0})
        self.assertIsNot(out, source)
        self.assertEqual(pixels(out), pixels(source))

    def test_one_step_removes_the_screen_at_1200_and_2400_dpi(self):
        """A step made on one scan and pasted onto a scan of the same page at
        twice the resolution still removes the screen: only lpi travels."""
        step = {"lpi": 150, "resharpen": 0.0}
        for dpi in (1200, 2400):
            with self.subTest(dpi=dpi):
                period = dpi / 150  # 8 px, then 16 px
                source = halftone(period, size=128, dpi=dpi)
                out = descreen.apply_pil(source, step)
                self.assertLessEqual(
                    screen_energy(out, period) / screen_energy(source, period), MAX_REMAINING
                )

    def test_render_proxy_scales_the_resolution_of_its_reduced_copy(self):
        big = Image.new("RGB", (2400, 1600))
        big.info["dpi"] = (1200, 1200)
        seen = {}

        def spy(image, recipe):
            seen["dpi"] = image.info.get("dpi")
            seen["size"] = image.size
            return image, []

        original_render = render.render
        render.render = spy
        try:
            render.render_proxy(big, Recipe(ops=[]), max_edge=1200)
        finally:
            render.render = original_render
        self.assertEqual(seen["size"], (1200, 800))
        self.assertAlmostEqual(seen["dpi"][0], 600.0)
        self.assertAlmostEqual(seen["dpi"][1], 600.0)
        self.assertEqual(big.info["dpi"], (1200, 1200))  # the source is untouched
        untagged = Image.new("RGB", (2400, 1600))
        render.render = spy
        try:
            render.render_proxy(untagged, Recipe(ops=[]), max_edge=1200)
        finally:
            render.render = original_render
        self.assertIsNone(seen["dpi"])

    def test_the_preview_and_the_saved_file_agree(self):
        """The live preview blurs by the same physical distance as the saved
        file: the preview of a 4x-reduced copy matches the saved file reduced
        the same way, and the screen is gone from both."""
        dpi, lpi = 1600, 100  # a 16 px screen at full size, 4 px in the preview
        full = halftone(dpi / lpi, size=384, dpi=dpi)
        recipe = Recipe(ops=[{"op": "descreen", "v": 1, "lpi": lpi}])
        preview = render.render_proxy(full, recipe, max_edge=96)
        saved = render.render(full, recipe)[0]
        saved_small = saved.resize(preview.size, Image.Resampling.BILINEAR)
        diff = [abs(a - b) for a, b in zip(pixels(preview), pixels(saved_small))]
        self.assertLess(sum(diff) / len(diff), 6)
        # The old behaviour (a blur in preview pixels set for the full-size
        # dpi) is four times too wide and far from the saved file.
        too_soft = preview.filter(ImageFilter.GaussianBlur(radius=descreen.blur_sigma(lpi, dpi)))
        diff_old = [abs(a - b) for a, b in zip(pixels(too_soft), pixels(saved_small))]
        self.assertGreater(sum(diff_old) / len(diff_old), sum(diff) / len(diff))
        thumb = full.resize(preview.size, Image.Resampling.BILINEAR)
        self.assertLess(screen_energy(preview, 4.0), 0.2 * screen_energy(thumb, 4.0))

    def test_descreen_runs_before_smart_heal_in_a_render(self):
        """Smart Heal sees the dots as dust; with descreen first, a recipe that
        holds both gives what descreen alone gives, near enough."""
        source = halftone(8.0, size=128, dpi=800).convert("RGB")
        both = Recipe(ops=[
            {"op": "descreen", "v": 1, "lpi": 100},
            {"op": "defect_repair", "v": 1, "sensitivity": 50},
        ])
        alone = Recipe(ops=[{"op": "descreen", "v": 1, "lpi": 100}])
        out_both, steps = render.render(source, both)
        self.assertEqual(steps, ["descreen", oplib.REGISTRY["defect_repair"].LABEL])
        out_alone = render.render(source, alone)[0]
        diff = [abs(a - b) for a, b in zip(pixels(out_both.convert("L")), pixels(out_alone.convert("L")))]
        self.assertLess(sum(diff) / len(diff), 4)


class ManualTests(unittest.TestCase):
    """The manual documents the step, its values and its limits."""

    def test_the_manual_names_the_step_its_values_and_presets(self):
        manual = " ".join(
            (REPO_ROOT / "docs" / "USER_MANUAL.md").read_text(encoding="utf-8").split()
        )
        self.assertIn("### Descreening a printed original", manual)
        for needle in ("`lpi`", "`resharpen`", "`descreen`", "before `Smart Heal`"):
            self.assertIn(needle, manual)
        for lpi in descreen.LPI_PRESETS:
            self.assertIn(str(lpi), manual)
        self.assertIn(f"from {descreen.LPI_MIN} to {descreen.LPI_MAX}", manual)


class RenderFileTests(unittest.TestCase):
    """A saved render leaves the original alone."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-descreen-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = self.tmp / "page.tiff"
        halftone(4.0).convert("RGB").save(self.src, format="TIFF", dpi=(400, 400))
        self.recipe = Recipe(ops=[{"op": "descreen", "v": 1, "lpi": 100}])

    def test_the_original_is_byte_identical_after_a_render(self):
        before = (self.src.read_bytes(), self.src.stat().st_mtime_ns)
        result = render.render_file(self.src, self.recipe, self.tmp / "out.tiff")
        self.assertTrue(result["success"], result["error"])
        self.assertEqual(result["steps"], ["descreen"])
        self.assertEqual((self.src.read_bytes(), self.src.stat().st_mtime_ns), before)
        with Image.open(self.tmp / "out.tiff") as out:
            self.assertLess(screen_energy(out.convert("L"), 4.0), 0.2 * screen_energy(halftone(4.0), 4.0))

    def test_a_deeper_output_falls_back_honestly(self):
        """A spatial op cannot ride the 16/48-bit path: the render says so
        and writes the 8-bit file with the op applied, never without it."""
        result = render.render_file(self.src, self.recipe, self.tmp / "deep.tiff", depth="48")
        self.assertTrue(result["success"], result["error"])
        self.assertEqual(result["backend"], "pil")
        self.assertEqual(result["bits_per_sample"], 8)
        self.assertIn("deep render unavailable", result["error"])
        self.assertEqual(result["steps"], ["descreen"])


if __name__ == "__main__":
    unittest.main()
