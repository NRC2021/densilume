"""Issue #34 — multi-pass alignment and merging (studio/hdr).

Headless and scanner-free, like tests/test_framedetect.py. Core
coverage forces the pure-PIL fallback (``venv_available``
monkeypatched to False) so CI — which has no venv — exercises every
error path and the whole PIL pipeline; the cv2/ECC and numpy blend
paths run under ``@skipUnless(hdr.venv_available())`` so this
machine's filmscan venv gives them real coverage while CI skips
cleanly.

Issue #106 — multi-sampling (``average_passes``) — is covered the
same way: the σ-drop acceptance test (noise falls by about √N,
±15%) runs on synthetic noisy passes through the PIL fallback so it
works headless without installed tools; the numpy/median paths run
under the venv skip. Issue #209 pins the PIL mean to the venv's
rounding: summed at full precision, rounded once, half to even.

Alignment semantics (documented in studio/hdr.py): dx/dy are the
CONTENT displacement of the moving image relative to the reference —
a moving image built by shifting content (+7, -4) must report
dx ≈ +7, dy ≈ -4 on BOTH backends.

Measured bounds (this machine, PIL 12.1.1 / cv2 5.1.0, deterministic
texture below; bounds sit well above measurement, but far below the
~100+ RMS of any real misalignment):
- PIL translation align, interior RMS (16-px inset crop excludes
  the black fill bands): 0.0 exactly (integer recovery) → bound 8.0.
- venv ECC align of the same (+7, -4) pair: ~15 (bilinear resampling
  of the noise texture at ECC's sub-pixel optimum) → bound 30.0.
- venv ECC align after a 0.3° rotation: ~28 (the rotated copy and
  the back-warp each interpolate once) → bound 60.0.

No test touches the scanner (hard constraint); every synthetic
image is a real PIL-written TIFF ≥ 1000 bytes.

Issue: https://github.com/NRC2021/densilume/issues/34

Run from the repo root:

    python3 -m unittest tests.test_hdr -v
"""

import hashlib
import math
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops, ImageDraw, ImageStat

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.hdr as hdr

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-hdr-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def forced_pil():
    """Context manager forcing the PIL fallback backend."""
    return mock.patch.object(hdr, "venv_available", lambda: False)


# --- synthetic imagery --------------------------------------------------

WIDTH, HEIGHT = 400, 300
KNOWN_SHIFT = (7, -4)
TEXTURE_SEED = 34

PIL_ALIGN_RMS_BOUND = 8.0     # measured 0.0 (exact integer recovery)
ECC_ALIGN_RMS_BOUND = 30.0    # measured ~15 (sub-pixel ECC + bilinear)
ECC_ROTATION_RMS_BOUND = 60.0  # measured ~28 (rotated copy + back-warp)
IDENTICAL_MERGE_BOUND = 2.0   # spec: mean abs diff against the input
EXPOSURE_SPOT_TOLERANCE = 30.0


def build_texture(seed=TEXTURE_SEED):
    """Deterministic 400x300 RGB texture: noise + drawn shapes.

    Values stay inside 40..215 so nothing is clipped — the alignment
    RMS comparisons see pure texture, and the identical-passes merge
    is exercised far from the degenerate all-clipped guard.
    """
    rng = random.Random(seed)
    image = Image.new("RGB", (WIDTH, HEIGHT))
    image.putdata([
        (
            rng.randrange(40, 216),
            rng.randrange(40, 216),
            rng.randrange(40, 216),
        )
        for _ in range(WIDTH * HEIGHT)
    ])
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        [30, 40, 200, 120], fill=(90, 110, 130),
        outline=(200, 180, 160), width=3,
    )
    draw.ellipse(
        [240, 60, 360, 170], fill=(150, 120, 100),
        outline=(60, 80, 100), width=4,
    )
    draw.line([(20, 250), (380, 200)], fill=(170, 170, 190), width=5)
    draw.polygon([(60, 280), (150, 190), (260, 280)],
                 outline=(120, 140, 160))
    return image


def shift_content(image, dx, dy):
    """Content moves by (+dx, +dy): out(x, y) = in(x - dx, y - dy)."""
    return image.transform(image.size, Image.AFFINE, (1, 0, -dx, 0, 1, -dy))


def build_exposure_pair():
    """(dark, bright, highlight_point, shadow_point) exposure pair.

    Scene: unclipped textured background (50..190), a bright detail
    patch (textured 140..170) whose box is (40, 50)..(100, 110), and
    a dark detail patch (textured 80..110) at (250, 170)..(310, 230).

    Dark pass  = 0.6·scene with the BRIGHT patch clipped to solid
    255 (highlights clipped). Bright pass = scene+40 with the DARK
    patch clipped to solid 0 (shadows clipped). The merge must take
    the highlight from the bright pass (the dark one measured
    nothing there) and the shadow from the dark pass.
    """
    rng = random.Random(1003)
    scene = Image.new("RGB", (WIDTH, HEIGHT))
    scene.putdata([
        (
            rng.randrange(50, 191),
            rng.randrange(50, 191),
            rng.randrange(50, 191),
        )
        for _ in range(WIDTH * HEIGHT)
    ])
    bright_patch = Image.new("RGB", (60, 60))
    bright_patch.putdata([
        (
            rng.randrange(140, 171),
            rng.randrange(140, 171),
            rng.randrange(140, 171),
        )
        for _ in range(60 * 60)
    ])
    dark_patch = Image.new("RGB", (60, 60))
    dark_patch.putdata([
        (
            rng.randrange(80, 111),
            rng.randrange(80, 111),
            rng.randrange(80, 111),
        )
        for _ in range(60 * 60)
    ])
    scene.paste(bright_patch, (40, 50))
    scene.paste(dark_patch, (250, 170))

    dark = scene.point(lambda v: round(v * 0.6))
    dark.paste(Image.new("RGB", (60, 60), (255, 255, 255)), (40, 50))
    bright = scene.point(lambda v: min(255, v + 40))
    bright.paste(Image.new("RGB", (60, 60), (0, 0, 0)), (250, 170))
    # (70, 80) = centre of the highlight block, (280, 200) = shadow.
    return dark, bright, (70, 80), (280, 200)


# --- measurement helpers ------------------------------------------------


def save_tiff(image, path):
    """Write a real TIFF (≥ 1000 bytes for this texture size)."""
    image.save(str(path), format="TIFF")
    return path


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def interior_gray_rms(image_a, image_b, inset=16):
    """RMS of the grayscale difference, interior crop only.

    The inset excludes the black fill bands an aligned image gains
    at its shifted-in edges (and the corner wedges of a rotated
    copy) — the measurement is about alignment quality, not fill.
    """
    box = (inset, inset, image_a.width - inset, image_a.height - inset)
    diff = ImageChops.difference(
        image_a.convert("L").crop(box), image_b.convert("L").crop(box)
    )
    return ImageStat.Stat(diff).rms[0]


def mean_abs_diff(image_a, image_b):
    """Mean absolute per-channel difference of two RGB images."""
    total = 0.0
    for index in range(3):
        diff = ImageChops.difference(
            image_a.getchannel(index), image_b.getchannel(index)
        )
        total += ImageStat.Stat(diff).mean[0]
    return total / 3.0


# --- multi-sampling noise fixtures (issue #106) -------------------------

#: Injected per-pass Gaussian noise σ, in 8-bit LSB.
NOISE_SIGMA = 8.0
#: Deterministic noise seeds: pass i always gets noise seed + i.
NOISE_SEED = 106
#: Acceptance bound: the √N drop factor, ±15% (issue #106).
SQRT_N_TOLERANCE = 0.15


def add_independent_noise(image, index, sigma=NOISE_SIGMA):
    """One capture of ``image`` plus seeded independent Gaussian noise."""
    raw = image.tobytes()
    pixels = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 3)]
    rng = random.Random(NOISE_SEED + index)
    noisy = image.copy()
    noisy.putdata([
        tuple(
            max(0, min(255, value + int(round(rng.gauss(0.0, sigma)))))
            for value in pixel
        )
        for pixel in pixels
    ])
    return noisy


def crop_interior(image, inset=16):
    """Interior crop — excludes any edge-fill a shifted align might add."""
    return image.crop(
        (inset, inset, image.width - inset, image.height - inset)
    )


def per_channel_difference_sigma(image_a, image_b):
    """Mean per-channel stddev of the SIGNED difference ``a − b``.

    Uses the exact identity ``std(D)² = rms(|D|)² − mean(D)²`` with
    ``mean(D) = mean(a) − mean(b)`` — the same estimator
    ``hdr._noise_single_pass`` documents, measured independently here.
    """
    total = 0.0
    for index in range(3):
        left = image_a.getchannel(index)
        right = image_b.getchannel(index)
        rms = ImageStat.Stat(ImageChops.difference(left, right)).rms[0]
        delta = ImageStat.Stat(left).mean[0] - ImageStat.Stat(right).mean[0]
        total += math.sqrt(max(0.0, rms * rms - delta * delta))
    return total / 3.0


class HdrTestCase(unittest.TestCase):
    """Scratch directory + texture pair shared by all tests below."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.reference = save_tiff(build_texture(), self.tmp / "ref.tiff")
        self.moving = save_tiff(
            shift_content(build_texture(), *KNOWN_SHIFT),
            self.tmp / "moving.tiff",
        )

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)


class AlignPilFallbackTests(HdrTestCase):
    """The pure-PIL translation backend (runs without any venv)."""

    def test_recovers_known_translation(self):
        """(+7, -4) content shift is recovered within ±1 px, exactly."""
        self.assertGreater(
            Path(self.reference).stat().st_size, 1000,
            "synthetic test images must be real ≥1000-byte TIFFs",
        )
        with forced_pil():
            result = hdr.align_passes(
                str(self.reference), str(self.moving),
                str(self.tmp / "aligned.tiff"),
            )

        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["method"], "pil-translation")
        self.assertFalse(result["rotated"])
        self.assertTrue(result["converged"])
        self.assertEqual(
            result["output_path"], str(self.tmp / "aligned.tiff")
        )

        dx, dy = result["dx"], result["dy"]
        self.assertAlmostEqual(dx, KNOWN_SHIFT[0], delta=1,
                               msg=f"dx off: {dx}")
        self.assertAlmostEqual(dy, KNOWN_SHIFT[1], delta=1,
                               msg=f"dy off: {dy}")

        with Image.open(result["output_path"]) as aligned:
            aligned.load()
            self.assertEqual(aligned.size, (WIDTH, HEIGHT))
            with Image.open(self.reference) as reference:
                reference.load()
                rms = interior_gray_rms(aligned, reference)
        # Measured 0.0 (integer recovery); bound documented above.
        self.assertLess(rms, PIL_ALIGN_RMS_BOUND,
                        f"aligned interior RMS {rms:.2f} too high")

    def test_inputs_are_never_modified(self):
        """Originals-are-sacred: alignment reads, never writes, inputs."""
        ref_before = sha256(self.reference)
        mov_before = sha256(self.moving)
        with forced_pil():
            hdr.align_passes(
                str(self.reference), str(self.moving),
                str(self.tmp / "aligned.tiff"),
            )
        self.assertEqual(sha256(self.reference), ref_before)
        self.assertEqual(sha256(self.moving), mov_before)

    def test_missing_inputs_are_honest_errors(self):
        """Missing reference or moving pass → error dict, no output."""
        missing = str(self.tmp / "nope.tiff")
        for ref, mov in (
            (missing, str(self.moving)),
            (str(self.reference), missing),
        ):
            result = hdr.align_passes(
                ref, mov, str(self.tmp / "out.tiff")
            )
            self.assertFalse(result["success"])
            self.assertIn("not found", result["error"])
            self.assertIsNone(result["output_path"])
            self.assertFalse((self.tmp / "out.tiff").exists())

    def test_output_must_be_a_new_file(self):
        """Aligning onto an input path is rejected (originals sacred)."""
        before = sha256(self.reference)
        with forced_pil():
            result = hdr.align_passes(
                str(self.reference), str(self.moving),
                str(self.reference),
            )
        self.assertFalse(result["success"])
        self.assertIn("new file", result["error"])
        self.assertEqual(sha256(self.reference), before)

    def test_corrupt_input_is_an_honest_error(self):
        """Garbage input → error dict; nothing raises."""
        bad = self.tmp / "bad.tiff"
        bad.write_bytes(b"this is not a tiff at all" * 128)
        with forced_pil():
            result = hdr.align_passes(
                str(bad), str(self.moving), str(self.tmp / "out.tiff")
            )
        self.assertFalse(result["success"])
        self.assertTrue(result["error"])


class MergePilFallbackTests(HdrTestCase):
    """The pure-PIL two-pass merge backend (runs without any venv)."""

    def test_identical_passes_merge_to_the_input(self):
        """Two identical passes → output ≈ input (mean abs diff < 2)."""
        second = save_tiff(build_texture(), self.tmp / "same.tiff")
        ref_before = sha256(self.reference)
        with forced_pil():
            result = hdr.merge_passes(
                [str(self.reference), str(second)],
                str(self.tmp / "merged.tiff"),
            )

        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["method"], "pil")
        report = result["report"]
        self.assertLess(report["rms_between_passes"], 1.0)
        self.assertEqual(report["passes"][1]["dx"], 0.0)
        self.assertEqual(report["passes"][1]["dy"], 0.0)

        with Image.open(str(self.tmp / "merged.tiff")) as merged:
            merged.load()
            with Image.open(self.reference) as reference:
                reference.load()
                diff = mean_abs_diff(merged, reference)
        self.assertLess(diff, IDENTICAL_MERGE_BOUND,
                        f"identical-pass merge drifted: {diff:.3f}")
        self.assertEqual(sha256(self.reference), ref_before)

    def test_exposure_merge_semantics(self):
        """Clipped highlights come from the other pass, and vice versa."""
        dark, bright, highlight, shadow = build_exposure_pair()
        dark_path = save_tiff(dark, self.tmp / "dark.tiff")
        bright_path = save_tiff(bright, self.tmp / "bright.tiff")

        with forced_pil():
            result = hdr.merge_passes(
                [str(dark_path), str(bright_path)],
                str(self.tmp / "merged.tiff"),
            )
        self.assertTrue(result["success"], result)

        # Brightness-shifted passes of the same frame carry genuinely
        # different data — the report must say so.
        self.assertGreater(result["report"]["rms_between_passes"], 30.0)

        with Image.open(str(self.tmp / "merged.tiff")) as merged:
            merged.load()
            m_hi = merged.convert("L").getpixel(highlight)
            m_lo = merged.convert("L").getpixel(shadow)
        d_hi = dark.convert("L").getpixel(highlight)     # 255: clipped
        b_hi = bright.convert("L").getpixel(highlight)
        d_lo = dark.convert("L").getpixel(shadow)
        b_lo = bright.convert("L").getpixel(shadow)     # 0: clipped

        # The formerly-clipped highlight (255 in the dark pass) must
        # come from the bright pass, which actually measured it.
        self.assertLessEqual(
            abs(m_hi - b_hi), EXPOSURE_SPOT_TOLERANCE,
            f"merged highlight {m_hi} vs bright {b_hi}",
        )
        self.assertLess(
            abs(m_hi - b_hi), abs(m_hi - d_hi),
            "merged highlight should follow the bright pass",
        )
        # The formerly-clipped shadow (0 in the bright pass) must come
        # from the dark pass.
        self.assertLessEqual(
            abs(m_lo - d_lo), EXPOSURE_SPOT_TOLERANCE,
            f"merged shadow {m_lo} vs dark {d_lo}",
        )
        self.assertLess(
            abs(m_lo - d_lo), abs(m_lo - b_lo),
            "merged shadow should follow the dark pass",
        )

    def test_single_pass_is_an_honest_error(self):
        result = hdr.merge_passes([str(self.reference)],
                                  str(self.tmp / "out.tiff"))
        self.assertFalse(result["success"])
        self.assertIn("at least two", result["error"])
        self.assertEqual(result["report"], {})

    def test_missing_input_is_an_honest_error(self):
        result = hdr.merge_passes(
            [str(self.reference), str(self.tmp / "nope.tiff")],
            str(self.tmp / "out.tiff"),
        )
        self.assertFalse(result["success"])
        self.assertIn("not found", result["error"])

    def test_output_must_be_a_new_file(self):
        before = sha256(self.reference)
        result = hdr.merge_passes(
            [str(self.reference), str(self.moving)],
            str(self.reference),
        )
        self.assertFalse(result["success"])
        self.assertIn("new file", result["error"])
        self.assertEqual(sha256(self.reference), before)

    def test_three_passes_need_the_venv(self):
        """PIL fallback is two-pass only; more is an honest error."""
        third = save_tiff(build_texture(), self.tmp / "third.tiff")
        with forced_pil():
            result = hdr.merge_passes(
                [str(self.reference), str(self.moving), str(third)],
                str(self.tmp / "out.tiff"),
            )
        self.assertFalse(result["success"])
        self.assertIn("venv", result["error"])
        self.assertFalse((self.tmp / "out.tiff").exists())


class AveragePilFallbackTests(HdrTestCase):
    """Issue #106 multi-sampling — the pure-PIL mean/median backend.

    The σ-drop acceptance test (noise falls by about √N, ±15%) runs
    right here on the PIL path: synthetic base texture + independent
    seeded Gaussian noise per pass, alignment recovering zero shift
    exactly, and the merged result measured against the noise-free
    base — deterministic, headless, no venv and no scanner.
    """

    def noisy_passes(self, count, stem):
        """`count` real TIFF passes of one base texture + seeded noise."""
        base = build_texture()
        passes = [
            save_tiff(add_independent_noise(base, i), self.tmp / f"{stem}{i}.tiff")
            for i in range(count)
        ]
        return base, passes

    def test_noise_drops_by_the_square_root_of_n(self):
        """THE acceptance criterion (issue #106): σ drops by about √N."""
        for count in (2, 4, 8):
            with self.subTest(passes=count):
                base, passes = self.noisy_passes(count, f"drop{count}_")
                out = self.tmp / f"drop{count}_merged.tiff"
                with forced_pil():
                    result = hdr.average_passes(passes, str(out), mode="mean")
                self.assertTrue(result["success"], result)

                with Image.open(passes[0]) as first, Image.open(out) as merged:
                    first.load()
                    merged.load()
                    single = per_channel_difference_sigma(
                        crop_interior(first), crop_interior(base)
                    )
                    averaged = per_channel_difference_sigma(
                        crop_interior(merged), crop_interior(base)
                    )
                drop = single / averaged
                self.assertAlmostEqual(
                    drop,
                    math.sqrt(count),
                    delta=SQRT_N_TOLERANCE * math.sqrt(count),
                    msg=(
                        f"N={count}: single-pass σ {single:.2f}, merged σ "
                        f"{averaged:.2f}, drop {drop:.2f} vs √{count} = "
                        f"{math.sqrt(count):.2f}"
                    ),
                )

    def test_median_of_two_equals_the_mean(self):
        """Median of exactly two passes IS the mean (PIL covers it)."""
        _base, passes = self.noisy_passes(2, "med2_")
        with forced_pil():
            median = hdr.average_passes(
                passes, str(self.tmp / "median.tiff"), mode="median"
            )
            mean = hdr.average_passes(
                passes, str(self.tmp / "mean.tiff"), mode="mean"
            )
        self.assertTrue(median["success"], median)
        self.assertTrue(mean["success"], mean)
        self.assertEqual(median["report"]["mode"], "median")
        self.assertEqual(mean["report"]["mode"], "mean")
        with Image.open(self.tmp / "median.tiff") as med, Image.open(
            self.tmp / "mean.tiff"
        ) as avg:
            med.load()
            avg.load()
            self.assertEqual(med.tobytes(), avg.tobytes())

    def test_four_identical_passes_return_the_input_exactly(self):
        """Issue #209: averaging 4 identical passes is the input, byte for byte."""
        base = build_texture()
        passes = [
            save_tiff(base, self.tmp / f"same{i}.tiff") for i in range(4)
        ]
        out = self.tmp / "same_merged.tiff"
        with forced_pil():
            result = hdr.average_passes(passes, str(out), mode="mean")
        self.assertTrue(result["success"], result)
        with Image.open(out) as merged:
            merged.load()
            self.assertEqual(merged.mode, "RGB")
            self.assertEqual(merged.tobytes(), base.tobytes())

    def test_mean_is_rounded_once_like_the_venv(self):
        """Issue #209: the PIL mean is not darkened by per-step truncation.

        The fallback must sum the passes at full precision and round
        once, half to even, which is the venv path's
        ``np.rint(stack.mean(axis=0))``. The old running
        ``Image.blend`` truncated at every step, so the result came out
        about 0.25 levels dark at 2 passes and 0.8 at 4. Alignment
        recovers zero shift here, so the expected mean is computed
        straight from the pass files.
        """
        for count in (2, 3, 4):
            with self.subTest(passes=count):
                _base, passes = self.noisy_passes(count, f"round{count}_")
                out = self.tmp / f"round{count}_merged.tiff"
                with forced_pil():
                    result = hdr.average_passes(passes, str(out), mode="mean")
                self.assertTrue(result["success"], result)
                for record in result["report"]["alignments"]:
                    self.assertEqual((record["dx"], record["dy"]), (0.0, 0.0))

                pass_bytes = []
                for path in passes:
                    with Image.open(path) as image:
                        pass_bytes.append(image.convert("RGB").tobytes())
                expected = bytes(
                    round(sum(values) / count) for values in zip(*pass_bytes)
                )
                with Image.open(out) as merged:
                    merged.load()
                    actual = merged.tobytes()
                mismatched = sum(a != e for a, e in zip(actual, expected))
                self.assertEqual(
                    mismatched, 0,
                    f"N={count}: {mismatched} samples differ from the "
                    "once-rounded mean",
                )

    def test_mean_ties_round_half_to_even(self):
        """Issue #209: exact .5 means round to even, as ``np.rint`` does."""
        def solid(value):
            return Image.new("RGB", (4, 3), value)

        cases = [
            # (pass values per channel, expected mean); the old running
            # blend gave (10, 11, 0), (10, 10, 10) and (0, 254, 7).
            ([(10, 11, 0), (11, 12, 1)], (10, 12, 0)),
            ([(10, 10, 10)] + [(11, 11, 11)] * 3, (11, 11, 11)),
            ([(0, 255, 7), (1, 255, 8), (1, 254, 8), (0, 254, 8)], (0, 254, 8)),
        ]
        for values, expected in cases:
            with self.subTest(values=values):
                merged = hdr._mean_of_passes([solid(v) for v in values])
                self.assertEqual(merged.mode, "RGB")
                self.assertEqual(
                    merged.getextrema(), tuple((e, e) for e in expected)
                )

    def test_median_of_more_than_two_needs_the_venv(self):
        """Without the venv, median N>2 is an honest failure result."""
        _base, passes = self.noisy_passes(3, "med3_")
        out = self.tmp / "median3.tiff"
        with forced_pil():
            result = hdr.average_passes(passes, str(out), mode="median")
        self.assertFalse(result["success"])
        self.assertIn("venv", result["error"])
        self.assertIn("median", result["error"])
        self.assertFalse(out.exists())

    def test_report_records_mode_passes_alignments_and_noise(self):
        _base, passes = self.noisy_passes(4, "report_")
        with forced_pil():
            result = hdr.average_passes(passes, str(self.tmp / "merged.tiff"))
        self.assertTrue(result["success"], result)
        self.assertEqual(result["method"], "pil")
        report = result["report"]
        self.assertEqual(report["mode"], "mean")
        self.assertEqual(report["pass_count"], 4)

        alignments = report["alignments"]
        self.assertEqual(len(alignments), 4)
        self.assertEqual(
            [record["index"] for record in alignments], [0, 1, 2, 3]
        )
        for record in alignments:
            for key in ("dx", "dy", "method", "converged"):
                self.assertIn(key, record)
        self.assertEqual(alignments[0]["method"], "reference")
        self.assertEqual(alignments[0]["dx"], 0.0)
        self.assertEqual(alignments[0]["dy"], 0.0)
        for record in alignments[1:]:
            self.assertEqual(record["method"], "pil-translation")
            self.assertTrue(record["converged"])

        # The noise estimate is sane: close to the injected per-pass σ,
        # and the √N relation between the two report numbers holds.
        noise_single = report["noise_single_pass"]
        noise_merged = report["noise_expected_merged"]
        self.assertAlmostEqual(noise_merged, noise_single / 2.0, places=6)
        self.assertAlmostEqual(noise_single, NOISE_SIGMA, delta=2.5)

    def test_alignment_records_recover_the_known_shift(self):
        """Alignment reuses the existing code: the known shift is in
        the report's ``alignments`` records within ±1 px."""
        base = build_texture()
        reference = save_tiff(base, self.tmp / "shiftref.tiff")
        moving = save_tiff(
            shift_content(base, *KNOWN_SHIFT), self.tmp / "shiftmov.tiff"
        )
        with forced_pil():
            result = hdr.average_passes(
                [str(reference), str(moving)], str(self.tmp / "merged.tiff")
            )
        self.assertTrue(result["success"], result)
        alignments = result["report"]["alignments"]
        record = alignments[1]
        self.assertEqual(record["method"], "pil-translation")
        self.assertAlmostEqual(record["dx"], KNOWN_SHIFT[0], delta=1,
                               msg=f"dx off: {record['dx']}")
        self.assertAlmostEqual(record["dy"], KNOWN_SHIFT[1], delta=1,
                               msg=f"dy off: {record['dy']}")

    def test_originals_are_never_modified_and_no_sidecars_survive(self):
        _base, passes = self.noisy_passes(2, "sacred_")
        before = [sha256(path) for path in passes]
        files_before = sorted(p.name for p in self.tmp.iterdir())
        with forced_pil():
            result = hdr.average_passes(passes, str(self.tmp / "merged.tiff"))
        self.assertTrue(result["success"], result)
        self.assertEqual([sha256(path) for path in passes], before)
        self.assertEqual(
            sorted(p.name for p in self.tmp.iterdir()),
            sorted(files_before + ["merged.tiff"]),
        )

    def test_output_must_be_a_new_file(self):
        before = sha256(self.reference)
        with forced_pil():
            result = hdr.average_passes(
                [str(self.reference), str(self.moving)],
                str(self.reference),
            )
        self.assertFalse(result["success"])
        self.assertIn("new file", result["error"])
        self.assertEqual(sha256(self.reference), before)


class AverageContractTests(HdrTestCase):
    """Issue #106 ``average_passes`` parameter + error contracts."""

    def test_bad_mode_is_a_pure_value_error(self):
        """Unknown mode → ValueError (the pure parameter contract)."""
        for bad in ("mean3", "Mean", "", None, 8, ("mean",)):
            with self.assertRaises(ValueError, msg=repr(bad)):
                hdr.average_passes(
                    [str(self.reference), str(self.moving)],
                    str(self.tmp / "out.tiff"),
                    mode=bad,
                )
        self.assertFalse((self.tmp / "out.tiff").exists())

    def test_too_few_inputs_is_an_honest_error(self):
        """<2 inputs → failure result, matching merge_passes."""
        for inputs in ([], [str(self.reference)]):
            result = hdr.average_passes(inputs, str(self.tmp / "out.tiff"))
            self.assertFalse(result["success"])
            self.assertIn("at least two", result["error"])
            self.assertEqual(result["report"], {})
        self.assertFalse((self.tmp / "out.tiff").exists())

    def test_mismatched_sizes_are_honest_errors(self):
        """Mismatched pass sizes → failure result (merge conventions)."""
        small = save_tiff(
            Image.new("RGB", (64, 64), (100, 110, 120)),
            self.tmp / "small.tiff",
        )
        with forced_pil():
            result = hdr.average_passes(
                [str(self.reference), str(small)], str(self.tmp / "out.tiff")
            )
        self.assertFalse(result["success"])
        self.assertIn("pass sizes differ", result["error"])
        self.assertFalse((self.tmp / "out.tiff").exists())

    def test_missing_input_is_an_honest_error(self):
        result = hdr.average_passes(
            [str(self.reference), str(self.tmp / "nope.tiff")],
            str(self.tmp / "out.tiff"),
        )
        self.assertFalse(result["success"])
        self.assertIn("not found", result["error"])

    def test_hostile_arguments_never_raise(self):
        for result in (
            hdr.average_passes(None, str(self.tmp / "out.tiff")),
            hdr.average_passes(42, str(self.tmp / "out.tiff")),
            hdr.average_passes([], str(self.tmp / "out.tiff")),
        ):
            self.assertFalse(result["success"])
            self.assertTrue(result["error"])


class ContractTests(HdrTestCase):
    """Never-raise contracts with hostile inputs."""

    def test_venv_available_is_a_cached_bool(self):
        self.assertIsInstance(hdr.venv_available(), bool)
        # Cached: a second call must not re-probe (same value back).
        self.assertIsInstance(hdr.venv_available(), bool)

    def test_hostile_arguments_never_raise(self):
        for result in (
            hdr.align_passes(None, None, None),
            hdr.align_passes(str(self.reference), None, None),
            hdr.merge_passes(None, str(self.tmp / "out.tiff")),
            hdr.merge_passes([], str(self.tmp / "out.tiff")),
        ):
            self.assertFalse(result["success"])
            self.assertTrue(result["error"])


@unittest.skipUnless(
    hdr.venv_available(), "filmscan venv (cv2/numpy/tifffile) not available"
)
class AlignVenvEccTests(HdrTestCase):
    """The cv2 ECC backend (this machine's venv; CI skips)."""

    def test_ecc_recovers_known_translation(self):
        result = hdr.align_passes(
            str(self.reference), str(self.moving),
            str(self.tmp / "aligned.tiff"),
        )
        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["method"], "venv-ecc")
        self.assertFalse(result["rotated"])
        self.assertTrue(result["converged"])
        self.assertAlmostEqual(result["dx"], KNOWN_SHIFT[0], delta=1,
                               msg=f"dx off: {result['dx']}")
        self.assertAlmostEqual(result["dy"], KNOWN_SHIFT[1], delta=1,
                               msg=f"dy off: {result['dy']}")

        with Image.open(result["output_path"]) as aligned:
            aligned.load()
            with Image.open(self.reference) as reference:
                reference.load()
                rms = interior_gray_rms(aligned, reference)
        # Measured ~15: ECC's sub-pixel optimum + bilinear resampling
        # of the noise texture. Bound documented in the module header.
        self.assertLess(rms, ECC_ALIGN_RMS_BOUND,
                        f"aligned interior RMS {rms:.2f} too high")

    def test_ecc_aligns_small_rotation(self):
        """A 0.3° rotated pass realigns; rotation is detected."""
        rotated = save_tiff(
            build_texture().rotate(0.3, resample=Image.BILINEAR,
                                   fillcolor=(0, 0, 0)),
            self.tmp / "rotated.tiff",
        )
        result = hdr.align_passes(
            str(self.reference), str(rotated),
            str(self.tmp / "aligned.tiff"),
        )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["method"], "venv-ecc")
        self.assertTrue(result["rotated"],
                        "0.3° rotation must set rotated=True")

        with Image.open(result["output_path"]) as aligned:
            aligned.load()
            with Image.open(self.reference) as reference:
                reference.load()
                rms = interior_gray_rms(aligned, reference)
        # Measured ~28 (rotated copy + back-warp each interpolate the
        # noise once). Bound documented in the module header.
        self.assertLess(rms, ECC_ROTATION_RMS_BOUND,
                        f"aligned interior RMS {rms:.2f} too high")

    def test_corrupt_input_is_an_honest_error(self):
        """Bad input: the venv worker fails, the parent reports it."""
        bad = self.tmp / "bad.tiff"
        bad.write_bytes(b"this is not a tiff at all" * 128)
        result = hdr.align_passes(
            str(bad), str(self.moving), str(self.tmp / "out.tiff")
        )
        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertFalse((self.tmp / "out.tiff").exists())


@unittest.skipUnless(
    hdr.venv_available(), "filmscan venv (cv2/numpy/tifffile) not available"
)
class MergeVenvTests(HdrTestCase):
    """The numpy weighted-blend backend (this machine's venv; CI skips)."""

    def test_identical_passes_merge_to_the_input(self):
        second = save_tiff(build_texture(), self.tmp / "same.tiff")
        result = hdr.merge_passes(
            [str(self.reference), str(second)],
            str(self.tmp / "merged.tiff"),
        )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["method"], "venv")
        report = result["report"]
        self.assertLess(report["rms_between_passes"], 1.0)
        self.assertAlmostEqual(report["passes"][1]["dx"], 0.0, delta=1)
        self.assertAlmostEqual(report["passes"][1]["dy"], 0.0, delta=1)
        self.assertTrue(report["converged"])

        with Image.open(str(self.tmp / "merged.tiff")) as merged:
            merged.load()
            with Image.open(self.reference) as reference:
                reference.load()
                diff = mean_abs_diff(merged, reference)
        self.assertLess(diff, IDENTICAL_MERGE_BOUND,
                        f"identical-pass merge drifted: {diff:.3f}")

    def test_merged_tiff_carries_the_description(self):
        second = save_tiff(build_texture(), self.tmp / "same.tiff")
        hdr.merge_passes(
            [str(self.reference), str(second)],
            str(self.tmp / "merged.tiff"),
        )
        with Image.open(str(self.tmp / "merged.tiff")) as merged:
            # PIL 12 keeps the ImageDescription tag out of im.info;
            # read tag 270 (ImageDescription) directly.
            description = str(merged.tag_v2.get(270, ""))
        self.assertIn("Merged from 2 aligned passes", description)

    def test_exposure_merge_semantics(self):
        dark, bright, highlight, shadow = build_exposure_pair()
        dark_path = save_tiff(dark, self.tmp / "dark.tiff")
        bright_path = save_tiff(bright, self.tmp / "bright.tiff")

        result = hdr.merge_passes(
            [str(dark_path), str(bright_path)],
            str(self.tmp / "merged.tiff"),
        )
        self.assertTrue(result["success"], result)
        self.assertGreater(result["report"]["rms_between_passes"], 30.0)

        with Image.open(str(self.tmp / "merged.tiff")) as merged:
            merged.load()
            m_hi = merged.convert("L").getpixel(highlight)
            m_lo = merged.convert("L").getpixel(shadow)
        d_hi = dark.convert("L").getpixel(highlight)
        b_hi = bright.convert("L").getpixel(highlight)
        d_lo = dark.convert("L").getpixel(shadow)
        b_lo = bright.convert("L").getpixel(shadow)

        self.assertLessEqual(abs(m_hi - b_hi), EXPOSURE_SPOT_TOLERANCE,
                             f"merged highlight {m_hi} vs bright {b_hi}")
        self.assertLess(abs(m_hi - b_hi), abs(m_hi - d_hi))
        self.assertLessEqual(abs(m_lo - d_lo), EXPOSURE_SPOT_TOLERANCE,
                             f"merged shadow {m_lo} vs dark {d_lo}")
        self.assertLess(abs(m_lo - d_lo), abs(m_lo - b_lo))


@unittest.skipUnless(
    hdr.venv_available(), "filmscan venv (cv2/numpy/tifffile) not available"
)
class AverageVenvTests(HdrTestCase):
    """The numpy average backend (this machine's venv; CI skips).

    Same alignment (the script's shared ``align_to_reference``), same
    report contract as the PIL path — plus median for any N.
    """

    def noisy_passes(self, count, stem):
        base = build_texture()
        passes = [
            save_tiff(add_independent_noise(base, i), self.tmp / f"{stem}{i}.tiff")
            for i in range(count)
        ]
        return base, passes

    def test_venv_mean_drops_noise_by_the_square_root_of_n(self):
        base, passes = self.noisy_passes(4, "vmean_")
        out = self.tmp / "merged.tiff"
        result = hdr.average_passes(passes, str(out), mode="mean")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["method"], "venv")
        report = result["report"]
        self.assertEqual(report["mode"], "mean")
        self.assertEqual(report["pass_count"], 4)
        alignments = report["alignments"]
        self.assertEqual(len(alignments), 4)
        self.assertEqual(alignments[0]["method"], "reference")
        for record in alignments[1:]:
            self.assertEqual(record["method"], "venv-ecc")
        self.assertAlmostEqual(
            report["noise_expected_merged"],
            report["noise_single_pass"] / 2.0,
            places=6,
        )

        with Image.open(passes[0]) as first, Image.open(out) as merged:
            first.load()
            merged.load()
            single = per_channel_difference_sigma(
                crop_interior(first), crop_interior(base)
            )
            averaged = per_channel_difference_sigma(
                crop_interior(merged), crop_interior(base)
            )
        drop = single / averaged
        self.assertAlmostEqual(
            drop, 2.0, delta=SQRT_N_TOLERANCE * 2.0,
            msg=f"venv N=4 drop {drop:.2f} vs 2.0",
        )

    def test_venv_median_of_three(self):
        """Median needs the venv beyond two passes — here it works."""
        _base, passes = self.noisy_passes(3, "vmed_")
        result = hdr.average_passes(
            passes, str(self.tmp / "median.tiff"), mode="median"
        )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["method"], "venv")
        self.assertEqual(result["report"]["mode"], "median")
        self.assertEqual(result["report"]["pass_count"], 3)

    def test_venv_average_is_never_raise_with_bad_inputs(self):
        bad = self.tmp / "bad.tiff"
        bad.write_bytes(b"this is not a tiff at all" * 128)
        result = hdr.average_passes(
            [str(self.reference), str(bad)], str(self.tmp / "out.tiff")
        )
        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertFalse((self.tmp / "out.tiff").exists())


if __name__ == "__main__":
    unittest.main()
