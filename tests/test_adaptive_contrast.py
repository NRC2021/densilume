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

Run from the repo root:

    python3 -m unittest tests.test_adaptive_contrast -v
"""

import hashlib
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops, ImageDraw, ImageStat

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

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


class FallbackAmountTests(unittest.TestCase):
    """Review finding 4: the fallback unsharp tops out at 400 %."""

    def test_amount_scales_to_four_at_full_strength(self):
        self.assertEqual(ac._FALLBACK_MAX_AMOUNT, 4.0)
        for strength, percent in ((1.0, 400), (0.5, 200), (0.25, 100)):
            with self.subTest(strength=strength), mock.patch.object(
                ac.ImageFilter, "UnsharpMask", wraps=ac.ImageFilter.UnsharpMask
            ) as usm:
                ac._pil_local_contrast(
                    tone_fixture(), ac.validate({"local_contrast": strength})
                )
                self.assertEqual(usm.call_args.kwargs["percent"], percent)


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

    def test_render_file_without_engines_keeps_its_description(self):
        src = self.tmp / "src.tiff"
        tone_fixture().save(src, format="TIFF")
        recipe = Recipe(ops=[{"op": "adaptive_contrast", "v": 1, **ACTIVE}])
        result = render_module.render_file(src, recipe, self.tmp / "out.tiff")
        self.assertEqual(result["engines"], {})
        with Image.open(self.tmp / "out.tiff") as out:
            self.assertNotIn("engines", out.tag_v2.get(270))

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
        FALLBACK_NOTE,
        VENV_NOTE,
        AdaptiveContrastTool,
    )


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
        expected = VENV_NOTE if venv_worker.available() else FALLBACK_NOTE
        self.assertEqual(self.tool.note_label.get_text(), expected)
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
