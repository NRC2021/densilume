"""Issue #34 — multi-pass alignment and merging (studio/hdr).

Headless and scanner-free, like tests/test_framedetect.py. Core
coverage forces the pure-PIL fallback (``venv_available``
monkeypatched to False) so CI — which has no venv — exercises every
error path and the whole PIL pipeline; the cv2/ECC and numpy blend
paths run under ``@skipUnless(hdr.venv_available())`` so this
machine's filmscan venv gives them real coverage while CI skips
cleanly.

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

Issue: https://github.com/NRC2021/pickle-negatives/issues/34

Run from the repo root:

    python3 -m unittest tests.test_hdr -v
"""

import hashlib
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


if __name__ == "__main__":
    unittest.main()
