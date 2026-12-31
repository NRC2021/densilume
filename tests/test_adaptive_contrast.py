"""Issue #85 (PAR-18): adaptive contrast — shadow lift, highlight
compression, local contrast.

Headless and scanner-free. The op contract, the issue's acceptance
criterion (shadow mean rises, clipped highlights do not increase,
midtone neutrality preserved) and the Auto suggestion (decision P3) run
everywhere; the venv parity and CLAHE tests are guarded with
``@unittest.skipUnless(venv_worker.available(), ...)``; the panel tests
use the display canary of ``tests/test_adjust_panel.py``.

Parity tolerance, stated: the two tone implementations use independent
box approximations of the same Gaussian blur and independent luma
roundings, so they agree to within ``PARITY_TOLERANCE`` levels per
channel. Measured worst case across hard-edge, noise and gradient
fixtures is 1; the tolerance keeps one level of headroom. The local
``local_contrast > 0`` stage is deliberately NOT part of the parity
claim: the venv runs CLAHE, the fallback runs an unsharp — two
different algorithms, and the UI labels which one ran.

Fallback clipping ceiling, stated (River, PR #154): the fallback works
on luminance only and newly clips at most ``FALLBACK_CLIP_CEILING``
(1 %) of channel samples at local contrast 0.3, 0.6 and 1.0 — on a
generated dark textured scene everywhere, and on a copy of
``~/Downloads/Test.tiff`` where that file exists. "Newly clipped" is
defined in ``newly_clipped_fraction``. It must still visibly work: at
local contrast 1 its mean change per channel sample is at least
``FALLBACK_MIN_MEAN_CHANGE`` (5 levels) on the same two pictures.

Memory, issue #315: ``RowStripTests`` (headless) shows the fallback's
float planes are built one strip of 512 rows at a time, with the whole
image's bytes on a fixture taller than two strips with a ragged last
strip, at blur radii that reach across a strip boundary (and that a
strip blurred on its own would get wrong). ``VenvRowStripTests`` (venv
only) shows the same byte match for the venv engine's 128-row strips,
pins its mask blur to the three whole-array box blurs it replaced, and
bounds numpy's traced peak (``tracemalloc``) per pixel.

Run from the repo root:

    python3 -m unittest tests.test_adaptive_contrast -v
"""

import hashlib
import math
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.edit_io as edit_io_module
import studio.jobs as jobs
import studio.ops as ops
import studio.ops.adaptive_contrast as ac
import studio.raw_archive as raw_archive
import studio.render as render_module
import studio.ui.live_preview as live_preview
import studio.venv_worker as venv_worker
from studio.recipe import Recipe

NEEDS_VENV = unittest.skipUnless(
    venv_worker.available(), "filmscan venv unavailable"
)

#: Non-identity, tone-only params shared by the tests.
ACTIVE = {
    "shadow_lift": 0.6,
    "highlight_comp": 0.6,
    # 15 % of the 160 px fixture's long edge = a 24 px blur radius.
    "mask_size": 15.0,
    "local_contrast": 0.0,
}

#: Stated per-channel parity tolerance between the PIL op and the venv
#: worker's ``adaptive_contrast`` operation (see the module docstring).
PARITY_TOLERANCE = 2

#: Stated tolerance for midtone neutrality: the squared gates keep the
#: drift of a 110..165 band to a few levels even at full strength.
MIDTONE_TOLERANCE = 4.0


def tone_fixture(width=160, height=120):
    """Dark / midtone / bright thirds with a clipped patch.

    Large uniform blocks so the blurred mask follows the region rather
    than the noise: the shadows sit in a dark neighbourhood (they
    lift), the clipped patch sits in a bright neighbourhood (it
    compresses), and the middle band sits among midtones (it stays
    neutral). Grey pixels keep r == g == b so one channel reads the
    whole story.
    """
    image = Image.new("RGB", (width, height))
    px = image.load()
    for y in range(height):
        for x in range(width):
            if x < width // 3:
                value = 14 + (x * 20) // (width // 3)
            elif x < 2 * width // 3:
                value = 118 + ((x - width // 3) * 40) // (width // 3)
            else:
                value = 205 + ((x - 2 * width // 3) * 35) // (
                    width - 2 * width // 3
                )
                if y < height // 4 and x >= 5 * width // 6:
                    value = 255
            px[x, y] = (value, value, value)
    return image


def checker_fixture(size=(128, 96)):
    """Hard black/white blocks — the worst case for blur mismatches."""
    image = Image.new("RGB", size, (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, size[0] // 2 - 1, size[1] // 2 - 1], fill=(0, 0, 0))
    draw.rectangle(
        [size[0] // 2, size[1] // 2, size[0] - 1, size[1] - 1], fill=(0, 0, 0)
    )
    return image


def noise_fixture(size=(96, 72), seed=7):
    """Seeded RGB noise."""
    rng = random.Random(seed)
    image = Image.new("RGB", size)
    image.putdata(
        [
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range(size[0] * size[1])
        ]
    )
    return image


def max_channel_diff(left, right):
    """Largest per-sample difference between two same-sized images."""
    return max(abs(a - b) for a, b in zip(left.tobytes(), right.tobytes()))


def rgb_pixels(image):
    """An RGB image's pixels as (r, g, b) tuples, in row order."""
    data = image.tobytes()
    return list(zip(data[0::3], data[1::3], data[2::3]))


def newly_clipped_fraction(before, after):
    """The share of channel samples an op NEWLY clipped (PR #154).

    A channel sample is newly clipped when it is 0 or 255 in ``after``
    but was not that same value in ``before`` (the op's input). A sample
    already at 0 or 255 does not count, nor does one that stays put.
    Both images must have the same mode and size.
    """
    if before.mode != after.mode or before.size != after.size:
        raise ValueError("newly_clipped_fraction needs same-shaped images")
    old = before.tobytes()
    new = after.tobytes()
    newly = sum(
        1
        for was, now in zip(old, new)
        if (now == 0 and was != 0) or (now == 255 and was != 255)
    )
    return newly / len(old)


def dark_textured_fixture(size=(240, 160), seed=85):
    """A dark, textured colour scene with bright textured objects.

    Built like the project's ``Test.tiff``, the hard case for a
    large-radius unsharp: most of the frame is dark (luma about 16 to
    32), beside bright patches, so a darkening halo pushes near-black
    samples onto 0. Seeded grain and no file, so CI runs it. Every
    sample is within 2..252: nothing starts clipped.
    """
    width, height = size
    rng = random.Random(seed)
    patches = ((30, 25, 90, 70), (140, 40, 210, 120), (60, 100, 110, 150))
    image = Image.new("RGB", size)
    px = image.load()
    for y in range(height):
        for x in range(width):
            if any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in patches):
                value = 205 + 25 * math.sin(x / 5.0) * math.cos(y / 7.0)
                value += rng.randint(-8, 8)
            else:
                value = 24 + 8 * math.sin(x / 11.0 + y / 13.0) + rng.randint(-8, 8)
            tint = (6, 0, -6) if (x // 20 + y // 20) % 2 else (-6, 0, 6)
            px[x, y] = tuple(
                max(2, min(252, int(round(value + shift)))) for shift in tint
            )
    return image


def grey_and_colour_fixture(size=(160, 120)):
    """A grey gradient with saturated red, green and blue blocks on it.

    Every pixel outside the blocks is grey (R == G == B), and many sit
    right beside a block: a per-channel unsharp tints exactly those.
    """
    width, height = size
    image = Image.new("RGB", size)
    px = image.load()
    for y in range(height):
        for x in range(width):
            value = 40 + (175 * x) // (width - 1)
            px[x, y] = (value, value, value)
    draw = ImageDraw.Draw(image)
    colours = ((220, 30, 30), (30, 200, 40), (40, 50, 220))
    for row, top in enumerate(range(6, height - 12, 24)):
        for column, left in enumerate(range(6, width - 12, 24)):
            fill = colours[(row + column) % 3]
            draw.rectangle([left, top, left + 11, top + 11], fill=fill)
    return image


class OpContractTests(unittest.TestCase):
    """The registry contract every op must honour (P4: version 1)."""

    def test_defaults_are_valid_and_identity(self):
        params = ac.validate({})
        self.assertEqual(list(params), [p.name for p in ac.PARAMS])
        self.assertTrue(ac.is_identity({}))
        for image in (tone_fixture(), tone_fixture().convert("L")):
            with self.subTest(mode=image.mode):
                before = image.tobytes()
                out = ac.apply_pil(image, params)
                self.assertIsNot(out, image)
                self.assertEqual(out.mode, image.mode)
                self.assertEqual(out.size, image.size)
                self.assertEqual(out.tobytes(), before)
                self.assertEqual(image.tobytes(), before)

    def test_identity_on_rgba_returns_rgb_like_an_active_setting(self):
        """Issue #239's op contract: at identity a mode other than L or RGB
        comes back as RGB, the same mode an active setting returns."""
        for mode in ("RGBA", "P", "CMYK"):
            image = tone_fixture().convert(mode)
            before = image.tobytes()
            with self.subTest(mode=mode):
                idle = ac.apply_pil(image, {})
                active = ac.apply_pil(image, ACTIVE)
                self.assertEqual(idle.mode, "RGB")
                self.assertEqual(idle.mode, active.mode)
                self.assertIsNot(idle, image)
                self.assertEqual(idle.tobytes(), image.convert("RGB").tobytes())
                self.assertEqual(image.tobytes(), before)

    def test_bad_params_raise_value_error(self):
        image = tone_fixture()
        cases = [
            [],
            None,
            {"bogus": 1},
            {"shadow_lift": 1.5},
            {"shadow_lift": -0.1},
            {"shadow_lift": True},
            {"shadow_lift": "x"},
            {"highlight_comp": 2.0},
            {"mask_size": 0.4},
            {"mask_size": 25.5},
            {"mask_size": "5"},
            {"mask_size": True},
            {"local_contrast": -1},
            {"auto_clip_pct": 11},
        ]
        for params in cases:
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    ac.validate(params)
                with self.assertRaises(ValueError):
                    ac.apply_pil(image, params)
                with self.assertRaises(ValueError):
                    ac.is_identity(params)

    def test_registered_spatial_op_without_a_lut(self):
        """Spatial by design: no ``lut()``, canonical slot, order-checked."""
        self.assertIs(ops.get("adaptive_contrast"), ac)
        self.assertFalse(hasattr(ac, "lut"))
        self.assertEqual(ac.VERSION, 1)
        ops.check_order(["levels", "adaptive_contrast", "grain"])
        with self.assertRaises(ValueError):
            ops.check_order(["adaptive_contrast", "levels"])
        self.assertEqual(
            ops.step_labels([{"op": "adaptive_contrast", "v": 1}]),
            ["adaptive contrast"],
        )

    def test_active_params_change_pixels_and_inputs_stay_intact(self):
        image = tone_fixture()
        before = image.tobytes()
        out = ac.apply_pil(image, ACTIVE)
        self.assertIsNot(out, image)
        self.assertNotEqual(out.tobytes(), before)
        self.assertEqual(image.tobytes(), before)

    def test_original_file_on_disk_is_byte_identical(self):
        scratch = Path(tempfile.mkdtemp(prefix="ac-tests-"))
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "original.tiff"
        tone_fixture().save(path, format="TIFF")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as image:
            out = ac.apply_pil(image, ACTIVE)
        self.assertIsNotNone(out)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), digest)

    def test_render_runs_it_as_a_spatial_step(self):
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **ACTIVE}])
        out, steps = render_module.render(tone_fixture(), recipe)
        self.assertEqual(steps, ["adaptive contrast"])
        identity, identity_steps = render_module.render(
            tone_fixture(), Recipe(ops=[])
        )
        self.assertEqual(identity_steps, [])


class AcceptanceTests(unittest.TestCase):
    """Issue #85 criterion 1, with every tolerance stated."""

    def setUp(self):
        self.image = tone_fixture()
        self.before = list(self.image.getdata())
        self.after = list(ac.apply_pil(self.image, ACTIVE).getdata())
        self.shadow_idx = [
            i for i, pixel in enumerate(self.before) if pixel[0] < 64
        ]
        self.mid_idx = [
            i for i, pixel in enumerate(self.before) if 110 <= pixel[0] <= 165
        ]
        self.clipped_before = sum(1 for p in self.before if p[0] == 255)
        self.clipped_after = sum(1 for p in self.after if p[0] == 255)

    def _mean(self, values, positions):
        return sum(values[i][0] for i in positions) / len(positions)

    def test_fixture_has_all_three_regions(self):
        """Guards the fixture itself: every claim below needs pixels."""
        self.assertTrue(self.shadow_idx)
        self.assertTrue(self.mid_idx)
        self.assertGreater(self.clipped_before, 0)

    def test_shadow_mean_rises(self):
        before = self._mean(self.before, self.shadow_idx)
        after = self._mean(self.after, self.shadow_idx)
        # Measured +30 on this fixture; the margin keeps the claim real.
        self.assertGreater(after, before + 5.0, (before, after))

    def test_clipped_highlights_do_not_increase(self):
        self.assertLessEqual(self.clipped_after, self.clipped_before)

    def test_midtone_neutrality_within_the_stated_tolerance(self):
        before = self._mean(self.before, self.mid_idx)
        after = self._mean(self.after, self.mid_idx)
        self.assertLessEqual(
            abs(after - before),
            MIDTONE_TOLERANCE,
            f"midtone mean drifted {after - before:+.3f} "
            f"(stated tolerance ±{MIDTONE_TOLERANCE})",
        )


class AutoSuggestionTests(unittest.TestCase):
    """Decision P3: auto writes explicit numbers, never hidden state."""

    def test_dark_fixture_suggests_a_lift_as_explicit_numbers(self):
        suggested = ac.suggest_params(tone_fixture())
        self.assertEqual(
            set(suggested),
            {"shadow_lift", "highlight_comp", "mask_size", "auto_clip_pct"},
        )
        for key, value in suggested.items():
            with self.subTest(key=key):
                self.assertIsInstance(value, (int, float))
                self.assertNotIsInstance(value, bool)
        self.assertGreater(suggested["shadow_lift"], 0.0)
        # the suggestion is recipe-ready; only the default
        # local_contrast row is filled in by validate
        self.assertEqual(
            ac.validate(suggested), {**suggested, "local_contrast": 0.0}
        )

    def test_bright_fixture_suggests_compression(self):
        suggested = ac.suggest_params(Image.new("RGB", (64, 64), (240,) * 3))
        self.assertGreater(suggested["highlight_comp"], 0.0)
        self.assertEqual(suggested["shadow_lift"], 0.0)

    def test_flat_mid_grey_suggests_nothing(self):
        suggested = ac.suggest_params(Image.new("RGB", (64, 64), (128,) * 3))
        self.assertEqual(suggested["shadow_lift"], 0.0)
        self.assertEqual(suggested["highlight_comp"], 0.0)

    def test_the_clip_percent_it_used_is_stored_explicitly(self):
        suggested = ac.suggest_params(tone_fixture(), clip_pct=1.0)
        self.assertEqual(suggested["auto_clip_pct"], 1.0)
        self.assertEqual(ac.validate(suggested)["auto_clip_pct"], 1.0)
        default_clip = ac.suggest_params(tone_fixture())
        self.assertEqual(default_clip["auto_clip_pct"], 0.5)

    def test_clip_zero_measures_the_real_brightest_value(self):
        # Regression: the percentile returned 255 at a 100 % target, so a
        # dark frame (brightest 100) got full highlight compression.
        dark = Image.linear_gradient("L").resize((64, 64)).point(
            lambda v: v * 100 // 255
        )
        self.assertEqual(ac.suggest_params(dark, clip_pct=0.0)["highlight_comp"], 0.0)
        self.assertEqual(ac.suggest_params(dark, clip_pct=0.5)["highlight_comp"], 0.0)

    def test_bad_arguments_raise_value_error(self):
        with self.assertRaises(ValueError):
            ac.suggest_params(None)
        with self.assertRaises(ValueError):
            ac.suggest_params(tone_fixture(), clip_pct=11)
        with self.assertRaises(ValueError):
            ac.suggest_params(tone_fixture(), clip_pct=-1)
        with self.assertRaises(ValueError):
            ac.suggest_params(tone_fixture(), clip_pct=True)


class ResolutionIndependenceTests(unittest.TestCase):
    """mask_size is relative, so a proxy previews what the full render saves."""

    def test_mask_radius_scales_with_the_long_edge(self):
        self.assertEqual(ac.mask_radius_px((160, 120), 15.0), 24.0)
        self.assertEqual(ac.mask_radius_px((1200, 800), 5.0), 60.0)
        self.assertEqual(ac.mask_radius_px((6000, 4000), 5.0), 300.0)
        self.assertEqual(ac.mask_radius_px((10, 8), 0.5), 1.0)   # never below 1 px

    def test_a_proxy_matches_the_downscaled_full_render(self):
        full = tone_fixture(960, 720)
        proxy = full.resize((240, 180), Image.Resampling.BILINEAR)
        params = dict(ACTIVE, mask_size=10.0)
        full_out = ac.apply_pil(full, params).resize(
            (240, 180), Image.Resampling.BILINEAR
        )
        proxy_out = ac.apply_pil(proxy, params)
        # Measured: a relative mask gives a mean difference of about
        # 0.03 levels; the old fixed 24 px radius gave about 0.67, because
        # the proxy's mask covered a 4x larger share of the picture.
        diff = ImageChops.difference(full_out, proxy_out)
        mean = sum(ImageStat.Stat(diff).mean) / 3.0
        self.assertLess(mean, 0.2, mean)


class VenvParityTests(unittest.TestCase):
    """Issue #85 criterion 2: where both paths apply, they agree."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ac-venv-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _venv_apply(self, image, params, name="out.tiff"):
        """The worker op run directly on ``image``; returns the result."""
        source = self.tmp / "in.tiff"
        target = self.tmp / name
        image.save(source, format="TIFF")
        result = venv_worker.request(
            "adaptive_contrast",
            input=str(source),
            output=str(target),
            shadow_lift=params["shadow_lift"],
            highlight_comp=params["highlight_comp"],
            mask_radius=ac.mask_radius_px(image.size, params["mask_size"]),
            local_contrast=params["local_contrast"],
        )
        out = Image.open(target)
        out.load()
        self.addCleanup(out.close)
        return result, out

    @NEEDS_VENV
    def test_tone_paths_agree_within_the_stated_tolerance(self):
        """Both paths apply the same tone math; the blurs are different
        box approximations, so the agreement is stated, not exact."""
        fixtures = (
            ("tone", tone_fixture()),
            ("hard-edge", checker_fixture()),
            ("noise", noise_fixture()),
            ("L-mode", tone_fixture().convert("L")),
        )
        for label, fixture in fixtures:
            with self.subTest(fixture=label):
                pil_out = ac.apply_pil(fixture, ACTIVE)
                _, remote = self._venv_apply(fixture, ACTIVE, f"{label}.tiff")
                self.assertEqual(pil_out.mode, remote.mode)
                self.assertEqual(pil_out.size, remote.size)
                diff = max_channel_diff(pil_out, remote)
                self.assertLessEqual(
                    diff,
                    PARITY_TOLERANCE,
                    f"{label}: PIL vs venv differ by {diff} levels "
                    f"(stated tolerance {PARITY_TOLERANCE})",
                )

    @NEEDS_VENV
    def test_venv_clahe_path_runs_and_reports_itself(self):
        image = tone_fixture()
        mask_result, mask_out = self._venv_apply(image, ACTIVE, "mask.tiff")
        self.assertEqual(mask_result["backend"], "mask")
        clahe_params = dict(ACTIVE, local_contrast=0.7)
        clahe_result, clahe_out = self._venv_apply(
            image, clahe_params, "clahe.tiff"
        )
        self.assertEqual(clahe_result["backend"], "clahe")
        # CLAHE actually did something beyond the tone stage
        self.assertGreater(max_channel_diff(mask_out, clahe_out), 0)

    @NEEDS_VENV
    def test_apply_pil_local_contrast_delegates_to_the_venv(self):
        """With a working venv the op's local contrast IS the CLAHE
        path, byte for byte."""
        image = tone_fixture()
        clahe_params = dict(ACTIVE, local_contrast=0.7)
        _, remote = self._venv_apply(image, clahe_params, "delegate.tiff")
        via_op = ac.apply_pil(image, clahe_params)
        self.assertEqual(max_channel_diff(via_op, remote), 0)

    @NEEDS_VENV
    def test_the_written_tiff_names_its_photometric(self):
        """PR #154 probe: the worker's ``imwrite`` passes ``photometric``
        (as ``heal_venv_script.py`` does), so the tag never depends on
        tifffile guessing it from the array."""
        _, colour = self._venv_apply(tone_fixture(), ACTIVE, "photometric-rgb.tiff")
        _, grey = self._venv_apply(
            tone_fixture().convert("L"), ACTIVE, "photometric-grey.tiff"
        )
        self.assertEqual(colour.tag_v2[262], 2)   # PhotometricInterpretation: RGB
        self.assertEqual(grey.tag_v2[262], 1)     # ...: MinIsBlack


class ClaheNeutralTests(unittest.TestCase):
    """PR #154 probe: the CLAHE path keeps neutral pixels neutral.

    Its LAB round trip rounds each channel on its own and left grey
    pixels a level off (a B&W picture gained faint colour); the worker
    now writes one value to all three channels of every grey input pixel.
    """

    setUp = VenvParityTests.setUp
    _venv_apply = VenvParityTests._venv_apply

    def _tinted(self, before, after, label):
        """How many of ``before``'s grey pixels are not grey in ``after``."""
        old = rgb_pixels(before)
        new = rgb_pixels(after)
        grey = [i for i, (r, g, b) in enumerate(old) if r == g == b]
        self.assertGreater(len(grey), 0, label)
        return sum(1 for i in grey if len(set(new[i])) != 1)

    @NEEDS_VENV
    def test_a_grey_rgb_input_comes_back_grey(self):
        fixtures = (
            ("tone", tone_fixture()),
            ("dark texture", dark_textured_fixture().convert("L").convert("RGB")),
        )
        for label, fixture in fixtures:
            for level in CEILING_LEVELS:
                with self.subTest(fixture=label, local_contrast=level):
                    params = dict(ACTIVE, local_contrast=level)
                    result, out = self._venv_apply(
                        fixture, params, f"{label}-{level}.tiff"
                    )
                    self.assertEqual(result["backend"], "clahe")
                    tinted = self._tinted(fixture, out, label)
                    self.assertEqual(tinted, 0, f"{tinted} grey pixels gained colour")

    @NEEDS_VENV
    def test_a_colour_image_keeps_its_neutral_pixels_neutral(self):
        fixture = grey_and_colour_fixture()
        for level in CEILING_LEVELS:
            with self.subTest(local_contrast=level):
                params = {
                    "shadow_lift": 0.0,
                    "highlight_comp": 0.0,
                    "mask_size": 5.0,
                    "local_contrast": level,
                }
                result, out = self._venv_apply(fixture, params, f"colour-{level}.tiff")
                self.assertEqual(result["backend"], "clahe")
                self.assertNotEqual(out.tobytes(), fixture.tobytes())
                tinted = self._tinted(fixture, out, "colour")
                self.assertEqual(tinted, 0, f"{tinted} grey pixels gained colour")


class FallbackTests(unittest.TestCase):
    """Any worker failure falls back to the in-process path (labelled)."""

    def test_local_contrast_falls_back_when_the_worker_fails(self):
        image = tone_fixture()
        before = image.tobytes()
        with mock.patch.object(
            venv_worker,
            "request",
            side_effect=venv_worker.VenvWorkerError("venv python not found"),
        ) as request:
            out = ac.apply_pil(image, dict(ACTIVE, local_contrast=0.7))
            self.assertTrue(request.called, "the venv path must be tried first")
        self.assertEqual(out.mode, image.mode)
        self.assertEqual(out.size, image.size)
        self.assertEqual(image.tobytes(), before)
        # the fallback really applied local contrast (unsharp), not a no-op
        tone_only = ac.apply_pil(image, ACTIVE)
        self.assertNotEqual(out.tobytes(), tone_only.tobytes())

    def test_tone_only_never_touches_the_worker(self):
        with mock.patch.object(venv_worker, "request") as request:
            ac.apply_pil(tone_fixture(), ACTIVE)
            request.assert_not_called()

    def test_identity_never_touches_the_worker(self):
        with mock.patch.object(venv_worker, "request") as request:
            ac.apply_pil(tone_fixture(), {})
            request.assert_not_called()


def saturated_fixture(size=(200, 150)):
    """Saturated colours in a dark (lifted) and a bright (compressed)
    neighbourhood: the cases a luma-driven delta could clip."""
    width, height = size
    image = Image.new("RGB", size, (20, 20, 20))
    draw = ImageDraw.Draw(image)
    # A dark, saturated red: luma ~83, red channel 248 (review case).
    draw.rectangle([40, 50, 80, 90], fill=(248, 8, 30))
    # A bright yellow with a low blue channel, on a bright surround.
    draw.rectangle([width // 2, 0, width - 1, height - 1], fill=(235, 235, 235))
    draw.rectangle([140, 50, 180, 90], fill=(255, 250, 12))
    return image


class SaturatedColourTests(unittest.TestCase):
    """Review of PR #154, finding 1: no channel may clip because of the op."""

    FULL = {"shadow_lift": 1.0, "highlight_comp": 1.0, "mask_size": 5.0}

    def _clipped(self, image, value):
        return sum(1 for pixel in image.getdata() for c in pixel if c == value)

    def test_shadow_lift_never_clips_a_saturated_channel(self):
        image = saturated_fixture()
        out = ac.apply_pil(image, self.FULL)
        self.assertLessEqual(self._clipped(out, 255), self._clipped(image, 255))
        # The red patch is still lifted where it has headroom.
        before = image.getpixel((60, 70))
        after = out.getpixel((60, 70))
        self.assertLess(after[0], 255)
        self.assertGreater(after[1], before[1])
        # Every channel moved by the same amount (no hue bent by a clip).
        moved = {a - b for a, b in zip(after, before)}
        self.assertEqual(len(moved), 1, (before, after))

    def test_highlight_compression_never_crushes_a_channel(self):
        image = saturated_fixture()
        out = ac.apply_pil(image, self.FULL)
        self.assertLessEqual(self._clipped(out, 0), self._clipped(image, 0))
        before = image.getpixel((160, 70))
        after = out.getpixel((160, 70))
        moved = {b - a for a, b in zip(after, before)}
        self.assertEqual(len(moved), 1, (before, after))
        # Capped by the blue channel: it stops at 1, never reaching 0.
        self.assertGreater(after[2], 0)

    def test_greys_are_unchanged_by_the_cap(self):
        """The cap equals the final clamp on a grey, so greys render as before."""
        grey = tone_fixture()
        as_l = ac.apply_pil(grey.convert("L"), ACTIVE)
        as_rgb = ac.apply_pil(grey, ACTIVE)
        r, g, b = as_rgb.split()
        self.assertEqual(r.tobytes(), g.tobytes())
        self.assertEqual(g.tobytes(), b.tobytes())
        self.assertLessEqual(max_channel_diff(r, as_l), 1)


def near_extremes_fixture(size=(200, 140), seed=154):
    """Textured colour stripes: near-white, mid-tone, near-black, mid-tone.

    Every 25 px the stripe changes, so the large-radius detail is big at
    each edge and the unlimited push would run far past the little room
    a near-white or near-black pixel has. Channels differ within a pixel
    (a warm white, a greenish black), so a clamp on one channel would
    show as an unequal move. Seeded grain, no file.
    """
    width, height = size
    rng = random.Random(seed)
    bases = ((249, 241, 233), (128, 120, 112), (7, 13, 4), (128, 120, 112))
    image = Image.new("RGB", size)
    px = image.load()
    for y in range(height):
        for x in range(width):
            base = bases[(x // 25) % 4]
            jitter = rng.randint(-4, 4)
            px[x, y] = tuple(max(0, min(255, c + jitter)) for c in base)
    return image


def mean_change(before, after):
    """Mean absolute change per channel sample, in levels."""
    return sum(ImageStat.Stat(ImageChops.difference(before, after)).mean) / len(
        before.getbands()
    )


#: The fallback must visibly do something at full strength (River, PR
#: #154): at least this mean change per channel sample at local contrast
#: 1. Measured 10.98 levels on ``dark_textured_fixture`` and 8.20 on
#: ``Test.tiff``; the 6 % cap tried before gave 1.83 and 1.09.
FALLBACK_MIN_MEAN_CHANGE = 5.0

#: The project's shared test scan; tests use a copy, never the file.
TEST_TIFF = Path("~/Downloads/Test.tiff").expanduser()


class FallbackAmountTests(unittest.TestCase):
    """The fallback works at full strength (amount 1.0) and eases off
    near black and white (River's decision on PR #154, replacing a 6 %
    cap; the first version was 400 % per channel, review finding 4)."""

    def _full(self, image):
        return ac._pil_local_contrast(image, ac.validate({"local_contrast": 1.0}))

    def test_full_strength_amount_is_one(self):
        self.assertEqual(ac._FALLBACK_AMOUNT, 1.0)

    def test_it_visibly_changes_the_generated_scene(self):
        fixture = dark_textured_fixture()
        change = mean_change(fixture, self._full(fixture))
        self.assertGreaterEqual(
            change,
            FALLBACK_MIN_MEAN_CHANGE,
            f"mean change {change:.2f} levels at local contrast 1",
        )

    @unittest.skipUnless(TEST_TIFF.exists(), "~/Downloads/Test.tiff not present")
    def test_it_visibly_changes_test_tiff(self):
        tmp = Path(tempfile.mkdtemp(prefix="ac-test-tiff-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        copy = tmp / "Test.tiff"
        shutil.copyfile(TEST_TIFF, copy)
        with Image.open(copy) as handle:
            image = handle.convert("RGB")
        change = mean_change(image, self._full(image))
        self.assertGreaterEqual(
            change,
            FALLBACK_MIN_MEAN_CHANGE,
            f"mean change {change:.2f} levels at local contrast 1",
        )

    def test_roll_off_never_moves_a_pixel_past_its_room(self):
        """Up by at most 255 - max(R, G, B), down by at most min(R, G, B),
        and the same for all three channels, so no clamp ever acted."""
        fixture = near_extremes_fixture()
        params = ac.validate({"local_contrast": 1.0})
        luma = fixture.convert("L")
        blurred = luma.filter(
            ac.ImageFilter.GaussianBlur(
                radius=ac.mask_radius_px(fixture.size, params["mask_size"])
            )
        )
        out = self._full(fixture)
        past_room = unequal = overshoot = 0
        for before, after, y, m in zip(
            rgb_pixels(fixture), rgb_pixels(out), luma.tobytes(), blurred.tobytes()
        ):
            detail = y - m
            room = 255 - max(before) if detail > 0 else min(before)
            if detail and abs(detail) > room:
                past_room += 1
            moves = {a - b for a, b in zip(after, before)}
            if len(moves) != 1:
                unequal += 1
                continue
            move = moves.pop()
            if (move > 0 and move > 255 - max(before)) or (
                move < 0 and -move > min(before)
            ):
                overshoot += 1
        # The fixture really needs the limiter: unlimited, these would clip.
        self.assertGreater(past_room, fixture.width * fixture.height // 4)
        self.assertEqual(unequal, 0, f"{unequal} pixels moved unequally (a clamp)")
        self.assertEqual(overshoot, 0, f"{overshoot} pixels moved past their room")

    def test_strength_zero_is_identity(self):
        for fixture in (dark_textured_fixture(), near_extremes_fixture()):
            out = ac._pil_local_contrast(fixture, ac.validate({"local_contrast": 0.0}))
            self.assertEqual(out.tobytes(), fixture.tobytes())


#: River's ceiling on PR #154: the share of channel samples the fallback
#: may newly clip (see ``newly_clipped_fraction``) at these strengths.
FALLBACK_CLIP_CEILING = 0.01
CEILING_LEVELS = (0.3, 0.6, 1.0)


class FallbackClippingTests(unittest.TestCase):
    """River's decision on PR #154: the fallback works on luminance only,
    and its strength is capped so it newly clips at most 1 % of samples.

    Every other param stays at its default, so the fallback is measured
    on its own: a tone lift or compression first would move samples away
    from 0 and 255 and hide its clipping.
    """

    def _fallback(self, image, level):
        with _failing_worker():
            return ac.apply_pil(image, {"local_contrast": level})

    def _assert_ceiling(self, image):
        for level in CEILING_LEVELS:
            with self.subTest(local_contrast=level):
                fraction = newly_clipped_fraction(image, self._fallback(image, level))
                self.assertLessEqual(
                    fraction,
                    FALLBACK_CLIP_CEILING,
                    f"local contrast {level}: {fraction:.2%} of samples newly "
                    f"clipped (ceiling {FALLBACK_CLIP_CEILING:.0%})",
                )

    def test_newly_clipped_counts_only_new_clips(self):
        before = Image.new("L", (4, 1))
        before.putdata([0, 255, 1, 254])
        after = Image.new("L", (4, 1))
        after.putdata([0, 255, 0, 255])
        self.assertEqual(newly_clipped_fraction(before, before), 0.0)
        self.assertEqual(newly_clipped_fraction(before, after), 0.5)

    def test_synthetic_texture_stays_under_the_ceiling(self):
        fixture = dark_textured_fixture()
        before = fixture.tobytes()
        self._assert_ceiling(fixture)
        self.assertEqual(fixture.tobytes(), before)

    @unittest.skipUnless(TEST_TIFF.exists(), "~/Downloads/Test.tiff not present")
    def test_test_tiff_stays_under_the_ceiling(self):
        tmp = Path(tempfile.mkdtemp(prefix="ac-test-tiff-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        copy = tmp / "Test.tiff"
        shutil.copyfile(TEST_TIFF, copy)
        with Image.open(copy) as handle:
            image = handle.convert("RGB")
        self._assert_ceiling(image)

    def test_fallback_keeps_grey_pixels_grey(self):
        fixture = grey_and_colour_fixture()
        grey = [i for i, (r, g, b) in enumerate(rgb_pixels(fixture)) if r == g == b]
        self.assertGreater(len(grey), fixture.width * fixture.height // 2)
        for level in CEILING_LEVELS:
            with self.subTest(local_contrast=level):
                out = self._fallback(fixture, level)
                self.assertNotEqual(out.tobytes(), fixture.tobytes())
                pixels = rgb_pixels(out)
                tinted = [i for i in grey if len(set(pixels[i])) != 1]
                self.assertEqual(
                    len(tinted), 0, f"{len(tinted)} grey pixels gained colour"
                )

    def test_one_luma_delta_moves_all_three_channels(self):
        """Wherever no channel hit 0 or 255, R, G and B moved equally."""
        fixture = grey_and_colour_fixture()
        out = self._fallback(fixture, 1.0)
        unequal = 0
        for before, after in zip(rgb_pixels(fixture), rgb_pixels(out)):
            if 0 in after or 255 in after:
                continue
            if len({a - b for a, b in zip(after, before)}) != 1:
                unequal += 1
        self.assertEqual(unequal, 0, f"{unequal} pixels moved unequally")


def _failing_worker():
    return mock.patch.object(
        venv_worker,
        "request",
        side_effect=venv_worker.VenvWorkerError("venv python not found"),
    )


def _fake_worker(backend):
    """A worker stub that writes a plausible output and reports ``backend``."""

    def request(operation, input, output, **params):
        with Image.open(input) as source:
            source.load()
            source.save(output, format="TIFF")
        return {"backend": backend}

    return mock.patch.object(venv_worker, "request", side_effect=request)


LOCAL = dict(ACTIVE, local_contrast=0.5)


class EngineRecordTests(unittest.TestCase):
    """Review finding 2 (option 3) and 3: every render records its engine."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ac-engines-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_fallback_records_pil_usm(self):
        with _failing_worker(), ops.recording_engines() as engines:
            ac.apply_pil(tone_fixture(), LOCAL)
        self.assertEqual(engines, {"adaptive_contrast": ac.ENGINE_FALLBACK})

    def test_clahe_records_cv2_clahe(self):
        with _fake_worker("clahe"), ops.recording_engines() as engines:
            ac.apply_pil(tone_fixture(), LOCAL)
        self.assertEqual(engines, {"adaptive_contrast": ac.ENGINE_CLAHE})

    def test_a_reply_that_did_not_run_clahe_is_the_fallback(self):
        with _fake_worker("mask"), ops.recording_engines() as engines:
            ac.apply_pil(tone_fixture(), LOCAL)
        self.assertEqual(engines, {"adaptive_contrast": ac.ENGINE_FALLBACK})

    def test_tone_only_and_identity_record_nothing(self):
        with ops.recording_engines() as engines:
            ac.apply_pil(tone_fixture(), ACTIVE)
            ac.apply_pil(tone_fixture(), {})
        self.assertEqual(engines, {})

    def test_recording_outside_a_block_is_a_no_op(self):
        with _failing_worker():
            ac.apply_pil(tone_fixture(), LOCAL)   # must not raise

    def test_render_file_reports_and_describes_the_engine(self):
        src = self.tmp / "src.tiff"
        tone_fixture().save(src, format="TIFF")
        before = src.read_bytes()
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **LOCAL}])
        with _failing_worker():
            result = render_module.render_file(src, recipe, self.tmp / "out.tiff")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["engines"], {"adaptive_contrast": "pil-usm"})
        with Image.open(self.tmp / "out.tiff") as out:
            description = out.tag_v2.get(270)
        self.assertIn("engines adaptive_contrast=pil-usm", description)
        self.assertEqual(src.read_bytes(), before)

    def test_the_save_message_names_the_fallback_engine(self):
        """River's decision (PR #154): a save writes WITH the fallback
        and says so — it never refuses and never hides which engine ran."""
        src = self.tmp / "src.tiff"
        tone_fixture().save(src, format="TIFF")
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **LOCAL}])
        with _failing_worker():
            result = edit_io_module.save_edit(str(src), recipe)
        self.assertTrue(result["ok"], result)
        self.assertIn(ac.ENGINE_FALLBACK_NOTE, result["message"])

    def test_the_save_message_is_empty_when_the_engine_it_wanted_ran(self):
        """A save that got CLAHE has nothing to confess."""
        src = self.tmp / "src.tiff"
        tone_fixture().save(src, format="TIFF")
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **LOCAL}])
        with _fake_worker("clahe"):
            result = edit_io_module.save_edit(str(src), recipe)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["message"], "")

    def _archive_save(self, recipe):
        """Re-save a raw archive through the Edit pane's archive hook."""
        scan = self.tmp / "scan.tiff"
        tone_fixture().save(scan, format="TIFF")
        archive = self.tmp / "archive"
        exported = raw_archive.export_raw_archive(str(scan), str(archive))
        self.assertTrue(exported["ok"], exported)

        class Page:
            def register_opener(self, opener, patterns, label):
                self.opener = opener

            def get_working_space(self):
                return "srgb"

            def _toast(self, text):
                raise AssertionError(text)

        page = Page()
        raw_archive.attach_to_edit_page(page)
        target = page.opener(str(archive))
        self.assertIsNotNone(target)
        return target.save(recipe)

    def test_the_archive_save_message_names_the_fallback_engine(self):
        """River's decision (PR #154) holds for an archive re-edit too: an
        archive with no engine record cannot mismatch, so the fallback
        must still be named on its own."""
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **LOCAL}])
        with _failing_worker():
            result = self._archive_save(recipe)
        self.assertTrue(result["ok"], result)
        self.assertIn(ac.ENGINE_FALLBACK_NOTE, result["message"])

    def test_the_archive_save_message_is_empty_when_clahe_ran(self):
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **LOCAL}])
        with _fake_worker("clahe"):
            result = self._archive_save(recipe)
        self.assertTrue(result["ok"], result)
        self.assertNotIn(ac.ENGINE_FALLBACK_NOTE, result["message"])

    def test_render_file_without_engines_keeps_its_description(self):
        src = self.tmp / "src.tiff"
        tone_fixture().save(src, format="TIFF")
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **ACTIVE}])
        result = render_module.render_file(src, recipe, self.tmp / "out.tiff")
        self.assertEqual(result["engines"], {})
        with Image.open(self.tmp / "out.tiff") as out:
            self.assertNotIn("engines", out.tag_v2.get(270))

    def _scanned_description(self, params):
        """A scan's ``_adjusted`` file for an exposure whose extra op is
        adaptive contrast with ``params``, written the way every scan
        path writes it (``jobs.apply_exposure_adjustments`` then
        ``jobs.write_adjusted_outputs``); returns its ImageDescription.
        """
        capture = self.tmp / "capture.tiff"
        tone_fixture().save(capture, format="TIFF")
        before = capture.read_bytes()
        exposure = {
            "levels": (0, 1.0, 255), "profile": None, "sharpen": 0.0,
            "grain": 0, "heal": False, "heal_sensitivity": 50,
            "wb_gains": None,
            "extra_ops": [{"op": "adaptive_contrast", "v": 1, **params}],
        }
        with Image.open(capture) as image:
            image.load()
            adjusted, steps = jobs.apply_exposure_adjustments(image, exposure)
            self.assertNotIn(ops.ENGINES_INFO_KEY, image.info)
        self.assertEqual(steps, ["adaptive contrast"])
        out = self.tmp / "capture_adjusted.tiff"
        _sidecar, error = jobs.write_adjusted_outputs(
            exposure, str(capture), adjusted, str(out), steps
        )
        self.assertIsNone(error)
        self.assertEqual(capture.read_bytes(), before)
        with Image.open(out) as written:
            return written.tag_v2.get(270)

    def test_a_scanned_adjusted_file_names_the_fallback_engine(self):
        """Since #245 scans run this tool: a scan whose local contrast fell
        back says so in its ``_adjusted`` file, as ``render_file`` does."""
        with _failing_worker():
            description = self._scanned_description(LOCAL)
        self.assertTrue(description.startswith("Densilume Studio adjusted output"))
        self.assertTrue(description.endswith("; engines adaptive_contrast=pil-usm"))

    def test_a_scanned_adjusted_file_names_clahe_when_it_ran(self):
        with _fake_worker("clahe"):
            description = self._scanned_description(LOCAL)
        self.assertTrue(description.endswith("; engines adaptive_contrast=cv2-clahe"))

    def test_a_scanned_file_without_engines_keeps_its_description(self):
        self.assertNotIn("engines", self._scanned_description(ACTIVE))

    def test_fingerprint_records_the_engine(self):
        src = self.tmp / "src.tiff"
        tone_fixture().save(src, format="TIFF")
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **LOCAL}])
        with _failing_worker():
            fingerprint = raw_archive.render_fingerprint(src, recipe)
        self.assertEqual(fingerprint["engines"], {"adaptive_contrast": "pil-usm"})

    def test_mismatch_note_names_both_engines(self):
        note = raw_archive.engine_mismatch_note(
            {"adaptive_contrast": "cv2-clahe"}, {"adaptive_contrast": "pil-usm"}
        )
        self.assertEqual(
            note,
            raw_archive.ENGINE_MISMATCH_NOTE.format(
                step="adaptive contrast", now="pil-usm", then="cv2-clahe"
            ),
        )

    def test_no_mismatch_when_equal_absent_or_unrecorded(self):
        same = {"adaptive_contrast": "cv2-clahe"}
        self.assertEqual(raw_archive.engine_mismatch_note(same, dict(same)), "")
        self.assertEqual(raw_archive.engine_mismatch_note({}, same), "")
        self.assertEqual(raw_archive.engine_mismatch_note(same, {}), "")
        self.assertEqual(raw_archive.engine_mismatch_note(None, same), "")

    def test_live_render_tags_its_result_with_the_engines(self):
        image = tone_fixture()
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **LOCAL}])
        with _failing_worker():
            out = live_preview._default_render(image, recipe)
        self.assertEqual(
            out.info[ops.ENGINES_INFO_KEY], {"adaptive_contrast": "pil-usm"}
        )
        self.assertNotIn(ops.ENGINES_INFO_KEY, image.info)
        tone_only = live_preview._default_render(
            image, Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **ACTIVE}])
        )
        self.assertNotIn(ops.ENGINES_INFO_KEY, tone_only.info)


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
    from studio.ui.tools.adaptive_contrast_panel import (
        CHECKING_NOTE,
        FALLBACK_NOTE,
        VENV_NOTE,
        AdaptiveContrastTool,
    )


def tall_strip_scene(width=48, height=2 * 512 + 77, seed=315):
    """A scene taller than two row strips, with a ragged last strip.

    1101 = 2 x 512 + 77 rows (``_rows.STRIP_ROWS`` is 512). Seeded
    colour noise, with dark and bright bands that straddle the strip
    boundaries at rows 512 and 1024, saturated colour blocks and grey
    ramps, so the blurred masks change sharply right where a strip
    ends: a mask blurred strip by strip could not match the whole
    image's mask there.
    """
    rng = random.Random(seed)
    image = Image.new("RGB", (width, height))
    image.putdata(
        [
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range(width * height)
        ]
    )
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 440, width - 1, 560], fill=(12, 16, 20))
    draw.rectangle([0, 990, width - 1, 1050], fill=(240, 236, 230))
    draw.rectangle([4, 500, 20, 530], fill=(248, 8, 30))
    draw.rectangle([24, 1010, 40, 1040], fill=(255, 250, 12))
    for top in range(30, height, 131):
        for x in range(width):
            value = 10 + (235 * x) // (width - 1)
            draw.point((x, top), fill=(value, value, value))
    return image


class RowStripTests(unittest.TestCase):
    """Issue #315: the fallback's float planes are built strip by strip.

    The blurs read a neighbourhood, so they still run on the whole
    image. The fallback's per-pixel float work after its blur (about a
    dozen 32-bit planes) runs over strips of ``_rows.STRIP_ROWS`` rows,
    which gives the whole image's bytes with a fraction of the memory.
    The tone stage stays whole-image: its planes are all 8-bit. The
    fixture is taller than two strips with a ragged last strip, and the
    mask sizes give blur radii (55 and 275 px) that reach well across a
    strip boundary.
    """

    #: Tone only, the fallback with all three controls, each control on
    #: its own, at a normal and the largest mask size. The venv engine's
    #: test runs them all; this engine strips only the local contrast.
    CASES = (
        dict(ACTIVE, mask_size=5.0),
        dict(ACTIVE, mask_size=25.0),
        {"shadow_lift": 1.0, "mask_size": 5.0},
        {"highlight_comp": 1.0, "mask_size": 12.0},
        {"local_contrast": 1.0, "mask_size": 5.0},
        dict(ACTIVE, mask_size=5.0, local_contrast=0.6),
        dict(ACTIVE, mask_size=25.0, local_contrast=1.0),
    )

    def setUp(self):
        # The fallback engine: the venv path is a separate test below.
        patcher = mock.patch.object(ac, "_venv_apply", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def whole_and_strips(self, image, params):
        from studio.ops import _rows

        self.assertEqual(_rows.STRIP_ROWS, 512)
        before = image.tobytes()
        with mock.patch.object(_rows, "STRIP_ROWS", 10**6):
            whole = ac.apply_pil(image, params)
        strips = ac.apply_pil(image, params)
        self.assertEqual(image.tobytes(), before)  # the input is untouched
        return whole, strips

    def test_strips_give_the_whole_image_bytes(self):
        for mode in ("RGB", "L"):
            scene = tall_strip_scene().convert(mode)
            for params in self.CASES:
                if not params.get("local_contrast"):
                    continue  # tone only: no strips in this engine
                with self.subTest(mode=mode, params=sorted(params.items())):
                    whole, strips = self.whole_and_strips(scene, params)
                    self.assertEqual(
                        (strips.mode, strips.size), (whole.mode, whole.size)
                    )
                    self.assertEqual(whole.mode, mode)
                    self.assertEqual(strips.tobytes(), whole.tobytes())
                    self.assertNotEqual(whole.tobytes(), scene.tobytes())

    def test_the_blur_reaches_across_a_strip_boundary(self):
        """The fixture has teeth: blurring each strip on its own (the
        same pixel radius, no rows from its neighbours) gives different
        bytes, so the byte match above holds only because the blur saw
        the whole image."""
        scene = tall_strip_scene()
        for params in (self.CASES[4], self.CASES[6]):
            with self.subTest(params=sorted(params.items())):
                p = ac.validate(params)
                radius = ac.mask_radius_px(scene.size, p["mask_size"])
                self.assertGreater(radius, 50)
                toned = ac._tone(scene, p)
                whole = ac._pil_local_contrast(toned, p)
                amount = ac._FALLBACK_AMOUNT * p["local_contrast"]
                naive = Image.new("RGB", scene.size)
                for top in range(0, scene.size[1], 512):
                    box = (0, top, scene.size[0], min(top + 512, scene.size[1]))
                    piece = toned.crop(box)
                    alone = piece.convert("L").filter(
                        ImageFilter.GaussianBlur(radius=radius)
                    )
                    naive.paste(
                        ac._local_contrast_strip(ac._with_mask(piece, alone), amount),
                        box[:2],
                    )
                self.assertNotEqual(naive.tobytes(), whole.tobytes())

    def _sizes(self, target, name, params, scene):
        """The sizes of the images ``target.name`` was called with."""
        original = getattr(target, name)
        seen = []

        def spy(*args, **kwargs):
            images = [a for a in args if isinstance(a, Image.Image)]
            images += [v for v in kwargs.values() if isinstance(v, Image.Image)]
            seen.append(images[0].size)
            return original(*args, **kwargs)

        with mock.patch.object(target, name, side_effect=spy, autospec=True):
            ac.apply_pil(scene, params)
        return seen

    def test_the_float_planes_are_built_one_strip_at_a_time(self):
        scene = tall_strip_scene()
        for mode, per_strip in (("RGB", 5), ("L", 3)):
            with self.subTest(mode=mode):
                # detail, eased, then one clamp per band, in each strip.
                sizes = self._sizes(
                    ac.ImageMath, "lambda_eval", self.CASES[5], scene.convert(mode)
                )
                heights = [h for _, h in sizes]
                self.assertEqual(
                    heights, [512] * (2 * per_strip) + [77] * per_strip
                )

    def test_the_blurs_still_see_the_whole_image(self):
        scene = tall_strip_scene()
        sizes = self._sizes(Image.Image, "filter", self.CASES[5], scene)
        # One mask blur for the tone stage, one for the fallback.
        self.assertEqual(sizes, [scene.size, scene.size])

    def test_a_packed_strip_gives_back_its_pixels_luma_and_mask(self):
        scene = tall_strip_scene()
        mask = scene.convert("L").filter(ImageFilter.GaussianBlur(radius=9))
        for image in (scene, scene.convert("L")):
            with self.subTest(mode=image.mode):
                bands, luma, back = ac._unpack(ac._with_mask(image, mask))
                self.assertEqual(
                    [band.tobytes() for band in bands],
                    [band.tobytes() for band in image.split()],
                )
                self.assertEqual(luma.tobytes(), image.convert("L").tobytes())
                self.assertEqual(back.tobytes(), mask.tobytes())

    def test_an_image_one_strip_tall_runs_in_one_piece(self):
        scene = tall_strip_scene(height=512)
        sizes = self._sizes(ac.ImageMath, "lambda_eval", self.CASES[4], scene)
        self.assertEqual([h for _, h in sizes], [512] * 5)


#: Runs ``studio/venv_worker_script.py``'s adaptive_contrast directly in
#: the filmscan venv, once in strips (the default) and once with one
#: strip, and reports the bytes' hashes and numpy's traced peak.
_VENV_STRIP_DRIVER = r"""
import hashlib, importlib.util, json, sys, tracemalloc
script, source, params = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
spec = importlib.util.spec_from_file_location("densilume_worker", script)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
import numpy, tifffile

def run(name):
    target = source + "." + name + ".tiff"
    request = dict(params, id=1, op="adaptive_contrast", input=source, output=target)
    tracemalloc.start()
    result = worker._handle(request, numpy, tifffile)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    data = tifffile.imread(target)
    return {"result": result, "sha": hashlib.sha256(data.tobytes()).hexdigest(),
            "shape": list(data.shape), "peak": peak}

strips = run("strips")
worker._STRIP_ROWS = 10 ** 6
whole = run("whole")
print(json.dumps({"strips": strips, "whole": whole}))
"""


#: Compares the worker's ``_mask_blur`` with the three whole-array
#: ``_box_blur`` calls it was before issue #315, byte for byte.
_VENV_BLUR_DRIVER = r"""
import importlib.util, json, math, sys
spec = importlib.util.spec_from_file_location("densilume_worker", sys.argv[1])
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
import numpy

rng = numpy.random.default_rng(315)
same = []
for shape, sigma in (((1101, 48), 55.05), ((1101, 48), 275.25), ((300, 700), 35.0),
                     ((97, 61), 1.0), ((640, 129), 12.5)):
    luma = rng.integers(0, 256, shape).astype(numpy.uint8)
    window = int(round(math.sqrt(4.0 * sigma * sigma + 1.0)))
    if window % 2 == 0:
        window += 1
    radius = (window - 1) // 2
    old = luma.astype(numpy.float64)
    for _ in range(3):
        old = worker._box_blur(old, numpy, radius)
    new = worker._mask_blur(luma, sigma, numpy)
    same.append(new.dtype == old.dtype and new.tobytes() == old.tobytes())
print(json.dumps(same))
"""


@NEEDS_VENV
class VenvRowStripTests(unittest.TestCase):
    """Issue #315: the venv engine works in strips of rows too.

    Its mask blur and CLAHE still see the whole image; the float64 work
    around them runs over strips of the worker's ``_STRIP_ROWS`` (128)
    rows, with the same bytes as one whole-image pass. On the 1101-row
    fixture that is eight full strips and a ragged one of 77 rows.
    numpy's allocations are traced by ``tracemalloc``, so the peak is
    measured exactly, not as RSS.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ac-venv-strips-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def drive(self, image, params):
        import json
        import subprocess

        source = self.tmp / f"in-{image.mode}-{image.size[0]}x{image.size[1]}.tiff"
        image.save(source, format="TIFF")
        request = {
            "shadow_lift": params.get("shadow_lift", 0.0),
            "highlight_comp": params.get("highlight_comp", 0.0),
            "local_contrast": params.get("local_contrast", 0.0),
            "mask_radius": ac.mask_radius_px(image.size, params["mask_size"]),
        }
        done = subprocess.run(
            [
                str(venv_worker.VENV_PYTHON),
                "-I",
                "-c",
                _VENV_STRIP_DRIVER,
                str(venv_worker.VENV_SCRIPT),
                str(source),
                json.dumps(request),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_strips_give_the_whole_image_bytes(self):
        for mode in ("RGB", "L"):
            scene = tall_strip_scene().convert(mode)
            for params in RowStripTests.CASES:
                with self.subTest(mode=mode, params=sorted(params.items())):
                    report = self.drive(scene, params)
                    strips, whole = report["strips"], report["whole"]
                    self.assertEqual(strips["shape"][:2], [1101, 48])
                    self.assertEqual(strips["result"], whole["result"])
                    self.assertEqual(strips["sha"], whole["sha"])

    def test_the_mask_blur_matches_three_box_blurs(self):
        """The mask blur now runs in one buffer and in strips; its
        values are the three whole-array box blurs' to the last bit,
        including a radius wider than the image (275 px on 48 columns)."""
        import json
        import subprocess

        done = subprocess.run(
            [
                str(venv_worker.VENV_PYTHON),
                "-I",
                "-c",
                _VENV_BLUR_DRIVER,
                str(venv_worker.VENV_SCRIPT),
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), [True] * 5)

    def test_peak_memory_stays_a_few_planes_deep(self):
        """At 1.4 MP (all three controls) numpy's traced peak stays
        under 40 bytes a pixel (measured: 28.5). Before #315 it was
        171.5; the same code with one strip for the whole image takes
        151."""
        scene = tall_strip_scene(width=1100, height=1300)
        report = self.drive(scene, dict(ACTIVE, mask_size=5.0, local_contrast=0.6))
        pixels = 1100 * 1300
        per_pixel = report["strips"]["peak"] / pixels
        self.assertEqual(report["strips"]["sha"], report["whole"]["sha"])
        self.assertLess(per_pixel, 40.0, f"{per_pixel:.1f} bytes a pixel")


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for widget-building test classes."""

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
        cls.Gtk = Gtk


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AdaptiveContrastToolTests(_DisplayTestCase):
    """The panel tool: round trip, the Auto button, the path label."""

    def setUp(self):
        self.changes = []
        self.tool = AdaptiveContrastTool(lambda: self.changes.append(1))

    def test_identity_round_trip(self):
        self.tool.set_params(None)
        self.assertIsNone(self.tool.get_op())
        self.tool.set_params(
            {
                "shadow_lift": 0.4,
                "highlight_comp": 0.2,
                "mask_size": 8.0,
                "local_contrast": 0.3,
                "auto_clip_pct": 1.5,
            }
        )
        self.assertEqual(
            self.tool.get_op(),
            {
                "op": "adaptive_contrast",
                "v": 1,
                "shadow_lift": 0.4,
                "highlight_comp": 0.2,
                "mask_size": 8.0,
                "local_contrast": 0.3,
                "auto_clip_pct": 1.5,
            },
        )
        # tone off but local contrast on keeps the op alive
        self.tool.set_params({"local_contrast": 0.5})
        self.assertEqual(self.tool.get_op()["local_contrast"], 0.5)

    def test_auto_writes_explicit_values_from_the_source(self):
        self.tool.set_source_image(tone_fixture())
        self.assertTrue(self.tool.auto_button.get_sensitive())
        expected = ac.suggest_params(self.tool._source)
        self.tool.auto_button.emit("clicked")
        self.assertEqual(len(self.changes), 1)
        op = self.tool.get_op()
        self.assertEqual(op["shadow_lift"], expected["shadow_lift"])
        self.assertEqual(op["highlight_comp"], expected["highlight_comp"])
        self.assertEqual(op["mask_size"], expected["mask_size"])
        # P3: the clip % it used rides along as an informational param
        self.assertEqual(op["auto_clip_pct"], 0.5)
        self.assertIn("Clip 0.5%", self.tool.auto_row.get_subtitle())

    def test_a_hand_edit_clears_the_auto_record(self):
        """River's decision (PR #154): once a value is hand-edited the
        numbers are the photographer's, so the "came from Auto" record
        goes and the Auto row stops claiming a clip percentage."""
        self.tool.set_source_image(tone_fixture())
        self.tool.auto_button.emit("clicked")
        self.assertIn("Clip 0.5%", self.tool.auto_row.get_subtitle())
        self.assertEqual(self.tool.get_op()["auto_clip_pct"], 0.5)

        self.changes.clear()
        self.tool.shadow_row.set_value(0.31)
        self.assertEqual(len(self.changes), 1)          # one edit, one change
        self.assertNotIn("auto_clip_pct", self.tool.get_op())
        self.assertNotIn("Clip", self.tool.auto_row.get_subtitle())

        self.tool.auto_button.emit("clicked")            # Auto records again
        self.assertIn("Clip 0.5%", self.tool.auto_row.get_subtitle())
        self.tool.local_row.set_value(0.2)               # ANY hand edit clears
        self.assertNotIn("auto_clip_pct", self.tool.get_op())

    def test_auto_keeps_a_hand_set_mask_size(self):
        """River's decision (PR #154): Auto fills the tone values but
        leaves a mask size the photographer chose alone."""
        self.tool.set_source_image(tone_fixture())
        self.tool.radius_row.set_value(12.0)
        self.tool.auto_button.emit("clicked")
        self.assertEqual(self.tool.radius_row.get_value(), 12.0)
        self.assertEqual(self.tool.get_op()["mask_size"], 12.0)

        self.tool.set_params(None)                        # an untouched row
        self.assertEqual(self.tool.radius_row.get_value(), 5.0)
        self.tool.auto_button.emit("clicked")
        self.assertEqual(
            self.tool.get_op()["mask_size"],
            ac.suggest_params(tone_fixture())["mask_size"],
        )

    def test_a_quarter_mask_size_survives_another_edit(self):
        """Luz's PR #154 approval: the recipe keeps the mask size that was
        set. A loaded 5.25 used to save back as 5.2 after any other edit,
        because the tool rounded it to one decimal."""
        self.tool.set_params({"shadow_lift": 0.4, "mask_size": 5.25})
        self.assertEqual(self.tool.get_op()["mask_size"], 5.25)
        self.changes.clear()
        self.tool.shadow_row.set_value(0.5)               # another edit
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["mask_size"], 5.25)

    def test_auto_is_disabled_without_a_source_image(self):
        self.assertFalse(self.tool.auto_button.get_sensitive())
        self.tool.set_source_image(tone_fixture())
        self.assertTrue(self.tool.auto_button.get_sensitive())
        self.tool.set_source_image(None)
        self.assertFalse(self.tool.auto_button.get_sensitive())

    def test_set_source_image_never_emits(self):
        before = list(self.changes)
        self.tool.set_source_image(tone_fixture())
        self.tool.set_source_image(None)
        self.assertEqual(self.changes, before)

    def test_note_names_the_local_contrast_path(self):
        # Hidden while local contrast is off.
        self.assertFalse(self.tool.note_label.get_visible())
        self.tool.local_row.set_value(0.5)
        self.assertTrue(self.tool.note_label.get_visible())
        # Which note, before a preview: tests/test_local_contrast_check.py.
        self.assertIn(
            self.tool.note_label.get_text(), (VENV_NOTE, FALLBACK_NOTE, CHECKING_NOTE)
        )
        self.tool.local_row.set_value(0.0)
        self.assertFalse(self.tool.note_label.get_visible())

    def test_set_params_restores_the_note_visibility(self):
        self.tool.set_params({"local_contrast": 0.5})
        self.assertTrue(self.tool.note_label.get_visible())
        self.tool.set_params(None)
        self.assertFalse(self.tool.note_label.get_visible())

    def test_note_follows_the_engine_the_live_render_used(self):
        self.tool.set_params({"local_contrast": 0.5})
        self.tool.set_live_engines({"adaptive_contrast": ac.ENGINE_FALLBACK})
        self.assertEqual(self.tool.note_label.get_text(), FALLBACK_NOTE)
        self.tool.set_live_engines({"adaptive_contrast": ac.ENGINE_CLAHE})
        self.assertEqual(self.tool.note_label.get_text(), VENV_NOTE)
        # A render without local contrast leaves the note alone.
        self.tool.set_live_engines({})
        self.assertEqual(self.tool.note_label.get_text(), VENV_NOTE)

    def test_panel_passes_live_engines_to_the_tool(self):
        panel = AdjustmentPanel()
        image = tone_fixture()
        image.info[ops.ENGINES_INFO_KEY] = {
            "adaptive_contrast": ac.ENGINE_FALLBACK
        }
        self.assertIs(panel.decorate_live_result(image), image)
        self.assertEqual(
            panel.tools["adaptive_contrast"].note_label.get_text(), FALLBACK_NOTE
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AdjustmentPanelSourceFeedTests(_DisplayTestCase):
    """``AdjustmentPanel.set_source_image`` reaches every measuring tool."""

    def test_panel_feeds_the_source_to_the_auto_tool(self):
        panel = AdjustmentPanel()
        changes = []
        panel.connect("changed", lambda p: changes.append(1))
        image = tone_fixture()
        panel.set_source_image(image)
        self.assertIs(panel.tools["adaptive_contrast"]._source, image)
        panel.set_source_image(None)
        self.assertIsNone(panel.tools["adaptive_contrast"]._source)
        # feeding a source is not a recipe edit
        self.assertEqual(changes, [])

    def test_panel_get_recipe_carries_auto_values(self):
        panel = AdjustmentPanel()
        panel.set_recipe(Recipe(ops=[]))
        tool = panel.tools["adaptive_contrast"]
        tool.set_source_image(tone_fixture())
        tool.auto_button.emit("clicked")
        ops_out = panel.get_recipe().ops
        self.assertEqual(len(ops_out), 1)
        self.assertEqual(ops_out[0]["op"], "adaptive_contrast")
        self.assertGreater(ops_out[0]["shadow_lift"], 0.0)


if __name__ == "__main__":
    unittest.main()
