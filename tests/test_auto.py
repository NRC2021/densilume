"""Issue #79: automatic tone and colour-cast removal (Auto tone).

Headless and scanner-free, except the display-canary GUI class:

- ``ResidualCastTests`` — on synthetic neutral scenes given a known
  colour cast, rendering the returned levels/curves leaves a residual
  cast under 2 levels on every neutral patch (acceptance criterion 1),
  for both cast methods and every preset;
- ``ClipTests`` — the clip % is honoured within ±0.05 %: the fraction
  of pixels rendered at 0 and at 255 in each channel (acceptance
  criterion 2), plus hand-computed ``clip_points`` fixtures;
- ``GammaTests`` — the midtone gamma estimate, the 28-level limit on
  how far it moves the average (River's option B, 2026-12-23) and the
  gamma clamp;
- ``LevelsShapeTests`` / ``PresetTests`` — the result is ordinary,
  valid op params: master-only levels when the channels agree, per-
  channel overrides where they differ, and the presets table;
- ``MeasurementTests`` — Auto measures the image AFTER the recipe's
  ops before ``levels`` (a white-balance op), not the raw source;
- ``ContractTests`` — ValueError on bad parameters, and originals are
  never modified (file bytes and in-memory pixels before/after);
- ``AutoToneUITests`` — the AdjustmentPanel's ``Auto tone`` control:
  disabled with an explanation without a source image, the result
  shows up in the Levels and Curves controls, and one click emits
  "changed" exactly once (acceptance criterion 3).

Issue: https://github.com/NRC2021/densilume/issues/79

Run from the repo root:

    python3 -m unittest tests.test_auto -v
"""

import os
import random
import re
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

from tests import gui_harness  # noqa: E402

from studio import auto  # noqa: E402
from studio import ops  # noqa: E402
from studio.ops import curves, levels  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from studio.render import render  # noqa: E402
from studio.ui import auto_runner  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The neutral patch levels of the synthetic scene.
PATCHES = (40, 80, 120, 160, 200)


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
    from studio.ui import adjust_panel as panel_module
    from studio.ui.adjust_panel import AdjustmentPanel


# --- fixtures -----------------------------------------------------------------


def _run_inline(fn):
    """The runner's worker seam, synchronous: the job runs at request()."""
    fn()


def _post_inline(fn, *args):
    """The runner's main-thread seam, synchronous: delivered at once."""
    fn(*args)


def neutral_scene():
    """A grey "L" scene: a full 0..255 ramp on top, flat grey patches below."""
    width, height = 512, 200
    image = Image.new("L", (width, height))
    pixels = image.load()
    for y in range(height):
        for x in range(width):
            if y < 100:
                pixels[x, y] = x // 2
            else:
                pixels[x, y] = PATCHES[min(x * len(PATCHES) // width, len(PATCHES) - 1)]
    return image


def with_cast(grey, curves_rgb):
    """``grey`` turned into RGB through one tone function per channel."""
    bands = [
        grey.point([max(0, min(255, int(round(fn(v))))) for v in range(256)])
        for fn in curves_rgb
    ]
    return Image.merge("RGB", bands)


#: Known casts: offsets and gains, per-channel gamma, and both mixed.
CASTS = {
    "gain_offset": (
        lambda v: 0.85 * v + 30,
        lambda v: 0.95 * v + 5,
        lambda v: 0.8 * v,
    ),
    "gamma": (
        lambda v: 255 * (v / 255) ** 0.8,
        lambda v: v,
        lambda v: 255 * (v / 255) ** 1.3,
    ),
    "mixed": (
        lambda v: 20 + 215 * (v / 255) ** 0.85,
        lambda v: 0.97 * v,
        lambda v: 10 + 190 * (v / 255) ** 1.2,
    ),
}


def patch_residual(image):
    """Worst max(R, G, B) - min(R, G, B) over the neutral patches."""
    width = image.width
    worst = 0
    for index in range(len(PATCHES)):
        x = int((index + 0.5) * width / len(PATCHES))
        r, g, b = image.convert("RGB").getpixel((x, 150))
        worst = max(worst, max(r, g, b) - min(r, g, b))
    return worst


def render_result(image, result, base_ops=()):
    """``image`` rendered through ``base_ops`` plus the Auto result."""
    recipe = auto.apply_to_recipe(Recipe(ops=list(base_ops)), result)
    return render(image, recipe)[0]


def gaussian_image(seed=79, size=400):
    """RGB with a different smooth (Gaussian) distribution per channel."""
    rng = random.Random(seed)
    bands = []
    for mean, sd in ((110, 30), (128, 40), (150, 25)):
        data = bytes(
            max(0, min(255, int(round(rng.gauss(mean, sd)))))
            for _ in range(size * size)
        )
        bands.append(Image.frombytes("L", (size, size), data))
    return Image.merge("RGB", bands)


# --- acceptance 1: residual cast ----------------------------------------------


class ResidualCastTests(unittest.TestCase):
    """Residual cast on neutral patches is under 2 levels after Auto."""

    def test_grey_world_removes_every_known_cast(self):
        scene = neutral_scene()
        for name, fns in CASTS.items():
            with self.subTest(cast=name):
                cast = with_cast(scene, fns)
                self.assertGreater(patch_residual(cast), 10)  # a real cast
                result = auto.auto_tone(cast, cast="grey_world")
                self.assertLess(patch_residual(render_result(cast, result)), 2)

    def test_white_patch_removes_a_gain_offset_cast(self):
        cast = with_cast(neutral_scene(), CASTS["gain_offset"])
        result = auto.auto_tone(cast, cast="white_patch")
        self.assertLess(patch_residual(render_result(cast, result)), 2)

    def test_every_preset_keeps_the_patches_neutral(self):
        cast = with_cast(neutral_scene(), CASTS["mixed"])
        for preset in auto.PRESETS:
            with self.subTest(preset=preset):
                result = auto.auto_tone(cast, cast="grey_world", preset=preset)
                self.assertLess(patch_residual(render_result(cast, result)), 2)

    def test_grey_world_is_the_default(self):
        cast = with_cast(neutral_scene(), CASTS["gamma"])
        self.assertEqual(auto.DEFAULT_CAST, "grey_world")
        self.assertEqual(auto.auto_tone(cast), auto.auto_tone(cast, cast="grey_world"))
        # White patch shares one gamma, so a per-channel gamma cast stays:
        # the two methods really are different.
        self.assertNotEqual(
            auto.auto_tone(cast, cast="white_patch")["levels"],
            auto.auto_tone(cast, cast="grey_world")["levels"],
        )


# --- acceptance 2: clip % -----------------------------------------------------


class ClipTests(unittest.TestCase):
    """The clip % is honoured within ±0.05 % at each end of each channel."""

    def test_rendered_clipping_matches_the_clip_percentage(self):
        image = gaussian_image()
        pixels = image.width * image.height
        for clip in (0.1, 0.5, 1.0):
            for cast in auto.CAST_METHODS:
                result = auto.auto_tone(image, clip=clip, cast=cast)
                rendered = render_result(image, result)
                for name, band in zip("RGB", rendered.split()):
                    hist = band.histogram()
                    with self.subTest(clip=clip, cast=cast, channel=name):
                        self.assertAlmostEqual(100.0 * hist[0] / pixels, clip, delta=0.05)
                        self.assertAlmostEqual(100.0 * hist[255] / pixels, clip, delta=0.05)

    def test_default_clip_is_a_tenth_of_a_percent(self):
        self.assertEqual(auto.DEFAULT_CLIP, 0.1)
        image = gaussian_image(seed=7)
        self.assertEqual(auto.auto_tone(image), auto.auto_tone(image, clip=0.1))

    def test_zero_clip_clips_nothing_new(self):
        # Values 20..230 only: clip 0 stretches to the occupied range
        # without sending any pixel to 0 or 255.
        ramp = Image.new("L", (211, 4))
        ramp.putdata([20 + x for _y in range(4) for x in range(211)])
        result = auto.auto_tone(ramp.convert("RGB"), clip=0)
        self.assertEqual((result["levels"]["black"], result["levels"]["white"]), (19, 231))
        hist = render_result(ramp, result).histogram()
        self.assertEqual((hist[0], hist[255]), (0, 0))

    def test_clip_points_hand_computed(self):
        hist = [0] * 256
        hist[10] = 1
        hist[50] = 998
        hist[200] = 1
        # 0.1 % of 1000 is 1 pixel: exactly one outlier at each end is
        # clipped, and the empty bins up to the main peak are stretched
        # over (ties go to the higher black / lower white point).
        self.assertEqual(auto.clip_points(hist, 0.1), (49, 51))
        # Zero clip: only the empty bins outside 10..200 are stretched over.
        self.assertEqual(auto.clip_points(hist, 0.0), (9, 201))
        # 5 % (50 pixels): one pixel is nearer than 999, so the same
        # points as 0.1 %.
        self.assertEqual(auto.clip_points(hist, 5.0), (49, 51))

    def test_clip_points_flat_or_two_level_channel_is_left_alone(self):
        flat = [0] * 256
        flat[128] = 100
        self.assertEqual(auto.clip_points(flat), (0, 255))
        two = [0] * 256
        two[0] = two[255] = 50
        self.assertEqual(auto.clip_points(two), (0, 255))
        for level in (0, 90, 255):
            single = [0] * 256
            single[level] = 10
            with self.subTest(level=level):
                self.assertEqual(auto.clip_points(single), (0, 255))


# --- flat channels (issue #79's probe) ---------------------------------------


class FlatChannelTests(unittest.TestCase):
    """A channel with no tone range of its own is left alone."""

    def test_a_flat_channel_keeps_its_level(self):
        # A 1 × 1 pixel must not be stretched or turned grey: the probe
        # found three overrides rendering it as grey 128.
        pixel = Image.new("RGB", (1, 1), (10, 200, 30))
        result = auto.auto_tone(pixel)
        self.assertEqual(auto.to_ops(result), [])
        self.assertEqual(render_result(pixel, result).getpixel((0, 0)), (10, 200, 30))

    def test_a_flat_channel_among_others_is_left_alone(self):
        # R is constant 90; G and B share one cast, so R keeps (0, 1, 255)
        # and the two varied channels use the master values.
        grey = neutral_scene()
        cast = grey.point(lambda v: min(255, int(v * 0.85)))
        image = Image.merge("RGB", (Image.new("L", grey.size, 90), cast, cast.copy()))
        result = auto.auto_tone(image)
        params = result["levels"]
        self.assertEqual(tuple(params["r"]), (0.0, 1.0, 255.0))
        self.assertNotIn("g", params)
        self.assertNotIn("b", params)
        # The flat channel renders exactly as it came in.
        rendered = render_result(image, result).convert("RGB")
        self.assertEqual(rendered.getpixel((64, 150))[0], 90)

    def test_a_single_colour_image_gives_nothing_to_write(self):
        flat = Image.new("RGB", (32, 32), (90, 120, 60))
        result = auto.auto_tone(flat)
        self.assertEqual(auto.to_ops(result), [])
        self.assertEqual(render_result(flat, result).getpixel((0, 0)), (90, 120, 60))

    def test_a_flat_channel_gets_no_gamma(self):
        # Grey world must not solve a gamma for a channel it cannot shape.
        grey = neutral_scene()
        cast = grey.point(lambda v: min(255, int(v * 0.85)))
        image = Image.merge("RGB", (Image.new("L", grey.size, 90), cast, cast.copy()))
        result = auto.auto_tone(image, cast="white_patch")
        self.assertEqual(tuple(result["levels"]["r"]), (0.0, 1.0, 255.0))
        result = auto.auto_tone(image, cast="grey_world")
        self.assertEqual(tuple(result["levels"]["r"]), (0.0, 1.0, 255.0))


# --- midtone gamma --------------------------------------------------------------


class GammaTests(unittest.TestCase):

    def test_gamma_brings_the_mean_to_mid_grey(self):
        # A dark-ish full-range image: mean well below 128.
        dark = with_cast(neutral_scene(), [lambda v: 255 * (v / 255) ** 1.4] * 3)
        hist = auto.channel_histograms(dark)
        points = [auto.clip_points(h) for h in hist]
        gamma = auto.solve_gamma(hist, points, auto.MID_GREY, (0.1, 10.0))
        self.assertGreater(gamma, 1.0)  # mid > 1 brightens
        mean = sum(
            auto._mean_output(h, b, w, gamma) for h, (b, w) in zip(hist, points)
        ) / 3
        self.assertAlmostEqual(mean, auto.MID_GREY, delta=1.0)

    @staticmethod
    def _key_and_mean(image, mids):
        """Mean output over R, G, B after the stretch alone, and after ``mids``."""
        hist = auto.channel_histograms(image)
        points = [auto.clip_points(h) for h in hist]
        key = sum(auto._mean_output(h, b, w, 1.0) for h, (b, w) in zip(hist, points)) / 3
        mean = sum(
            auto._mean_output(h, b, w, mid) for h, (b, w), mid in zip(hist, points, mids)
        ) / 3
        return key, mean

    @staticmethod
    def _mids(levels_params):
        """The R, G, B mid gammas a levels result renders with."""
        master = levels_params["mid"]
        return [levels_params[k][1] if k in levels_params else master for k in "rgb"]

    def test_shared_gamma_is_clamped(self):
        # A picture that is mostly pure black: even the MAX_SHIFT move
        # toward mid-grey would need a gamma far above 2, so the shared
        # estimate stops at GAMMA_LIMITS[1] and the average moves less
        # than MAX_SHIFT.
        image = Image.new("L", (100, 100), 0)
        pixels = image.load()
        for y in range(10):
            for x in range(100):
                pixels[x, y] = int(x * 2.55)
        result = auto.auto_tone(image, cast="white_patch")
        self.assertEqual(result["levels"]["mid"], auto.GAMMA_LIMITS[1])
        key, mean = self._key_and_mean(image, self._mids(result["levels"]))
        self.assertLess(mean - key, auto.MAX_SHIFT)

    def test_the_average_moves_at_most_max_shift_levels(self):
        # River's decision on PR #306 (2026-12-23, option B): Auto moves
        # the average toward mid-grey by at most MAX_SHIFT (28) levels.
        # A dark frame is lifted 28 levels and stays dark; a bright one
        # comes down 28 and stays bright; a normal frame reaches 128.
        shift = 28.0
        scenes = {
            "dark": (4.0, +1),
            "bright": (0.25, -1),
            "normal_dark": (1.2, 0),
            "normal_light": (0.7, 0),
        }
        for name, (exponent, direction) in scenes.items():
            image = with_cast(
                neutral_scene(), [lambda v, e=exponent: 255 * (v / 255) ** e] * 3
            )
            for cast in auto.CAST_METHODS:
                with self.subTest(scene=name, cast=cast):
                    levels_params = auto.auto_tone(image, cast=cast)["levels"]
                    key, mean = self._key_and_mean(image, self._mids(levels_params))
                    if direction:
                        # The scene's key is more than 28 levels from 128 …
                        self.assertGreater(abs(auto.MID_GREY - key), shift + 5)
                        # … so the average moves exactly 28 levels (gammas
                        # are rounded to two places) and no further.
                        self.assertAlmostEqual(
                            mean, key + direction * shift, delta=1.0
                        )
                        # The shift limit binds, not the gamma clamp.
                        self.assertTrue(
                            auto.GAMMA_LIMITS[0] < levels_params["mid"] < auto.GAMMA_LIMITS[1]
                        )
                    else:
                        self.assertLess(abs(auto.MID_GREY - key), shift)
                        self.assertAlmostEqual(mean, auto.MID_GREY, delta=1.0)
                    hist = auto.channel_histograms(image)
                    points = [auto.clip_points(h) for h in hist]
                    self.assertAlmostEqual(
                        auto.midtone_target(hist, points),
                        key + max(-shift, min(shift, auto.MID_GREY - key)),
                        places=9,
                    )
        self.assertEqual(auto.MAX_SHIFT, shift)

    def test_nothing_to_move_gives_gamma_one(self):
        hist = [0] * 256
        hist[0] = hist[255] = 10
        self.assertEqual(auto.solve_gamma([hist], [(0, 255)]), 1.0)

    def test_gammas_are_rounded_to_what_the_rows_show(self):
        cast = with_cast(neutral_scene(), CASTS["mixed"])
        params = auto.auto_tone(cast)["levels"]
        mids = [params["mid"]] + [params[k][1] for k in "rgb" if k in params]
        for mid in mids:
            self.assertEqual(mid, round(mid, auto.GAMMA_DIGITS))


# --- ordinary params ----------------------------------------------------------


class LevelsShapeTests(unittest.TestCase):

    def test_neutral_image_gives_master_only_levels(self):
        grey = with_cast(neutral_scene(), [lambda v: 0.8 * v + 20] * 3)
        params = auto.auto_tone(grey)["levels"]
        self.assertFalse({"r", "g", "b"} & set(params))
        self.assertEqual(levels.validate(params), params)

    def test_l_image_gives_master_only_levels(self):
        params = auto.auto_tone(neutral_scene().point(lambda v: v // 2 + 40))["levels"]
        self.assertFalse({"r", "g", "b"} & set(params))

    def test_cast_gives_overrides_only_where_channels_differ(self):
        cast = with_cast(neutral_scene(), CASTS["gain_offset"])
        params = auto.auto_tone(cast)["levels"]
        master = (params["black"], params["mid"], params["white"])
        overridden = [key for key in "rgb" if key in params]
        self.assertTrue(overridden)
        for key in overridden:
            self.assertNotEqual(tuple(params[key]), master)
        # Every returned value is valid recipe material.
        op = ops.validate_op({"op": "levels", "v": 1, **params})
        self.assertEqual(op["op"], "levels")

    def test_result_is_ordinary_ops(self):
        cast = with_cast(neutral_scene(), CASTS["mixed"])
        result = auto.auto_tone(cast, preset="punchy")
        self.assertEqual(set(result), {"levels", "curves"})
        built = auto.to_ops(result)
        self.assertEqual([op["op"] for op in built], ["levels", "curves"])
        Recipe(ops=built)  # validates

    def test_apply_to_recipe_replaces_tone_ops_and_keeps_the_rest(self):
        base = Recipe(
            ops=[
                {"op": "neutral", "v": 1, "gains": [1.1, 1.0, 0.9]},
                {"op": "levels", "v": 1, "black": 3, "mid": 1.0, "white": 250},
                {"op": "curves", "v": 1, "master": [[0, 0], [100, 90], [255, 255]]},
                {"op": "sharpen", "v": 1, "amount": 1.5},
            ]
        )
        cast = with_cast(neutral_scene(), CASTS["gain_offset"])
        result = auto.auto_tone(cast)  # neutral preset: no curves op
        merged = auto.apply_to_recipe(base, result)
        self.assertEqual(
            [op["op"] for op in merged.ops], ["neutral", "levels", "sharpen"]
        )
        levels_op = next(op for op in merged.ops if op["op"] == "levels")
        self.assertEqual(
            {k: v for k, v in levels_op.items() if k not in ("op", "v")},
            result["levels"],
        )


class PresetTests(unittest.TestCase):

    def test_presets_table(self):
        self.assertEqual(tuple(auto.PRESETS), ("neutral", "punchy", "soft"))
        self.assertEqual(
            [auto.PRESETS[k]["label"] for k in auto.PRESETS],
            ["Neutral", "Punchy", "Soft"],
        )
        self.assertEqual(auto.DEFAULT_PRESET, "neutral")

    def test_every_preset_is_valid_curves_with_identity_channels(self):
        for name in auto.PRESETS:
            with self.subTest(preset=name):
                params = auto.preset_curves(name)
                self.assertEqual(curves.validate(params), params)
                for key in ("r", "g", "b"):
                    self.assertEqual(params[key], [[0.0, 0.0], [255.0, 255.0]])

    def test_neutral_is_levels_only(self):
        self.assertTrue(curves.is_identity(auto.preset_curves("neutral")))
        cast = with_cast(neutral_scene(), CASTS["gamma"])
        self.assertEqual(
            [op["op"] for op in auto.to_ops(auto.auto_tone(cast))], ["levels"]
        )

    def test_punchy_is_a_gentle_s_and_soft_its_opposite(self):
        punchy = curves.sample_curve(auto.preset_curves("punchy")["master"])
        soft = curves.sample_curve(auto.preset_curves("soft")["master"])
        # Punchy darkens the quarter tone and lightens the three-quarter
        # tone (more contrast); soft does the reverse. Both gently.
        self.assertLess(punchy[64], 64)
        self.assertGreater(punchy[192], 192)
        self.assertGreater(soft[64], 64)
        self.assertLess(soft[192], 192)
        for samples in (punchy, soft):
            self.assertLessEqual(max(abs(s - v) for v, s in enumerate(samples)), 12)
            self.assertEqual(samples, sorted(samples))  # monotone


# --- measurement: the image levels actually sees ------------------------------


class MeasurementTests(unittest.TestCase):

    #: A white balance that introduces a strong yellow cast.
    WB = {"op": "neutral", "v": 1, "gains": [1.0, 1.0, 0.5]}

    def test_measures_after_the_ops_before_levels(self):
        source = neutral_scene().convert("RGB")
        recipe = Recipe(ops=[self.WB])
        expected = render(source, recipe)[0]
        measured = auto.measurement_image(source, recipe)
        self.assertEqual(measured.tobytes(), expected.tobytes())

        result = auto.auto_tone_for_recipe(source, recipe)
        self.assertEqual(result, auto.auto_tone(expected))
        self.assertLess(patch_residual(render_result(source, result, [self.WB])), 2)

        # Measuring the raw source instead would leave the WB cast in.
        raw = auto.auto_tone(source)
        self.assertGreater(patch_residual(render_result(source, raw, [self.WB])), 10)

    def test_levels_and_later_ops_are_not_measured(self):
        source = with_cast(neutral_scene(), CASTS["mixed"])
        recipe = Recipe(
            ops=[
                self.WB,
                {"op": "levels", "v": 1, "black": 40, "mid": 2.0, "white": 120},
                {"op": "curves", "v": 1, "master": [[0, 0], [128, 30], [255, 255]]},
                {"op": "grain", "v": 1, "strength": 3},
            ]
        )
        measured = auto.measurement_image(source, recipe)
        expected = render(source, Recipe(ops=[self.WB]))[0]
        self.assertEqual(measured.tobytes(), expected.tobytes())

    def test_no_ops_before_levels_measures_the_source_itself(self):
        source = neutral_scene()
        recipe = Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}])
        self.assertIs(auto.measurement_image(source, recipe), source)

    def test_before_selects_the_op_boundary(self):
        # A later estimator measures in front of its own op (issue #86).
        source = neutral_scene().convert("RGB")
        recipe = Recipe(ops=[self.WB, {"op": "grain", "v": 1, "strength": 2}])
        self.assertIs(auto.measurement_image(source, recipe, before="neutral"), source)
        self.assertEqual(
            auto.measurement_image(source, recipe, before="sharpen").tobytes(),
            render(source, recipe)[0].tobytes(),
        )

    def test_with_negative_conversion_on_it_measures_the_positive(self):
        # Negative conversion (#88) runs before levels, so Auto measures
        # the converted positive, never the raw negative (merge check
        # with #155; the raw-negative case is #177's).
        source = with_cast(neutral_scene(), CASTS["mixed"]).convert("RGB")
        params = ops.REGISTRY["invert"].default_params("negative-color")
        params["base_rgb"] = [250.0, 200.0, 150.0]
        recipe = Recipe(ops=[{"op": "invert", "v": 1, **params}, self.WB])
        positive = render(source, recipe)[0]
        self.assertNotEqual(positive.tobytes(), source.tobytes())
        self.assertEqual(auto.measurement_image(source, recipe).tobytes(), positive.tobytes())
        self.assertEqual(auto.auto_tone_for_recipe(source, recipe), auto.auto_tone(positive))

    def test_max_edge_measures_a_reduced_copy(self):
        source = neutral_scene()
        measured = auto.measurement_image(source, Recipe(), max_edge=128)
        self.assertEqual(max(measured.size), 128)
        self.assertEqual(source.size, (512, 200))

    def test_single_band_gives_master_only(self):
        source = with_cast(neutral_scene(), CASTS["gain_offset"])
        params = auto.auto_tone_for_recipe(source, Recipe(), single_band=True)["levels"]
        self.assertFalse({"r", "g", "b"} & set(params))


# --- contracts ------------------------------------------------------------------


class ContractTests(unittest.TestCase):

    def test_bad_parameters_raise_value_error(self):
        image = neutral_scene()
        for clip in (-0.01, 5.01, True, "0.1", None, float("nan"), float("inf")):
            with self.subTest(clip=clip), self.assertRaises(ValueError):
                auto.auto_tone(image, clip=clip)
        for cast in ("auto", "", None, "Grey world"):
            with self.subTest(cast=cast), self.assertRaises(ValueError):
                auto.auto_tone(image, cast=cast)
        for preset in ("vivid", None, "Neutral"):
            with self.subTest(preset=preset):
                with self.assertRaises(ValueError):
                    auto.auto_tone(image, preset=preset)
                with self.assertRaises(ValueError):
                    auto.preset_curves(preset)
        for bad_image in (None, "image.tif", Image.new("RGB", (0, 0))):
            with self.subTest(image=bad_image), self.assertRaises(ValueError):
                auto.auto_tone(bad_image)

    def test_bad_measurement_arguments_raise_value_error(self):
        image = neutral_scene()
        with self.assertRaises(ValueError):
            auto.measurement_image(image, {"ops": []})
        with self.assertRaises(ValueError):
            auto.measurement_image(image, Recipe(), before="nope")
        for max_edge in (0, -5, True, 1.5):
            with self.subTest(max_edge=max_edge), self.assertRaises(ValueError):
                auto.measurement_image(image, Recipe(), max_edge=max_edge)
        with self.assertRaises(ValueError):
            auto.auto_tone_for_recipe(None, Recipe())
        with self.assertRaises(ValueError):
            auto.apply_to_recipe(None, auto.auto_tone(image))

    def test_bad_primitive_arguments_raise_value_error(self):
        with self.assertRaises(ValueError):
            auto.clip_points([0] * 255)
        with self.assertRaises(ValueError):
            auto.clip_points([0] * 256)  # empty
        with self.assertRaises(ValueError):
            auto.clip_points([1] * 256, clip=6)
        with self.assertRaises(ValueError):
            auto.solve_gamma([[1] * 256], [])
        with self.assertRaises(ValueError):
            auto.solve_gamma([[1] * 256], [(0, 255)], target=300)
        with self.assertRaises(ValueError):
            auto.midtone_target([[1] * 256], [])

    def test_in_memory_image_is_untouched(self):
        source = with_cast(neutral_scene(), CASTS["mixed"])
        before = source.tobytes()
        recipe = Recipe(ops=[MeasurementTests.WB])
        auto.auto_tone(source)
        auto.auto_tone_for_recipe(source, recipe, max_edge=100, single_band=True)
        auto.measurement_image(source, recipe)
        self.assertEqual(source.tobytes(), before)

    def test_source_file_bytes_unchanged(self):
        tmp = Path(tempfile.mkdtemp(prefix="auto_tone_", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "scan.tiff"
        with_cast(neutral_scene(), CASTS["gain_offset"]).save(path, format="TIFF")
        before = path.read_bytes()
        with Image.open(path) as handle:
            result = auto.auto_tone_for_recipe(handle, Recipe(ops=[MeasurementTests.WB]))
            render_result(handle, result, [MeasurementTests.WB])
        self.assertEqual(path.read_bytes(), before)

    def test_no_ai_or_trademark_claims(self):
        text = (REPO_ROOT / "studio" / "auto.py").read_text(encoding="utf-8")
        for word in ("NegaFix", "SRDx", "iSRD", "GANE", "AACO", "Digital ICE"):
            self.assertNotIn(word, text)
        self.assertIsNone(re.search(r"\bAI\b", text))


# --- acceptance 3: the AdjustmentPanel's Auto tone control ---------------------


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AutoToneUITests(unittest.TestCase):
    """The result shows up in the Levels and Curves controls, in one change."""

    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")

    def setUp(self):
        self.panel = self.make_panel()
        self.changes = []
        self.panel.connect("changed", lambda _panel: self.changes.append(1))
        self.source = with_cast(neutral_scene(), CASTS["mixed"])

    @staticmethod
    def make_panel(jobs=None):
        """A panel whose Auto runs inline, or is queued in ``jobs`` when given."""
        return AdjustmentPanel(
            auto_start_worker=(jobs.append if jobs is not None else _run_inline),
            auto_post_to_main=_post_inline,
        )

    def _select(self, row, ids, value):
        row.set_selected(ids.index(value))

    def test_disabled_with_an_explanation_without_a_source(self):
        button = self.panel.auto_button
        self.assertFalse(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), panel_module.AUTO_NO_SOURCE_TOOLTIP)
        self.assertFalse(self.panel.apply_auto_tone())
        self.assertEqual(self.changes, [])

        self.panel.set_source_image(self.source)
        self.assertTrue(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), panel_module.AUTO_TOOLTIP)
        self.assertIn("levels and curves", panel_module.AUTO_TOOLTIP.lower())

        self.panel.set_source_image(None)
        self.assertFalse(button.get_sensitive())
        self.assertEqual(self.changes, [])

    def test_the_rows_sit_below_negative_conversion_with_an_auto_tone_button(self):
        # River's decision on PR #306 (2026-12-23): the button reads
        # "Auto tone" (the panel holds two other Auto buttons), and the
        # rows sit right below Negative conversion, whose output they
        # measure, and right above the Levels card they write.
        self.assertEqual(self.panel.auto_button.get_label(), "Auto tone")
        self.assertEqual(panel_module.AUTO_BUTTON_LABEL, "Auto tone")
        listbox = self.panel.auto_row.get_parent()
        rows = []
        child = listbox.get_first_child()
        while child is not None:
            rows.append(child)
            child = child.get_next_sibling()
        # (Only list rows are in this list; non-row widgets such as the
        # Levels histogram card live in the group's box, not here.)
        invert_rows = [row for row in rows if row in self.panel.tools["invert"].rows]
        start = rows.index(self.panel.auto_row)
        self.assertTrue(invert_rows)
        self.assertEqual(rows[:start], invert_rows)  # Negative conversion first
        self.assertEqual(
            rows[start : start + 3],
            [self.panel.auto_row, self.panel.auto_style_row, self.panel.auto_cast_row],
        )
        self.assertIn(rows[start + 3], self.panel.tools["levels"].rows)

    def test_click_fills_levels_and_curves_with_one_change(self):
        self.panel.set_source_image(self.source)
        self._select(self.panel.auto_style_row, panel_module.AUTO_PRESET_IDS, "punchy")
        self.assertEqual(self.changes, [])  # a choice is not a recipe change

        self.panel.auto_button.emit("clicked")
        self.assertEqual(len(self.changes), 1)

        expected = auto.auto_tone_for_recipe(self.source, Recipe(), preset="punchy")
        recipe_ops = {op["op"]: op for op in self.panel.get_recipe().ops}
        self.assertEqual(
            {k: v for k, v in recipe_ops["levels"].items() if k not in ("op", "v")},
            expected["levels"],
        )
        self.assertEqual(
            recipe_ops["curves"]["master"], expected["curves"]["master"]
        )

        # Visible in the Levels controls: master rows and channel rows.
        tool = self.panel.tools["levels"]
        lv = expected["levels"]
        self.assertEqual(int(tool.black_row.get_value()), lv["black"])
        self.assertAlmostEqual(tool.mid_row.get_value(), lv["mid"], places=6)
        self.assertEqual(int(tool.white_row.get_value()), lv["white"])
        for key, view in (("r", "red"), ("g", "green"), ("b", "blue")):
            rows = tool.channel_rows[view]
            shown = lv.get(key) or [lv["black"], lv["mid"], lv["white"]]
            with self.subTest(channel=view):
                self.assertEqual(rows["use_master"].get_active(), key not in lv)
                self.assertEqual(int(rows["black"].get_value()), shown[0])
                self.assertAlmostEqual(rows["mid"].get_value(), shown[1], places=6)
                self.assertEqual(int(rows["white"].get_value()), shown[2])
        self.assertTrue(any(key in lv for key in "rgb"))

        # Visible in the Curves control.
        points = self.panel.tools["curves"].widget.get_points()
        self.assertEqual(points["master"], auto.preset_curves("punchy")["master"])

    def test_neutral_style_leaves_curves_at_identity(self):
        self.panel.set_recipe(
            Recipe(ops=[{"op": "curves", "v": 1, "master": [[0, 0], [90, 140], [255, 255]]}])
        )
        self.panel.set_source_image(self.source)
        self.assertTrue(self.panel.apply_auto_tone())
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(
            [op["op"] for op in self.panel.get_recipe().ops], ["levels"]
        )

    def test_measures_through_the_panel_recipe(self):
        wb = MeasurementTests.WB
        self.panel.set_recipe(Recipe(ops=[wb]))
        self.panel.set_source_image(self.source)
        self._select(self.panel.auto_cast_row, panel_module.AUTO_CAST_IDS, "white_patch")
        self.panel.apply_auto_tone()
        levels_op = next(op for op in self.panel.get_recipe().ops if op["op"] == "levels")
        expected = auto.auto_tone_for_recipe(
            self.source, Recipe(ops=[wb]), cast="white_patch"
        )["levels"]
        self.assertEqual(
            {k: v for k, v in levels_op.items() if k not in ("op", "v")}, expected
        )
        self.assertNotEqual(
            expected, auto.auto_tone(self.source, cast="white_patch")["levels"]
        )
        # The white balance is kept, untouched.
        self.assertIn(wb, self.panel.get_recipe().ops)

    def test_single_band_writes_master_only(self):
        self.panel.set_source_image(self.source)
        self.panel.set_single_band(True)
        self.panel.apply_auto_tone()
        levels_op = next(op for op in self.panel.get_recipe().ops if op["op"] == "levels")
        self.assertFalse({"r", "g", "b"} & set(levels_op))

    def test_failure_is_reported_and_changes_nothing(self):
        self.panel.set_source_image(self.source)
        with mock.patch.object(
            panel_module.auto, "auto_tone_for_recipe", side_effect=ValueError("boom")
        ):
            self.assertFalse(self.panel.apply_auto_tone())
        self.assertEqual(self.changes, [])
        self.assertEqual(self.panel.get_recipe().ops, [])
        self.assertEqual(
            self.panel.auto_row.get_subtitle(),
            panel_module.AUTO_FAILED_SUBTITLE.format(message="boom"),
        )
        self.panel.apply_auto_tone()
        self.assertEqual(self.panel.auto_row.get_subtitle(), panel_module.AUTO_ROW_SUBTITLE)

    def test_a_single_colour_image_reports_nothing_to_change(self):
        panel = self.make_panel()
        changes = []
        panel.connect("changed", lambda _p: changes.append(1))
        panel.set_recipe(
            Recipe(ops=[{"op": "levels", "v": 1, "black": 5, "mid": 1.0, "white": 250}])
        )
        panel.set_source_image(Image.new("RGB", (16, 16), (90, 120, 60)))
        panel.apply_auto_tone()
        self.assertEqual(changes, [])
        self.assertEqual(
            panel.auto_row.get_subtitle(), panel_module.AUTO_NOTHING_SUBTITLE
        )
        # The settings already there are left exactly as they are.
        kept = {op["op"]: op for op in panel.get_recipe().ops}
        self.assertEqual((kept["levels"]["black"], kept["levels"]["white"]), (5, 250))

    def test_auto_measures_at_full_resolution(self):
        grainy = gaussian_image(seed=11, size=480)
        panel = self.make_panel()
        changes = []
        panel.connect("changed", lambda _p: changes.append(1))
        panel.set_source_image(grainy)
        self.assertTrue(panel.apply_auto_tone())
        self.assertEqual(len(changes), 1)
        applied = {
            key: value
            for key, value in {
                op["op"]: op for op in panel.get_recipe().ops
            }["levels"].items()
            if key not in ("op", "v")
        }
        # Measured whole, not on a 1200 px copy: the thumbnail averages
        # grain away and the saved file then clips far more than the
        # promised 0.1 % per end (issue #79's probe).
        self.assertEqual(applied, auto.auto_tone_for_recipe(grainy, Recipe())["levels"])
        self.assertNotEqual(
            applied, auto.auto_tone_for_recipe(grainy, Recipe(), max_edge=120)["levels"]
        )

    def test_a_settings_change_while_measuring_drops_the_run(self):
        jobs = []
        panel = self.make_panel(jobs=jobs)
        changes = []
        panel.connect("changed", lambda _p: changes.append(1))
        panel.set_source_image(self.source)
        self.assertTrue(panel.apply_auto_tone())
        self.assertEqual(len(jobs), 1)
        self.assertFalse(panel.auto_button.get_sensitive())
        self.assertEqual(
            panel.auto_row.get_subtitle(), panel_module.AUTO_MEASURING_SUBTITLE
        )
        # The user edits a setting while Auto measures.
        panel._on_tool_changed()
        self.assertEqual(
            panel.auto_row.get_subtitle(), panel_module.AUTO_CANCELLED_SUBTITLE
        )
        self.assertTrue(panel.auto_button.get_sensitive())
        del changes[:]  # keep only what the stale run would emit
        jobs[0]()  # the worker finally finishes
        self.assertEqual(changes, [])
        self.assertEqual(panel.get_recipe().ops, [])

    def test_a_recipe_shown_while_measuring_drops_the_run(self):
        # Undo/Redo, Paste and presets reach the panel through set_recipe
        # (the Edit pane and the Preview window both); a run measured for
        # the settings it replaced must not land on top (PR #306 pre-review).
        jobs = []
        panel = self.make_panel(jobs=jobs)
        changes = []
        panel.connect("changed", lambda _p: changes.append(1))
        panel.set_source_image(self.source)
        self.assertTrue(panel.apply_auto_tone())
        shown = Recipe(
            ops=[{"op": "levels", "v": 1, "black": 30, "mid": 1.4, "white": 220}]
        )
        panel.set_recipe(shown)
        self.assertEqual(
            panel.auto_row.get_subtitle(), panel_module.AUTO_CANCELLED_SUBTITLE
        )
        self.assertTrue(panel.auto_button.get_sensitive())
        jobs[0]()  # the worker finally finishes
        self.assertEqual(changes, [])
        self.assertEqual(panel.get_recipe().to_dict(), shown.to_dict())
        self.assertEqual(
            panel.auto_row.get_subtitle(), panel_module.AUTO_CANCELLED_SUBTITLE
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AutoToneEditPaneTests(unittest.TestCase):
    """The Edit pane's Undo and Paste/presets while Auto tone measures.

    PR #306 pre-review: they reach the panel through ``set_recipe``,
    which used to leave the run going, so the levels measured for the
    old settings were written onto the new ones afterwards.
    """

    WB = {"op": "neutral", "v": 1, "gains": [1.6, 1.0, 0.7]}

    @classmethod
    def setUpClass(cls):
        AutoToneUITests.setUpClass()

    def setUp(self):
        from studio.ui.edit_page import EditPage, _dpi_pair

        tmp = Path(tempfile.mkdtemp(prefix="auto_tone_edit_", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.src = tmp / "a.tiff"
        with_cast(neutral_scene(), CASTS["mixed"]).save(self.src)
        before = self.src.read_bytes()
        self.addCleanup(lambda: self.assertEqual(self.src.read_bytes(), before))
        patch = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        patch.start()
        self.addCleanup(patch.stop)
        # The real load open_files starts, the histogram count, the live
        # render and an edit's debounce land here, never in a later test
        # (#403).
        gui_harness.finish_work_before_cleanup(self, debounce=True)
        self.page = EditPage(presets_dir=tmp / "presets")
        self.page.open_files([str(self.src)])
        with Image.open(self.src) as handle:
            self.base = handle.convert("RGB")
            dpi = _dpi_pair(handle.info)
        self.page._on_load_done(
            self.page._load_generation, str(self.src), self.base, dpi, None, False
        )
        # The worker is queued here, so the test acts while it measures;
        # its result is delivered at once when the job runs.
        self.jobs = []
        runner = self.page._panel._auto_runner
        runner._start_worker = self.jobs.append
        runner._post = _post_inline

    def panel_ops(self):
        return {op["op"]: op for op in self.page._panel.get_recipe().ops}

    def test_undo_while_measuring_writes_no_stale_levels_and_keeps_redo(self):
        page = self.page
        doc = page._current_doc()
        page.commit_recipe(Recipe(ops=[self.WB]))  # history: [empty, WB]
        self.assertTrue(page._panel.apply_auto_tone())  # measures WITH the WB
        self.assertEqual(len(self.jobs), 1)
        self.assertTrue(page.undo())  # Ctrl+Z while it measures
        self.assertEqual(
            page._panel.auto_row.get_subtitle(), panel_module.AUTO_CANCELLED_SUBTITLE
        )
        self.jobs.pop(0)()  # the worker finishes
        page._flush_pending_edit()  # where the debounce timer would fire
        self.assertEqual(self.panel_ops(), {})
        self.assertEqual(doc["recipe"].ops, [])
        self.assertTrue(doc["history"].can_redo)
        self.assertEqual(
            page._panel.auto_row.get_subtitle(), panel_module.AUTO_CANCELLED_SUBTITLE
        )
        self.assertTrue(page.redo())
        self.assertEqual(self.panel_ops(), {"neutral": self.WB})

    def test_a_preset_or_paste_while_measuring_keeps_its_own_levels(self):
        page = self.page
        self.assertTrue(page._panel.apply_auto_tone())
        levels_op = {"op": "levels", "v": 1, "black": 30, "mid": 1.4, "white": 220}
        page.commit_recipe(Recipe(ops=[self.WB, levels_op]))
        self.jobs.pop(0)()
        page._flush_pending_edit()
        shown = self.panel_ops()["levels"]
        self.assertEqual((shown["black"], shown["mid"], shown["white"]), (30, 1.4, 220))
        self.assertEqual(
            page._current_doc()["recipe"].to_dict(),
            Recipe(ops=[self.WB, levels_op]).to_dict(),
        )

    def test_a_run_nothing_interrupts_still_lands_as_one_undo_step(self):
        page = self.page
        doc = page._current_doc()
        page.commit_recipe(Recipe(ops=[self.WB]))
        self.assertTrue(page._panel.apply_auto_tone())
        self.jobs.pop(0)()
        page._flush_pending_edit()
        expected = auto.auto_tone_for_recipe(self.base, Recipe(ops=[self.WB]))
        shown = {
            key: value
            for key, value in self.panel_ops()["levels"].items()
            if key not in ("op", "v")
        }
        self.assertEqual(shown, expected["levels"])
        self.assertEqual(
            page._panel.auto_row.get_subtitle(), panel_module.AUTO_ROW_SUBTITLE
        )
        self.assertTrue(page.undo())
        self.assertEqual(self.panel_ops(), {"neutral": self.WB})
        self.assertTrue(doc["history"].can_redo)


class AutoToneRunnerTests(unittest.TestCase):
    """The off-thread run's rules, headless (issue #79's probe fix)."""

    @staticmethod
    def make_runner(jobs=None):
        results, errors = [], []
        runner = auto_runner.AutoToneRunner(
            results.append,
            errors.append,
            start_worker=(jobs.append if jobs is not None else _run_inline),
            post_to_main=_post_inline,
        )
        return runner, results, errors

    def test_a_result_is_delivered(self):
        runner, results, errors = self.make_runner()
        runner.request(lambda: "measured")
        self.assertEqual(results, ["measured"])
        self.assertEqual(errors, [])

    def test_a_failure_reports_its_message(self):
        runner, results, errors = self.make_runner()

        def boom():
            raise ValueError("bad image")

        runner.request(boom)
        self.assertEqual(results, [])
        self.assertEqual(errors, ["bad image"])

    def test_a_newer_request_drops_the_older_result(self):
        jobs = []
        runner, results, errors = self.make_runner(jobs=jobs)
        runner.request(lambda: "old")
        runner.request(lambda: "new")
        jobs.pop(0)()  # the first run finishes late
        self.assertEqual(results, [])
        self.assertEqual(runner.dropped, 1)
        jobs.pop(0)()
        self.assertEqual(results, ["new"])

    def test_cancel_drops_the_result(self):
        jobs = []
        runner, results, errors = self.make_runner(jobs=jobs)
        runner.request(lambda: "measured")
        runner.cancel()
        jobs.pop(0)()
        self.assertEqual(results, [])
        self.assertEqual(runner.dropped, 1)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ManualStringsTests(unittest.TestCase):
    """docs/USER_MANUAL.md quotes every Auto tone UI string verbatim."""

    def test_every_ui_string_is_in_the_manual(self):
        manual = " ".join(
            (REPO_ROOT / "docs" / "USER_MANUAL.md").read_text(encoding="utf-8").split()
        )
        strings = [
            panel_module.AUTO_ROW_TITLE,
            panel_module.AUTO_ROW_SUBTITLE,
            panel_module.AUTO_BUTTON_LABEL,
            panel_module.AUTO_TOOLTIP,
            panel_module.AUTO_NO_SOURCE_TOOLTIP,
            panel_module.AUTO_STYLE_TITLE,
            panel_module.AUTO_STYLE_TOOLTIP,
            panel_module.AUTO_CAST_TITLE,
            panel_module.AUTO_CAST_TOOLTIP,
            panel_module.AUTO_FAILED_SUBTITLE.split("{")[0].strip(),
            panel_module.AUTO_MEASURING_SUBTITLE,
            panel_module.AUTO_CANCELLED_SUBTITLE,
            panel_module.AUTO_NOTHING_SUBTITLE,
        ]
        strings += [auto.PRESETS[key]["label"] for key in auto.PRESETS]
        strings += list(auto.CAST_METHODS.values())
        for text in strings:
            with self.subTest(text=text):
                self.assertIn(" ".join(text.split()), manual)


if __name__ == "__main__":
    unittest.main()
