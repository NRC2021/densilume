"""Issue #83 (PAR-16): selective colour -- the op, its weighting and its panel tool.

Layers (scanner never involved; GUI classes use the display canary):

1. ``WeightingTests`` (headless) -- the public weighting API colour to
   grey (issue #84) reuses: ``hue_weight`` (raised cosine, exact 0 from
   ``width`` on, wraps around 360°), ``rgb_hue`` against ``colorsys``,
   ``chroma_factor``, ``pixel_weight`` (0 for every grey) and the six
   fixed ranges summing to 1 around the wheel at the default width.

2. ``SelectiveColorOpTests`` (headless) -- registry and schema, identity
   at the defaults, the ValueError contract naming
   ``selective_color.<param>``, the three acceptance criteria (shifting
   "red" leaves a pure-blue patch byte-identical; neutral pixels are
   untouched, byte-exact on a grey ramp; the mask matches the weight
   function on a hue-wheel fixture), zero-weight pixels byte-identical
   on a random fixture, the hue/saturation/lightness semantics, custom
   ranges, and inputs (pixels in memory and a TIFF on disk) untouched.

   ``HueShiftCapTests`` (headless) -- the applied hue shift is capped at
   ``0.9 × 2 × width / π``: the cap formula against the raised cosine's
   steepest slope, hue order never folding on the full 8-bit hue ring at
   every schema width with the shift at ±180, and a shift beyond the cap
   rendering byte-identical to the cap.

   ``RowStripTests`` (headless, issue #297) -- the render and the
   ``Show affected area`` mask run in strips of rows (``_rows``): strip
   output is byte-identical to whole-image output on an image taller
   than two strips with a ragged last strip, for the six hue vectors,
   the picked hues and every range at once, and the float planes are
   only ever built one strip at a time.

3. ``RenderIntegrationTests`` (headless) -- ``studio.render.render``
   runs the op between LUT runs and matches sequential ``apply_pil``;
   a 16/48-bit render refuses the op BY NAME and ``render_file`` falls
   back to 8-bit honestly, leaving the source file byte-identical.

4. ``SelectiveColorToolTests`` / ``AffectedAreaTests`` (display canary)
   -- the panel tool: identity defaults, one edit = one change, range
   switching is view-only, the custom hue row, the ``Hue shift`` bounds
   following ``Range width`` (narrowing it clamps stored shifts in ONE
   change; loading emits nothing), a recipe round trip
   through the AdjustmentPanel, the grey-file lock, and the view-only
   ``Show affected area`` mask driven through
   ``AdjustmentPanel.decorate_live_result``.

Issue: https://github.com/NRC2021/densilume/issues/83

Run from the repo root:

    python3 -m unittest tests.test_selective_color -v
"""

import colorsys
import hashlib
import math
import os
import random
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

import studio.ops as ops  # noqa: E402
import studio.render as render_module  # noqa: E402
from studio.ops import selective_color as sc  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir():
    return Path(
        tempfile.mkdtemp(prefix="pn-selective-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def pixels(image):
    """Every pixel of ``image`` as a list (Pillow 10..13 compatible)."""
    width, height = image.size
    return [image.getpixel((x, y)) for y in range(height) for x in range(width)]


def hue_wheel(steps=360):
    """A hue-wheel fixture: one column per hue, rows of falling S and V.

    Rows cover full colour, pastel, muted and near-grey pixels, so the
    chroma factor is exercised below and at its saturation point.
    """
    rows = ((1.0, 1.0), (0.6, 1.0), (1.0, 0.5), (0.3, 0.8), (0.05, 0.9), (0.15, 0.4))
    image = Image.new("RGB", (steps, len(rows)))
    data = []
    for saturation, value in rows:
        for x in range(steps):
            r, g, b = colorsys.hsv_to_rgb(x / steps, saturation, value)
            data.append(tuple(int(round(c * 255)) for c in (r, g, b)))
    image.putdata(data)
    return image


def grey_ramp():
    """256x1: every neutral grey 0..255."""
    image = Image.new("RGB", (256, 1))
    image.putdata([(v, v, v) for v in range(256)])
    return image


def random_rgb(size=(64, 48), seed=83):
    rng = random.Random(seed)
    image = Image.new("RGB", size)
    image.putdata(
        [
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range(size[0] * size[1])
        ]
    )
    return image


def full_saturation_ring():
    """1530x1: every fully saturated 8-bit hue once, in hue order.

    Max 255 and min 0 on every pixel (full saturation, HSL lightness
    one half); the third channel steps through all 255 values in each
    of the six sextants, so consecutive hues are 60/255 degrees apart.
    """
    data = []
    for sextant in range(6):
        for t in range(255):
            up, down = t, 255 - t
            data.append(
                (
                    (255, up, 0), (down, 255, 0), (0, 255, up),
                    (0, down, 255), (up, 0, 255), (255, 0, down),
                )[sextant]
            )
    image = Image.new("RGB", (len(data), 1))
    image.putdata(data)
    return image


def worst_hue_fold(image):
    """The largest backward step (degrees) of a 1-row image's hue sequence.

    The hues are unwrapped around 360 (each step taken as the shorter
    way round), then the result is the largest drop below the running
    maximum: 0 for a sequence that only rises or stays level, however
    slowly a fold creeps back.
    """
    raw = image.tobytes()
    hues = [sc.rgb_hue(*raw[i:i + 3]) for i in range(0, len(raw), 3)]
    unwrapped = [hues[0]]
    for before, after in zip(hues, hues[1:]):
        unwrapped.append(unwrapped[-1] + (after - before + 180.0) % 360.0 - 180.0)
    peak = unwrapped[0]
    worst = 0.0
    for value in unwrapped:
        peak = max(peak, value)
        worst = max(worst, peak - value)
    return worst


def cap_for(width):
    """The applied hue shift's cap, written out independently of the op."""
    return 0.9 * 2.0 * width / math.pi


#: One 8-bit level of a fully saturated pixel's moving channel, in hue
#: degrees: the most that rounding noise may step a hue backwards.
ONE_LEVEL_DEG = 60.0 / 255.0


def expected_mask_value(rgb, centers, width):
    total = sum(sc.pixel_weight(rgb, center, width) for center in centers)
    return int(255.0 * min(1.0, total) + 0.5)


#: Every range at once, every adjustment non-zero, the widest falloff.
EVERYTHING = {
    **{f"{name}_hue": 90.0 for name in sc.RANGES},
    **{f"{name}_saturation": 0.5 for name in sc.RANGES},
    **{f"{name}_lightness": -0.4 for name in sc.RANGES},
    "width": 180.0,
}


class WeightingTests(unittest.TestCase):
    def test_raised_cosine_shape(self):
        self.assertEqual(sc.hue_weight(0, 0, 60), 1.0)
        self.assertAlmostEqual(sc.hue_weight(30, 0, 60), 0.5, places=12)
        self.assertAlmostEqual(sc.hue_weight(-30, 0, 60), 0.5, places=12)
        self.assertAlmostEqual(
            sc.hue_weight(15, 0, 60), 0.5 * (1 + math.cos(math.pi / 4)), places=12
        )
        for hue in (60, 61, 120, 180, 240, 300):
            with self.subTest(hue=hue):
                self.assertEqual(sc.hue_weight(hue, 0, 60), 0.0)

    def test_wraps_around_360(self):
        self.assertAlmostEqual(
            sc.hue_weight(350, 10, 60), sc.hue_weight(30, 10, 60), places=12
        )
        self.assertAlmostEqual(sc.hue_weight(720, 0, 60), 1.0, places=12)
        self.assertAlmostEqual(sc.hue_weight(0, 360, 60), 1.0, places=12)

    def test_default_width_keeps_red_well_away_from_blue(self):
        self.assertEqual(sc.DEFAULT_WIDTH, 60.0)
        # Zero from 60 degrees on: blue is 120 degrees away.
        self.assertEqual(sc.hue_weight(240, 0), 0.0)
        self.assertEqual(sc.hue_weight(60, 0), 0.0)

    def test_fixed_ranges_sum_to_one_at_the_default_width(self):
        for hue in range(0, 360, 7):
            total = sum(sc.hue_weight(hue, center) for _, center in sc.FIXED_CENTERS)
            with self.subTest(hue=hue):
                self.assertAlmostEqual(total, 1.0, places=12)

    def test_hue_weight_value_error_contract(self):
        for args in (
            ("0", 0, 60), (0, None, 60), (True, 0, 60), (math.nan, 0, 60),
            (0, math.inf, 60), (0, 0, 9.9), (0, 0, 180.1), (0, 0, False),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                sc.hue_weight(*args)

    def test_pixel_helpers_value_error_contract(self):
        """rgb_hue, pixel_weight and hue_distance raise ValueError, like hue_weight.

        Before the fix they raised TypeError (``None``, strings) or
        silently returned a number for an impossible pixel: a negative
        channel gave a hue of 180, NaN gave a NaN hue, and a bool was
        taken as a channel.
        """
        for args in (
            ("a", "b", "c"), (None, 0, 0), (-10, 0, 0), (256, 0, 0),
            (True, False, False), (math.nan, 0, 0), (0, math.inf, 0),
        ):
            with self.subTest(rgb_hue=args), self.assertRaises(ValueError):
                sc.rgb_hue(*args)
        for rgb in (
            None, "abc", (1, 2), (1, 2, 3, 4), ("a", "b", "c"), (-50, 0, 0),
            (True, False, False), (math.nan, 0, 0), (300, 0, 0),
        ):
            with self.subTest(pixel_weight=rgb), self.assertRaises(ValueError):
                sc.pixel_weight(rgb, 0)
        # A grey pixel no longer skips the centre/width checks.
        for args in (((5, 5, 5), "x"), ((5, 5, 5), 0, 9.9)):
            with self.subTest(pixel_weight=args), self.assertRaises(ValueError):
                sc.pixel_weight(*args)
        for args in ((None, 0), ("a", 0), (math.nan, 0), (0, math.inf), (True, 0)):
            with self.subTest(hue_distance=args), self.assertRaises(ValueError):
                sc.hue_distance(*args)
        # Valid input is unchanged.
        self.assertEqual(sc.rgb_hue(255, 0, 0), 0.0)
        self.assertEqual(sc.rgb_hue(0.0, 0.0, 255.0), 240.0)
        self.assertEqual(sc.pixel_weight([255, 0, 0], 0), 1.0)
        self.assertEqual(sc.pixel_weight((9, 9, 9), 0), 0.0)
        self.assertEqual(sc.hue_distance(350, 10), 20.0)

    def test_rgb_hue_matches_colorsys(self):
        rng = random.Random(7)
        for _ in range(500):
            rgb = tuple(rng.randrange(256) for _ in range(3))
            h, s, _v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
            with self.subTest(rgb=rgb):
                if s == 0:
                    self.assertEqual(sc.rgb_hue(*rgb), 0.0)
                else:
                    self.assertAlmostEqual(sc.rgb_hue(*rgb), (h * 360.0) % 360.0, places=9)
        self.assertEqual(sc.rgb_hue(255, 0, 0), 0.0)
        self.assertEqual(sc.rgb_hue(255, 255, 0), 60.0)
        self.assertEqual(sc.rgb_hue(0, 0, 255), 240.0)

    def test_chroma_factor_and_greys(self):
        self.assertEqual(sc.chroma_factor(0), 0.0)
        self.assertEqual(sc.chroma_factor(32), 0.5)
        self.assertEqual(sc.chroma_factor(sc.CHROMA_FULL), 1.0)
        self.assertEqual(sc.chroma_factor(255), 1.0)
        for bad in (-1, 256, True, "1", math.nan):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sc.chroma_factor(bad)
        for value in range(256):
            for center in (0, 60, 120, 180, 240, 300):
                self.assertEqual(sc.pixel_weight((value,) * 3, center, 180), 0.0)

    def test_weight_image_matches_pixel_weight(self):
        wheel = hue_wheel(90)
        plane = sc.weight_image(wheel, 200.0, 45.0)
        self.assertEqual(plane.mode, "F")
        for rgb, value in zip(pixels(wheel), pixels(plane)):
            self.assertAlmostEqual(value, sc.pixel_weight(rgb, 200.0, 45.0), delta=2e-6)
        grey = sc.weight_image(Image.new("L", (3, 2), 90), 0)
        self.assertEqual(pixels(grey), [0.0] * 6)


class SelectiveColorOpTests(unittest.TestCase):
    def test_registered_in_its_canonical_slot_without_a_lut(self):
        self.assertIs(ops.get("selective_color"), sc)
        self.assertEqual(sc.VERSION, 1)
        self.assertEqual(sc.LABEL, "selective colour")
        self.assertFalse(hasattr(sc, "lut"))  # cross-channel: breaks a LUT run
        order = ops.CANONICAL_ORDER
        self.assertLess(order.index("curves"), order.index("selective_color"))
        self.assertLess(order.index("selective_color"), order.index("grain"))

    def test_schema_covers_every_range(self):
        names = [param.name for param in sc.PARAMS]
        self.assertEqual(len(names), len(set(names)))
        for name in sc.RANGES:
            for key in sc.ADJUSTMENTS:
                self.assertIn(f"{name}_{key}", names)
        self.assertIn("custom1_center", names)
        self.assertIn("custom2_center", names)
        self.assertIn("width", names)
        self.assertEqual(
            sc.RANGES,
            ("red", "yellow", "green", "cyan", "blue", "magenta", "custom1", "custom2"),
        )

    def test_defaults_are_identity(self):
        params = sc.validate({})
        self.assertTrue(sc.is_identity(params))
        self.assertEqual(sc.active_ranges(params), [])
        self.assertEqual(params["width"], 60.0)
        for image in (random_rgb(), random_rgb().convert("L")):
            with self.subTest(mode=image.mode):
                out = sc.apply_pil(image, {})
                self.assertIsNot(out, image)
                self.assertEqual(out.mode, image.mode)
                self.assertEqual(out.tobytes(), image.tobytes())
        # Width and custom centres alone change nothing.
        self.assertTrue(sc.is_identity({"width": 120, "custom1_center": 90}))

    def test_l_input_is_an_equal_copy(self):
        image = random_rgb().convert("L")
        out = sc.apply_pil(image, EVERYTHING)
        self.assertIsNot(out, image)
        self.assertEqual(out.mode, "L")
        self.assertEqual(out.tobytes(), image.tobytes())

    def test_other_modes_convert_to_rgb(self):
        rgba = random_rgb().convert("RGBA")
        out = sc.apply_pil(rgba, {"red_hue": 30})
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.size, rgba.size)

    def test_identity_converts_other_modes_to_rgb_like_an_active_render(self):
        """At identity an RGBA input comes back as its RGB conversion,
        the same mode as at a non-zero setting (the op contract #239 adds
        to ``tests/test_ops.py``); the input is untouched."""
        rgba = random_rgb().convert("RGBA")
        before = rgba.tobytes()
        out = sc.apply_pil(rgba, {})
        self.assertIsNot(out, rgba)
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.mode, sc.apply_pil(rgba, {"red_hue": 30}).mode)
        self.assertEqual(out.tobytes(), rgba.convert("RGB").tobytes())
        self.assertEqual(rgba.tobytes(), before)

    def test_value_error_names_the_parameter(self):
        cases = {
            "red_hue": [181, -181, True, "1", None, math.nan],
            "blue_saturation": [1.5, -1.01, math.inf],
            "custom2_lightness": [2, "x"],
            "custom1_center": [-1, 360.5],
            "width": [9, 181, False],
        }
        image = random_rgb()
        for param, values in cases.items():
            for value in values:
                with self.subTest(param=param, value=value):
                    with self.assertRaises(ValueError) as caught:
                        sc.validate({param: value})
                    self.assertIn(f"selective_color.{param}", str(caught.exception))
                    with self.assertRaises(ValueError):
                        sc.apply_pil(image, {param: value})
                    with self.assertRaises(ValueError):
                        sc.is_identity({param: value})
        for bad in (None, [], {"bogus": 1}, {"red": 10}):
            with self.subTest(params=bad), self.assertRaises(ValueError):
                sc.validate(bad)

    def test_weight_mask_rejects_unknown_ranges(self):
        for ranges in (("purple",), "red", 5):
            with self.subTest(ranges=ranges), self.assertRaises(ValueError):
                sc.weight_mask(random_rgb(), {}, ranges=ranges)

    def test_validate_op_round_trips_through_a_recipe(self):
        op = {"op": "selective_color", "v": 1, "red_hue": 20, "custom1_center": 25}
        recipe = Recipe(ops=[op])
        normalised = recipe.ops[0]
        self.assertEqual(normalised["red_hue"], 20.0)
        self.assertEqual(normalised["custom1_center"], 25.0)
        self.assertEqual(normalised["width"], 60.0)
        self.assertEqual(len(normalised), 2 + len(sc.PARAMS))
        self.assertEqual(Recipe.from_dict(recipe.to_dict()).ops, recipe.ops)

    # --- acceptance criteria ------------------------------------------------

    def test_acceptance_red_shift_leaves_pure_blue_byte_identical(self):
        image = Image.new("RGB", (40, 20), (0, 0, 255))
        image.paste(Image.new("RGB", (20, 20), (255, 0, 0)), (0, 0))
        for params in (
            {"red_hue": 60},
            {"red_hue": -180, "red_saturation": 1, "red_lightness": -1},
            {"red_saturation": -1},
            {"red_lightness": 1},
        ):
            with self.subTest(params=params):
                out = sc.apply_pil(image, params)
                self.assertEqual(
                    out.crop((20, 0, 40, 20)).tobytes(),
                    image.crop((20, 0, 40, 20)).tobytes(),
                )
                self.assertNotEqual(
                    out.crop((0, 0, 20, 20)).tobytes(),
                    image.crop((0, 0, 20, 20)).tobytes(),
                )

    def test_acceptance_neutral_pixels_are_untouched(self):
        ramp = grey_ramp()
        out = sc.apply_pil(ramp, EVERYTHING)
        self.assertEqual(out.tobytes(), ramp.tobytes())
        # Greys inside a colourful image stay put too.
        mixed = random_rgb()
        for x in range(0, mixed.size[0], 3):
            for y in range(mixed.size[1]):
                v = (x * 7 + y * 3) % 256
                mixed.putpixel((x, y), (v, v, v))
        out = sc.apply_pil(mixed, EVERYTHING)
        for before, after in zip(pixels(mixed), pixels(out)):
            if before[0] == before[1] == before[2]:
                self.assertEqual(after, before)

    def test_acceptance_mask_matches_the_weight_function_on_a_hue_wheel(self):
        wheel = hue_wheel()
        cases = (
            ({"red_hue": 10}, None, [0.0], 60.0),
            ({"width": 45.0}, ("green",), [120.0], 45.0),
            ({"custom1_center": 25.0, "width": 30.0}, ("custom1",), [25.0], 30.0),
            ({"width": 100.0}, ("cyan", "blue"), [180.0, 240.0], 100.0),
            ({"yellow_saturation": 0.4, "magenta_lightness": 0.2}, None, [60.0, 300.0], 60.0),
        )
        for params, ranges, centers, width in cases:
            with self.subTest(params=params, ranges=ranges):
                mask = sc.weight_mask(wheel, params, ranges)
                self.assertEqual(mask.mode, "L")
                self.assertEqual(mask.size, wheel.size)
                values = pixels(mask)
                expected = [expected_mask_value(rgb, centers, width) for rgb in pixels(wheel)]
                worst = max(abs(a - b) for a, b in zip(values, expected))
                self.assertLessEqual(worst, 1)
                # Exactly 0 wherever the weight is 0.
                for value, rgb in zip(values, pixels(wheel)):
                    if all(sc.pixel_weight(rgb, c, width) == 0.0 for c in centers):
                        self.assertEqual(value, 0)
        preview = sc.mask_preview(wheel, {"red_hue": 10})
        self.assertEqual(preview.mode, "RGB")
        self.assertEqual(
            pixels(preview), [(v, v, v) for v in pixels(sc.weight_mask(wheel, {"red_hue": 10}))]
        )

    def test_mask_is_empty_for_l_input_and_no_ranges(self):
        self.assertEqual(
            pixels(sc.weight_mask(Image.new("L", (4, 2), 50), {"red_hue": 9})), [0] * 8
        )
        self.assertEqual(pixels(sc.weight_mask(hue_wheel(12), {})), [0] * 72)

    def test_zero_weight_pixels_are_byte_identical(self):
        image = random_rgb()
        for name in ("red", "green", "custom2"):
            params = {f"{name}_hue": 40, f"{name}_saturation": 0.6, f"{name}_lightness": 0.3}
            p = sc.validate(params)
            center = sc.range_center(p, name)
            out = sc.apply_pil(image, params)
            changed = 0
            for before, after in zip(pixels(image), pixels(out)):
                if sc.pixel_weight(before, center, p["width"]) == 0.0:
                    self.assertEqual(after, before)
                elif after != before:
                    changed += 1
            with self.subTest(range=name):
                self.assertGreater(changed, 0)

    # --- semantics ------------------------------------------------------------

    def apply_to(self, rgb, params):
        return sc.apply_pil(Image.new("RGB", (1, 1), rgb), params).getpixel((0, 0))

    def test_hue_shift_rotates_toward_the_next_primary(self):
        # At the widest falloff the cap is 103.1 degrees: 60 is applied whole.
        wide = {"width": 180}
        self.assertEqual(self.apply_to((255, 0, 0), {"red_hue": 60, **wide}), (255, 255, 0))
        self.assertEqual(self.apply_to((255, 0, 0), {"red_hue": -60, **wide}), (255, 0, 255))
        # 120 and 180 stop at the cap, 103.1 degrees on.
        self.assertEqual(self.apply_to((255, 0, 0), {"red_hue": 120, **wide}), (72, 255, 0))
        self.assertEqual(self.apply_to((0, 0, 255), {"blue_hue": 180, **wide}), (255, 0, 72))
        # At the default width the cap is 34.4 degrees: red turns orange.
        self.assertEqual(self.apply_to((255, 0, 0), {"red_hue": 60}), (255, 146, 0))

    def test_saturation_and_lightness(self):
        # -1 saturation: a grey at the pixel's Rec.601 brightness.
        grey = self.apply_to((255, 0, 0), {"red_saturation": -1})
        self.assertEqual(grey[0], grey[1])
        self.assertEqual(grey[1], grey[2])
        self.assertLessEqual(abs(grey[0] - 76), 1)
        # +1 saturation pushes a muted red's colour out, without clipping it.
        muted = (200, 120, 110)
        boosted = self.apply_to(muted, {"red_saturation": 1})
        self.assertGreater(boosted[0] - boosted[2], muted[0] - muted[2])
        # Lightness blends toward white / black.
        self.assertEqual(self.apply_to((255, 0, 0), {"red_lightness": -0.5})[1:], (0, 0))
        lighter = self.apply_to((255, 0, 0), {"red_lightness": 0.5})
        self.assertEqual(lighter[0], 255)
        self.assertLessEqual(abs(lighter[1] - 127), 1)
        self.assertEqual(lighter[1], lighter[2])

    def test_custom_range_follows_its_center(self):
        blue = (0, 0, 255)
        self.assertEqual(self.apply_to(blue, {"custom1_lightness": -1}), blue)
        self.assertEqual(
            self.apply_to(blue, {"custom1_center": 240, "custom1_lightness": -1}),
            (0, 0, 0),
        )
        self.assertEqual(
            self.apply_to(blue, {"custom2_center": 360, "custom2_lightness": -1}), blue
        )

    def test_inputs_are_never_modified(self):
        image = random_rgb()
        before = image.tobytes()
        params = dict(EVERYTHING)
        snapshot = repr(params)
        out = sc.apply_pil(image, params)
        self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)
        self.assertEqual(repr(params), snapshot)
        sc.weight_mask(image, params)
        self.assertEqual(image.tobytes(), before)

    def test_original_file_on_disk_is_byte_identical(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "original.tiff"
        hue_wheel().save(path, format="TIFF")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as image:
            sc.apply_pil(image, EVERYTHING)
            sc.weight_mask(image, EVERYTHING)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)


class HueShiftCapTests(unittest.TestCase):
    """The applied hue shift stops before neighbouring hues cross."""

    def test_cap_is_ninety_percent_of_the_raised_cosine_limit(self):
        # The exact limit is 1 / max|w'(d)|: measure the steepest slope
        # of the op's own weight function and compare with pi / (2 width).
        for width in (10.0, 60.0, 180.0):
            step = width / 4000.0
            steepest = max(
                abs(sc.hue_weight(d + step, 0, width) - sc.hue_weight(d - step, 0, width))
                / (2.0 * step)
                for d in (i * step for i in range(1, 4000))
            )
            with self.subTest(width=width):
                self.assertAlmostEqual(steepest, math.pi / (2.0 * width), places=7)
                self.assertAlmostEqual(
                    sc.hue_shift_cap(width), 0.9 / steepest, delta=1e-5 * width
                )
                self.assertEqual(sc.hue_shift_cap(width), cap_for(width))
        self.assertAlmostEqual(sc.hue_shift_cap(), 34.377467707849, places=9)
        self.assertEqual(sc.hue_shift_cap(), sc.hue_shift_cap(sc.DEFAULT_WIDTH))
        for bad in (9.9, 180.1, "60", True, None, math.nan):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sc.hue_shift_cap(bad)

    def test_hue_order_never_folds_at_any_width(self):
        """Every range, every schema width, shift at ±180: no hue crosses.

        Tolerance: one 8-bit level (60/255 degrees on this ring). The
        capped mapping rises at least 0.1 degree per degree and rounding
        each channel half up is monotonic, so exact arithmetic gives a
        sequence that never steps back; 32-bit float noise can only flip
        one rounding at a .5 boundary, which is one level.
        """
        ring = full_saturation_ring()
        self.assertEqual(worst_hue_fold(ring), 0.0)  # the input rises strictly
        for width in range(10, 181, 5):
            for name in sc.RANGES:
                for shift in (180.0, -180.0):
                    params = {f"{name}_hue": shift, "width": float(width)}
                    fold = worst_hue_fold(sc.apply_pil(ring, params))
                    with self.subTest(width=width, range=name, shift=shift):
                        self.assertLessEqual(fold, ONE_LEVEL_DEG + 1e-9)

    def test_shift_beyond_the_cap_renders_like_the_cap(self):
        wheel = hue_wheel()
        for width in (10.0, 45.0, 60.0, 120.0, 180.0):
            cap = cap_for(width)
            for name in ("red", "cyan", "custom1"):
                for sign in (1.0, -1.0):
                    at_cap = sc.apply_pil(
                        wheel, {f"{name}_hue": sign * cap, "width": width}
                    ).tobytes()
                    with self.subTest(width=width, range=name, sign=sign):
                        for beyond in (cap + 1.0, 180.0):
                            out = sc.apply_pil(
                                wheel, {f"{name}_hue": sign * beyond, "width": width}
                            )
                            self.assertEqual(out.tobytes(), at_cap)
                        # Below the cap the shift is applied as given.
                        below = sc.apply_pil(
                            wheel, {f"{name}_hue": sign * (cap - 3.0), "width": width}
                        )
                        self.assertNotEqual(below.tobytes(), at_cap)


class RowStripTests(unittest.TestCase):
    """Issue #297: the op and its mask run in strips of rows, byte-identical.

    Selective colour kept about forty 32-bit float planes alive at once
    (2.0 GB at 19 MP). It works pixel by pixel, so strips of
    ``_rows.STRIP_ROWS`` (512) rows give the same bytes. The fixture is
    taller than two strips with a ragged last strip (1101 = 2 x 512 + 77
    rows), mixing random colours, a hue wheel and neutral greys.
    """

    HEIGHT = 2 * 512 + 77

    #: The six hue vectors, the picked (custom) hues, and everything.
    CASES = (
        {
            "red_hue": 20.0, "red_saturation": -0.3,
            "yellow_lightness": 0.25, "green_hue": -15.0,
            "green_saturation": 0.6, "cyan_lightness": -0.4,
            "blue_hue": 30.0, "blue_saturation": 0.4,
            "magenta_saturation": -0.8, "magenta_lightness": 0.1,
        },
        {
            "custom1_center": 25.0, "custom1_hue": -10.0,
            "custom1_lightness": 0.2, "custom2_center": 205.0,
            "custom2_saturation": 0.5, "width": 35.0,
        },
        EVERYTHING,
    )

    def tall_scene(self):
        width = 40
        image = random_rgb((width, self.HEIGHT), seed=297)
        wheel = hue_wheel(width)
        for top in range(0, self.HEIGHT, 97):
            image.paste(wheel, (0, top))
        ramp = grey_ramp().resize((width, 1))
        for top in range(50, self.HEIGHT, 131):
            image.paste(ramp, (0, top))
        return image

    def whole_and_strips(self, function):
        from studio.ops import _rows

        self.assertEqual(_rows.STRIP_ROWS, 512)
        scene = self.tall_scene()
        before = scene.tobytes()
        with mock.patch.object(_rows, "STRIP_ROWS", 10**6):
            whole = function(scene)
        strips = function(scene)
        self.assertEqual(scene.tobytes(), before)  # the input is untouched
        return scene, whole, strips

    def test_render_strips_give_the_whole_image_bytes(self):
        for params in self.CASES:
            with self.subTest(params=sorted(params)):
                scene, whole, strips = self.whole_and_strips(
                    lambda image: sc.apply_pil(image, params)
                )
                self.assertEqual((strips.mode, strips.size), (whole.mode, whole.size))
                self.assertEqual(strips.tobytes(), whole.tobytes())
                self.assertNotEqual(whole.tobytes(), scene.tobytes())

    def test_mask_strips_give_the_whole_image_bytes(self):
        for params in self.CASES:
            for ranges in (None, ("red",), ("custom2",), ("green", "custom1")):
                with self.subTest(params=sorted(params), ranges=ranges):
                    _, whole, strips = self.whole_and_strips(
                        lambda image: sc.weight_mask(image, params, ranges)
                    )
                    self.assertEqual((strips.mode, strips.size), ("L", whole.size))
                    self.assertEqual(whole.mode, "L")
                    self.assertEqual(strips.tobytes(), whole.tobytes())
                    self.assertGreater(whole.getextrema()[1], 0)
        _, whole, strips = self.whole_and_strips(
            lambda image: sc.mask_preview(image, EVERYTHING, ranges=("red",))
        )
        self.assertEqual(strips.mode, "RGB")
        self.assertEqual(strips.tobytes(), whole.tobytes())

    def test_the_float_planes_are_built_one_strip_at_a_time(self):
        scene = self.tall_scene()
        for label, call in (
            ("render", lambda: sc.apply_pil(scene, EVERYTHING)),
            ("mask", lambda: sc.weight_mask(scene, EVERYTHING)),
            ("mask preview", lambda: sc.mask_preview(scene, {}, ("red",))),
        ):
            with self.subTest(call=label):
                with mock.patch.object(sc, "HuePlanes", wraps=sc.HuePlanes) as spy:
                    call()
                heights = [c.args[0].size[1] for c in spy.call_args_list]
                self.assertEqual(heights, [512, 512, 77])

    def test_an_image_one_strip_tall_runs_in_one_piece(self):
        image = random_rgb((30, 512), seed=7)
        with mock.patch.object(sc, "HuePlanes", wraps=sc.HuePlanes) as spy:
            sc.apply_pil(image, EVERYTHING)
        self.assertEqual([c.args[0].size[1] for c in spy.call_args_list], [512])


class RenderIntegrationTests(unittest.TestCase):
    OPS = [
        {"op": "levels", "v": 1, "black": 5, "mid": 1.1, "white": 250},
        {"op": "curves", "v": 1, "master": [[0, 0], [128, 140], [255, 255]]},
        {"op": "selective_color", "v": 1, "red_hue": 25, "blue_saturation": -0.5},
        {"op": "sharpen", "v": 1, "amount": 1.0},
    ]

    def test_render_matches_sequential_ops(self):
        image = hue_wheel(120)
        recipe = Recipe(ops=self.OPS)
        rendered, steps = render_module.render(image, recipe)
        self.assertEqual(steps, ["levels", "curves", "selective colour", "sharpen"])
        upstream, _ = render_module.render(image, Recipe(ops=self.OPS[:2]))
        params = {k: v for k, v in recipe.ops[2].items() if k not in ("op", "v")}
        expected = sc.apply_pil(upstream, params)
        expected = ops.get("sharpen").apply_pil(expected, {"amount": 1.0})
        self.assertEqual(rendered.tobytes(), expected.tobytes())

    def test_high_bit_render_refuses_the_op_by_name(self):
        with self.assertRaises(ValueError) as caught:
            render_module._fused_luts(Recipe(ops=self.OPS))
        self.assertIn("selective_color", str(caught.exception))

    def test_render_file_falls_back_honestly_and_keeps_the_original(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        source = scratch / "scan.tiff"
        hue_wheel().save(source, format="TIFF")
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        recipe = Recipe(ops=self.OPS)
        for depth in ("8", "16", "48"):
            with self.subTest(depth=depth):
                out = scratch / f"out_{depth}.tiff"
                result = render_module.render_file(source, recipe, out, depth=depth)
                self.assertTrue(result["success"], result)
                self.assertEqual(result["backend"], "pil")
                self.assertEqual(result["bits_per_sample"], 8)
                self.assertTrue(result["input_unchanged"])
                if depth != "8":
                    self.assertIn("selective_color", result["error"])
                with Image.open(source) as image:
                    expected, _ = render_module.render(image, recipe)
                    if depth == "16":
                        # Depth 16 is grey: the render, then grey (issue #156).
                        expected = expected.convert("L")
                with Image.open(out) as written:
                    if depth == "16":
                        self.assertEqual(written.mode, "L")
                    self.assertEqual(written.tobytes(), expected.tobytes())
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), digest)


# --- GUI ----------------------------------------------------------------------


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
    from studio.ui.adjust_panel import AdjustmentPanel
    from studio.ui.tools import TOOL_CLASSES
    from studio.ui.tools.selective_color_panel import (
        MASK_LABEL,
        RANGE_LABELS,
        TITLE,
        SelectiveColorTool,
    )


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for GUI-wiring test classes."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SelectiveColorToolTests(_DisplayTestCase):
    def make_tool(self):
        self.events = []
        return SelectiveColorTool(lambda: self.events.append(1))

    def select(self, tool, label):
        tool.range_row.set_selected(RANGE_LABELS.index(label))

    def test_registered_after_curves_in_display_order(self):
        names = [cls.__name__ for cls in TOOL_CLASSES]
        self.assertEqual(names.index("SelectiveColorTool"), names.index("CurvesTool") + 1)

    def test_labels_and_identity_defaults(self):
        tool = self.make_tool()
        self.assertEqual(tool.range_row.get_title(), TITLE)
        model = tool.range_row.get_model()
        self.assertEqual(
            [model.get_string(i) for i in range(model.get_n_items())], list(RANGE_LABELS)
        )
        self.assertEqual(tool.mask_row.get_title(), MASK_LABEL)
        self.assertEqual(tool.hue_row.get_title(), "Hue shift")
        self.assertEqual(tool.saturation_row.get_title(), "Saturation")
        self.assertEqual(tool.lightness_row.get_title(), "Lightness")
        self.assertEqual(tool.center_row.get_title(), "Custom hue")
        self.assertEqual(tool.width_row.get_title(), "Range width")
        self.assertIsNone(tool.get_op())
        self.assertFalse(tool.show_affected_area())
        self.assertFalse(tool.center_row.get_visible())
        self.assertEqual(self.events, [])

    def test_each_edit_is_one_change_on_the_selected_range(self):
        tool = self.make_tool()
        self.select(tool, "Blues")
        self.assertEqual(self.events, [])  # choosing a range is view-only
        tool.hue_row.set_value(-20)
        tool.saturation_row.set_value(25)
        tool.lightness_row.set_value(-40)
        self.assertEqual(self.events, [1, 1, 1])
        op = tool.get_op()
        self.assertEqual(op["op"], "selective_color")
        self.assertEqual(op["v"], 1)
        self.assertEqual(op["blue_hue"], -20.0)
        self.assertAlmostEqual(op["blue_saturation"], 0.25)
        self.assertAlmostEqual(op["blue_lightness"], -0.4)
        self.assertEqual(op["red_hue"], 0.0)
        ops.validate_op(op)
        # Switching range shows that range's own values.
        self.select(tool, "Reds")
        self.assertEqual(tool.hue_row.get_value(), 0)
        self.select(tool, "Blues")
        self.assertEqual(tool.hue_row.get_value(), -20)
        self.assertEqual(self.events, [1, 1, 1])

    def test_custom_hue_row_and_width(self):
        tool = self.make_tool()
        self.select(tool, "Custom 2")
        self.assertTrue(tool.center_row.get_visible())
        self.assertEqual(tool.center_row.get_value(), 210)
        tool.center_row.set_value(100)
        tool.lightness_row.set_value(10)
        tool.width_row.set_value(90)
        op = tool.get_op()
        self.assertEqual(op["custom2_center"], 100.0)
        self.assertAlmostEqual(op["custom2_lightness"], 0.1)
        self.assertEqual(op["width"], 90.0)
        self.assertEqual(op["custom1_center"], 30.0)
        self.select(tool, "Greens")
        self.assertFalse(tool.center_row.get_visible())

    def assert_hue_bounds(self, tool, width):
        adjustment = tool.hue_row.get_adjustment()
        self.assertAlmostEqual(adjustment.get_lower(), -cap_for(width), places=9)
        self.assertAlmostEqual(adjustment.get_upper(), cap_for(width), places=9)

    def test_hue_bounds_follow_the_width(self):
        tool = self.make_tool()
        self.assert_hue_bounds(tool, 60)
        for width in (10, 25, 90, 180, 60):
            tool.width_row.set_value(width)
            with self.subTest(width=width):
                self.assert_hue_bounds(tool, width)
        self.assertEqual(self.events, [1] * 5)
        # The row cannot go past the cap.
        tool.hue_row.set_value(180)
        self.assertAlmostEqual(tool.get_op()["red_hue"], cap_for(60), places=9)
        tool.hue_row.set_value(-180)
        self.assertAlmostEqual(tool.get_op()["red_hue"], -cap_for(60), places=9)
        # Every range shares the width, so every range shows the same bounds.
        self.select(tool, "Custom 1")
        self.assert_hue_bounds(tool, 60)

    def test_narrowing_the_width_clamps_stored_shifts_in_one_change(self):
        tool = self.make_tool()
        self.select(tool, "Blues")
        tool.hue_row.set_value(-30)
        self.select(tool, "Reds")
        tool.hue_row.set_value(25)
        tool.saturation_row.set_value(10)
        self.events.clear()
        tool.width_row.set_value(30)  # cap 17.2: both shifts are past it
        self.assertEqual(self.events, [1])
        op = tool.get_op()
        self.assertEqual(op["width"], 30.0)
        self.assertAlmostEqual(op["red_hue"], cap_for(30), places=9)
        self.assertAlmostEqual(op["blue_hue"], -cap_for(30), places=9)
        self.assertAlmostEqual(op["red_saturation"], 0.1)
        self.assertAlmostEqual(tool.hue_row.get_value(), cap_for(30), places=9)
        self.assert_hue_bounds(tool, 30)
        ops.validate_op(op)
        # Widening again moves the bounds but never a stored shift.
        tool.width_row.set_value(120)
        self.assertEqual(self.events, [1, 1])
        self.assert_hue_bounds(tool, 120)
        self.assertAlmostEqual(tool.get_op()["red_hue"], cap_for(30), places=9)

    def test_loading_sets_the_hue_bounds_without_emitting(self):
        panel = AdjustmentPanel()
        events = []
        panel.connect("changed", lambda _p: events.append("changed"))
        panel.connect("view-changed", lambda _p: events.append("view"))
        # green_hue is past cap(20) = 11.5, as in a pasted or older recipe.
        op = sc.validate({"red_hue": 10, "green_hue": -150, "width": 20})
        recipe = Recipe(ops=[{"op": "selective_color", "v": 1, **op}])
        panel.set_recipe(recipe)
        tool = panel.tools["selective_color"]
        self.assert_hue_bounds(tool, 20)
        self.assertEqual(tool.hue_row.get_value(), 10)
        # The row shows what renders; loading never rewrites the recipe.
        tool.range_row.set_selected(RANGE_LABELS.index("Greens"))
        self.assertAlmostEqual(tool.hue_row.get_value(), -cap_for(20), places=9)
        self.assertEqual(panel.get_recipe().to_dict(), recipe.to_dict())
        panel.set_recipe(Recipe())
        self.assert_hue_bounds(tool, 60)
        self.assertEqual(events, [])

    def test_panel_round_trip_never_emits(self):
        panel = AdjustmentPanel()
        events = []
        panel.connect("changed", lambda _p: events.append("changed"))
        op = sc.validate(
            {"red_hue": 15, "cyan_saturation": -0.3, "custom1_center": 45,
             "custom1_lightness": 0.2, "width": 75}
        )
        recipe = Recipe(
            ops=[
                {"op": "levels", "v": 1, "black": 4, "mid": 1.0, "white": 250},
                {"op": "selective_color", "v": 1, **op},
                {"op": "sharpen", "v": 1, "amount": 1.0},
            ]
        )
        panel.set_recipe(recipe)
        self.assertEqual(events, [])
        self.assertEqual(panel.get_recipe().to_dict(), recipe.to_dict())
        tool = panel.tools["selective_color"]
        tool.range_row.set_selected(RANGE_LABELS.index("Custom 1"))
        self.assertEqual(tool.center_row.get_value(), 45)
        self.assertAlmostEqual(tool.lightness_row.get_value(), 20)
        panel.set_recipe(Recipe())
        self.assertIsNone(tool.get_op())
        self.assertEqual(events, [])

    def test_single_band_locks_the_tool_without_emitting(self):
        panel = AdjustmentPanel()
        events = []
        panel.connect("changed", lambda _p: events.append("changed"))
        panel.connect("view-changed", lambda _p: events.append("view"))
        tool = panel.tools["selective_color"]
        tool.mask_row.set_active(True)
        events.clear()
        panel.set_single_band(True)
        self.assertFalse(tool.show_affected_area())
        for row in tool.rows:
            self.assertFalse(row.get_sensitive())
        panel.set_single_band(False)
        for row in tool.rows:
            self.assertTrue(row.get_sensitive())
        self.assertEqual(events, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AffectedAreaTests(_DisplayTestCase):
    """``Show affected area`` is view-only and shows the weight mask."""

    def setUp(self):
        self.panel = AdjustmentPanel()
        self.tool = self.panel.tools["selective_color"]
        self.events = []
        self.panel.connect("changed", lambda _p: self.events.append("changed"))
        self.panel.connect("view-changed", lambda _p: self.events.append("view"))

    def test_toggle_is_view_only(self):
        self.panel.set_recipe(
            Recipe(ops=[{"op": "selective_color", "v": 1, "red_hue": 10}])
        )
        before = self.panel.get_recipe().to_dict()
        self.tool.mask_row.set_active(True)
        self.assertTrue(self.panel.show_affected_area())
        # With the mask on, choosing a range redraws (view-only).
        self.tool.range_row.set_selected(RANGE_LABELS.index("Greens"))
        self.tool.mask_row.set_active(False)
        self.assertEqual(self.events, ["view", "view", "view"])
        self.assertEqual(self.panel.get_recipe().to_dict(), before)
        # With the mask off, choosing a range emits nothing at all.
        self.tool.range_row.set_selected(RANGE_LABELS.index("Reds"))
        self.assertEqual(self.events, ["view", "view", "view"])

    def test_decorate_shows_the_selected_range_mask_on_the_hue_wheel(self):
        wheel = hue_wheel()
        self.assertIs(self.panel.decorate_live_result(wheel), wheel)
        self.panel.set_source_image(wheel)
        self.tool.mask_row.set_active(True)
        self.tool.range_row.set_selected(RANGE_LABELS.index("Yellows"))
        self.tool.width_row.set_value(50)
        live = Image.new("RGB", wheel.size, (9, 9, 9))  # a stand-in live render
        shown = self.panel.decorate_live_result(live)
        self.assertIsNot(shown, live)
        self.assertEqual(shown.mode, "RGB")
        self.assertEqual(shown.size, wheel.size)
        expected = [expected_mask_value(rgb, [60.0], 50.0) for rgb in pixels(wheel)]
        got = [value[0] for value in pixels(shown)]
        self.assertLessEqual(max(abs(a - b) for a, b in zip(got, expected)), 1)
        self.assertEqual(pixels(live)[0], (9, 9, 9))  # untouched

    def test_mask_weighs_the_image_the_op_receives(self):
        """Upstream ops (here levels) run before the mask is computed."""
        wheel = hue_wheel(60)
        levels_op = {"op": "levels", "v": 1, "black": 40, "mid": 1.0, "white": 220}
        self.panel.set_recipe(Recipe(ops=[levels_op]))
        self.panel.set_source_image(wheel)
        self.tool.mask_row.set_active(True)
        shown = self.panel.decorate_live_result(Image.new("RGB", wheel.size))
        upstream, _ = render_module.render(wheel, Recipe(ops=[levels_op]))
        expected = sc.mask_preview(upstream, {}, ranges=("red",))
        self.assertEqual(shown.tobytes(), expected.tobytes())

    def test_mask_takes_precedence_over_clipping(self):
        fixture = Image.new("RGB", (2, 1))
        fixture.putdata([(0, 40, 40), (255, 0, 0)])
        self.panel.tools["levels"].clipping_toggle.set_active(True)
        self.assertEqual(pixels(self.panel.decorate_live_result(fixture))[0], (255, 0, 0))
        self.tool.mask_row.set_active(True)
        shown = self.panel.decorate_live_result(fixture)
        # No source fed: the live image itself is weighed.
        self.assertEqual(pixels(shown), [(0, 0, 0), (255, 255, 255)])


if __name__ == "__main__":
    unittest.main()
