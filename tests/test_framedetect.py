"""Issues #5, #53 and #214 — multi-frame strip auto-detection.

Two layers (mirrors tests/test_shortcuts.py), plus the frame naming
of issue #214:

1. ``FrameDetectTests`` — headless checks of
   ``studio.framedetect``. The acceptance criterion is automated
   with SYNTHETIC PIL-drawn scans (deterministic
   ``random.Random(42)`` noise): a six-frame strip must split into
   exactly six frames on the right axis, and (issue #53, detection
   v2) two strips of stacked photos must yield one box per PHOTO, a
   blank strip beside a real one must contribute zero photos, and a
   degenerate sliver must be rejected. Extraction must crop a frame
   out without touching the original scan's bytes (SHA-256 compared
   before/after — a hard project constraint). No GTK, so these run
   under both the system python3 and the filmscan venv's pytest.

2. ``FramesGuiWiringTests`` — automates the issue's acceptance
   criteria against the real widget tree. The window is built
   WITHOUT an application (as in test_settings/test_shortcuts), so
   actions are activated directly. Adapter discovery is stubbed with
   fakes and the scan page's acquire layer is stubbed too — the
   batch test pumps the GTK main loop, which would otherwise run
   the idle-queued scanner probe. No real converter tool and no
   scanner is ever touched by any test here.

Issue #214: ``ClaimFramePathTests`` checks ``claim_frame_path``
headlessly (each frame's file carries its own number and never
overwrites an earlier one), and ``FramesGuiWiringTests`` converts
frames 1–3, then frame 3 alone, and converts with frame 1 unticked.

Issues: https://github.com/NRC2021/densilume/issues/5
        https://github.com/NRC2021/densilume/issues/53
        https://github.com/NRC2021/densilume/issues/214

Run from the repo root:

    python3 -m unittest tests.test_framedetect -v      # this module
    python3 -m unittest discover -s tests -v           # the full suite

or with the pre-existing venv's pytest:

    /home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
"""

import hashlib
import os
import random
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-frames-tests-", dir=_SCRATCH_BASE)
    ).resolve()


# --- synthetic strip geometry (original-scale pixels) -------------------
STRIP_LONG = 1200          # axis carrying the frames
STRIP_SHORT = 300          # cross axis
FRAME_COUNT = 6
FRAME_SPAN = 150           # frame window along the strip axis
GAP_SPAN = 50              # uniform grey gap between frames
MARGIN = 25                # grey end margin on each side
GAP_COLOUR = (128, 128, 128)
CENTER_TOLERANCE = 30      # acceptance: box centre within window ± 30 px


def build_strip(path, horizontal=True) -> Path:
    """Write a deterministic synthetic 6-frame strip scan.

    Horizontal: 1200×300 canvas — six 150-px-wide frames of
    pseudo-random noise (one shared ``random.Random(42)``, per-frame
    base colour so the frames differ), separated by 50-px uniform
    grey (128) gaps with 25-px end margins. Vertical: the same
    construction rotated (300×1200, frames stacked along y).
    """
    size = (STRIP_LONG, STRIP_SHORT) if horizontal else (STRIP_SHORT, STRIP_LONG)
    im = Image.new("RGB", size, GAP_COLOUR)
    rng = random.Random(42)
    for index in range(FRAME_COUNT):
        start = MARGIN + index * (FRAME_SPAN + GAP_SPAN)
        base = (30 + 30 * index, 60 + 20 * index, 90 + 10 * index)
        if horizontal:
            frame_size = (FRAME_SPAN, STRIP_SHORT)
            offset = (start, 0)
        else:
            frame_size = (STRIP_SHORT, FRAME_SPAN)
            offset = (0, start)
        pixels = [
            tuple(
                max(0, min(255, base[channel] + rng.randrange(64) - 32))
                for channel in range(3)
            )
            for _ in range(frame_size[0] * frame_size[1])
        ]
        frame = Image.new("RGB", frame_size)
        frame.putdata(pixels)
        im.paste(frame, offset)
    im.save(path, format="TIFF")
    return path


def frame_window(index):
    """The expected [start, end) window of frame ``index``."""
    start = MARGIN + index * (FRAME_SPAN + GAP_SPAN)
    return start, start + FRAME_SPAN


# --- detection v2 synthetic geometry (issue #53) ------------------------
GRID_STRIP_W = 150       # photo width = strip width
GRID_PHOTO_H = 120
GRID_GAP = 2             # inter-photo and inter-strip gaps (~2 px)
BLANK_WIDTH, BLANK_HEIGHT = 1000, 320
BLANK_PHOTO_H, BLANK_PHOTO_GAP = 100, 10
BLANK_REAL_X = (20, 220)     # the real strip's x extent
BLANK_BLANK_X = (240, 940)   # the blank strip's x extent


def _noise_pixels(rng, size, base):
    return [
        tuple(max(0, min(255, base[c] + rng.randrange(64) - 32)) for c in range(3))
        for _ in range(size[0] * size[1])
    ]


def build_grid_strips(path) -> Path:
    """Two vertical strips of 3+3 stacked photos with ~2 px gaps.

    Detection v2 must return six photo boxes (not two strip boxes):
    expected photo centres are (75, 60), (227, 60), (75, 182),
    (227, 182), (75, 304), (227, 304) — one per photo, and the strip
    bands on the chosen orientation number two.
    """
    width = GRID_STRIP_W * 2 + GRID_GAP
    height = GRID_PHOTO_H * 3 + GRID_GAP * 2
    im = Image.new("RGB", (width, height), GAP_COLOUR)
    rng = random.Random(42)
    for col in range(2):
        for row in range(3):
            base = (40 + 30 * (col * 3 + row), 80, 120)
            frame = Image.new("RGB", (GRID_STRIP_W, GRID_PHOTO_H))
            frame.putdata(_noise_pixels(rng, (GRID_STRIP_W, GRID_PHOTO_H), base))
            im.paste(frame, (col * (GRID_STRIP_W + GRID_GAP), row * (GRID_PHOTO_H + GRID_GAP)))
    im.save(path, format="TIFF")
    return Path(path)


def build_blank_beside_real(path) -> Path:
    """A real strip of 3 stacked photos beside a blank strip.

    The blank strip mimics unexposed film: every fourth column
    carries very faint noise (stddev ~2 against the real strip's
    ~18) in the photo rows only. It forms a strip band whose mean
    line stddev stays below ``0.15 x`` the global mean, so detection
    must return zero photos from it — the owner's "one of them's not
    even there".
    """
    im = Image.new("RGB", (BLANK_WIDTH, BLANK_HEIGHT), GAP_COLOUR)
    rng = random.Random(42)
    for row in range(3):
        y0 = row * (BLANK_PHOTO_H + BLANK_PHOTO_GAP)
        frame = Image.new("RGB", (BLANK_REAL_X[1] - BLANK_REAL_X[0], BLANK_PHOTO_H))
        frame.putdata(_noise_pixels(rng, frame.size, (80, 80, 120)))
        im.paste(frame, (BLANK_REAL_X[0], y0))
    blank = im.crop((BLANK_BLANK_X[0], 0, BLANK_BLANK_X[1], BLANK_HEIGHT))
    px = blank.load()
    for x in range(blank.width):
        if x % 4 == 0:
            for row in range(3):
                y0 = row * (BLANK_PHOTO_H + BLANK_PHOTO_GAP)
                for y in range(y0, y0 + BLANK_PHOTO_H):
                    v = 128 + rng.randrange(7) - 3
                    px[x, y] = (v, v, v)
    im.paste(blank, (BLANK_BLANK_X[0], 0))
    im.save(path, format="TIFF")
    return Path(path)


def build_sliver_only(path) -> Path:
    """A ~0 x 30 px degenerate sliver in an otherwise flat scan.

    Mirrors the 0.0 x 2.2 mm sliver v1 produced on the owner's
    2026-11-29 preview; detection must return no box at all.
    """
    im = Image.new("RGB", (200, 30), GAP_COLOUR)
    rng = random.Random(42)
    sliver = Image.new("RGB", (2, 30))
    sliver.putdata(_noise_pixels(rng, sliver.size, (80, 80, 120)))
    im.paste(sliver, (50, 0))
    im.save(path, format="TIFF")
    return Path(path)


def build_marginal_pair(path) -> Path:
    """Two photos separated by a 2 px gap — marginal for detection.

    At sensitivity 100 the tiny gap splits the scan into two photos;
    at sensitivity 0 the gap floor swallows it and one box remains.
    """
    im = Image.new("RGB", (400, 200), GAP_COLOUR)
    rng = random.Random(42)
    for index, x0 in enumerate((0, 152)):
        frame = Image.new("RGB", (150, 200))
        frame.putdata(_noise_pixels(rng, frame.size, (40 + 60 * index, 80, 120)))
        im.paste(frame, (x0, 0))
    im.save(path, format="TIFF")
    return Path(path)


def build_small_and_large(path) -> Path:
    """One real photo (30.5 mm at 50 dpi) and one sub-10 mm sliver.

    With ``dpi=(50, 50)`` the 10 mm frame floor rejects the 5.1 mm
    sliver; without dpi the default ratio floor keeps both.
    """
    im = Image.new("RGB", (200, 100), GAP_COLOUR)
    rng = random.Random(42)
    for x0, span in ((0, 60), (66, 10)):
        frame = Image.new("RGB", (span, 100))
        frame.putdata(_noise_pixels(rng, frame.size, (80, 80, 120)))
        im.paste(frame, (x0, 0))
    im.save(path, format="TIFF")
    return Path(path)


# --- detection v3 synthetic geometry (issue #63) ------------------------
V3_WIDTH, V3_HEIGHT = 600, 1400
V3_PLATEN = (250, 250, 250)
V3_RAIL = (8, 8, 8)
V3_CANVAS = (185, 185, 165)
V3_MATTE = (70, 66, 58)
V3_TEXT = (30, 30, 30)
V3_ROPE = (150, 60, 60)
V3_FILM_X = (140, 420)
V3_FILM_Y = (150, 1330)
V3_RAIL_X = ((100, 140), (420, 460))
V3_LABEL_X = (20, 90)
# Four photos: real base gap between 1-2, cut-adjacent 2-3 and 3-4.
V3_PHOTO_SPANS = ((200, 470), (490, 760), (760, 1030), (1030, 1300))
V3_CANVAS_H = 60
V3_MATTE_H = 30


def build_v3_realistic_strip(path) -> Path:
    """One 35mm strip on a TPU platen — the owner's 2026-11-30 scan shape.

    White platen with black holder-mask rails and printed holder
    labels in the left slot; a film strip carrying four photos, each
    a flat light canvas top crossed by one thin diagonal rope line, a
    noisy subject, and a flat dark matte bottom; film edge markings
    (dark speckles) at the strip's margins. Photos 1-2 are separated
    by a real base gap; photos 2-3 and 3-4 are cut-adjacent (no gap).
    Detection v3 must return exactly one box per photo — canvases
    included — and nothing for the holder labels.
    """
    im = Image.new("RGB", (V3_WIDTH, V3_HEIGHT), V3_PLATEN)
    rng = random.Random(42)

    # Holder-mask rails.
    for x0, x1 in V3_RAIL_X:
        im.paste(Image.new("RGB", (x1 - x0, V3_HEIGHT), V3_RAIL), (x0, 0))

    # Printed holder labels: dark textured bars in the left slot.
    label = Image.new(
        "RGB", (V3_LABEL_X[1] - V3_LABEL_X[0], V3_HEIGHT), V3_PLATEN
    )
    lp = label.load()
    for y in range(150, 1300):
        for x in range(label.width):
            if rng.randrange(4) == 0:
                lp[x, y] = V3_TEXT
    im.paste(label, (V3_LABEL_X[0], 0))

    # Film base plus edge-marking speckles at the strip margins. The
    # film stops at its physical extent; above and below is platen.
    film_h = V3_FILM_Y[1] - V3_FILM_Y[0]
    film = Image.new("RGB", (V3_FILM_X[1] - V3_FILM_X[0], film_h), V3_CANVAS)
    fp = film.load()
    for y in range(film_h):
        for x in list(range(0, 26)) + list(range(film.width - 26, film.width)):
            if rng.randrange(6) == 0:
                fp[x, y] = V3_TEXT
    im.paste(film, (V3_FILM_X[0], V3_FILM_Y[0]))

    for index, (y0, y1) in enumerate(V3_PHOTO_SPANS):
        subject_size = (260, y1 - V3_MATTE_H - (y0 + V3_CANVAS_H))
        subject = Image.new("RGB", subject_size)
        subject.putdata(
            _noise_pixels(rng, subject_size, (60 + 40 * index, 80, 120))
        )
        im.paste(subject, (150, y0 + V3_CANVAS_H))
        im.paste(
            Image.new("RGB", (260, V3_MATTE_H), V3_MATTE), (150, y1 - V3_MATTE_H)
        )
        # One thin diagonal rope line across the canvas: flatness
        # analysis must not be fooled into calling the canvas busy.
        for y in range(y0, y0 + V3_CANVAS_H):
            rx = 180 + (y - y0) * 2
            if 150 <= rx < 410:
                im.putpixel((rx, y), V3_ROPE)
                im.putpixel((rx + 1, y), V3_ROPE)

    im.save(path, format="TIFF")
    return Path(path)


def write_truncated_tiff(path) -> Path:
    """A real TIFF with its pixel data cut in half."""
    source = Path(path).with_name("complete.tiff")
    Image.new("RGB", (200, 200), (90, 100, 110)).save(source, format="TIFF")
    data = source.read_bytes()
    Path(path).write_bytes(data[: len(data) // 2])
    return Path(path)


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FrameDetectTests(unittest.TestCase):
    """Headless detection/extraction — no GTK, no scanner, no tools."""

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_detect_six_frame_horizontal_strip(self):
        """Acceptance: a full-platen 6-frame strip splits into 6 frames."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        result = detect_frames(str(strip))

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 6)
        self.assertEqual(len(result["frames"]), 6)
        self.assertEqual(result["axis"], "horizontal")
        self.assertEqual(result["width"], STRIP_LONG)
        self.assertEqual(result["height"], STRIP_SHORT)

        for index, box in enumerate(result["frames"]):
            start, end = frame_window(index)
            center = (box["x0"] + box["x1"]) / 2
            self.assertGreaterEqual(
                center, start - CENTER_TOLERANCE,
                f"frame {index} centre {center:.0f} left of its window",
            )
            self.assertLessEqual(
                center, end + CENTER_TOLERANCE,
                f"frame {index} centre {center:.0f} right of its window",
            )
            # Inside the image bounds and non-degenerate.
            self.assertGreaterEqual(box["x0"], 0)
            self.assertLessEqual(box["x1"], result["width"])
            self.assertGreaterEqual(box["y0"], 0)
            self.assertLessEqual(box["y1"], result["height"])
            self.assertGreater(box["x1"], box["x0"])
            self.assertGreater(box["y1"], box["y0"])

    def test_detect_six_frame_vertical_strip(self):
        """The rotated construction detects 6 frames on the vertical axis."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=False)
        result = detect_frames(str(strip))

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 6)
        self.assertEqual(result["axis"], "vertical")
        self.assertEqual(result["width"], STRIP_SHORT)
        self.assertEqual(result["height"], STRIP_LONG)

        for index, box in enumerate(result["frames"]):
            start, end = frame_window(index)
            center = (box["y0"] + box["y1"]) / 2
            self.assertGreaterEqual(center, start - CENTER_TOLERANCE)
            self.assertLessEqual(center, end + CENTER_TOLERANCE)
            self.assertGreaterEqual(box["y0"], 0)
            self.assertLessEqual(box["y1"], result["height"])

    def test_uniform_scan_reports_no_gaps(self):
        """A one-colour scan has no inter-frame gaps; say so honestly."""
        from studio.framedetect import detect_frames

        uniform = self.tmp / "uniform.tiff"
        Image.new("RGB", (800, 200), (77, 77, 77)).save(uniform, format="TIFF")
        result = detect_frames(str(uniform))

        self.assertIsNone(result["error"])
        self.assertEqual(result["frames"], [])
        self.assertEqual(result["count"], 0)
        self.assertIn("gap", (result.get("note") or "").lower())

    def test_extract_roundtrip_preserves_original(self):
        """Extracted frames open with PIL and the original never changes."""
        from studio.framedetect import detect_frames, extract_frame

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        before = _sha256(strip)
        result = detect_frames(str(strip))
        box = result["frames"][0]

        # A nested output path proves parent directories are created.
        out = self.tmp / "nested" / "dir" / "frame_00.tif"
        outcome = extract_frame(str(strip), box, str(out))

        self.assertTrue(outcome["success"], outcome)
        self.assertIsNone(outcome["error"])
        self.assertEqual(outcome["path"], str(out))
        self.assertTrue(out.exists())

        with Image.open(out) as im:
            width, height = im.size
            # ≈ the constructed frame window (150 × 300), ±40 per side.
            self.assertLessEqual(abs(width - FRAME_SPAN), 40)
            self.assertLessEqual(abs(height - STRIP_SHORT), 40)
            # The centre is frame content, not the uniform gap grey.
            centre = im.getpixel((width // 2, height // 2))
            self.assertNotEqual(tuple(centre), GAP_COLOUR)

        # Hard project constraint: original scans are never modified.
        self.assertEqual(_sha256(strip), before)

    def test_corrupt_input_is_honest(self):
        """Garbage input returns an error dict; nothing ever raises."""
        from studio.framedetect import detect_frames, extract_frame

        bad = self.tmp / "bad.tif"
        bad.write_bytes(b"this is not a tiff at all" * 8)

        result = detect_frames(str(bad))
        self.assertEqual(result["frames"], [])
        self.assertTrue(result["error"])
        self.assertIsNone(result["width"])
        self.assertIsNone(result["axis"])

        box = {"x0": 0, "y0": 0, "x1": 10, "y1": 10}
        outcome = extract_frame(str(bad), box, str(self.tmp / "x.tif"))
        self.assertFalse(outcome["success"])
        self.assertTrue(outcome["error"])

    def test_min_frame_ratio_option_flows_through(self):
        """A raised frame floor must change the outcome (options work)."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        default = detect_frames(str(strip))
        self.assertEqual(default["count"], 6)

        raised = detect_frames(str(strip), {"min_frame_ratio": 0.5})
        self.assertIsNone(raised["error"])
        self.assertGreaterEqual(raised["count"], 1)
        self.assertLess(raised["count"], 6)

    # --- detection v2 (issue #53) --------------------------------------

    def test_detects_photos_inside_two_strips(self):
        """v2: two vertical strips of 3+3 stacked photos -> 6 photo boxes.

        Acceptance for issue #53: v1 returned two whole-strip boxes
        here; v2 must return one box per PHOTO at the photo centres
        (within half a photo) and report two strip bands on the
        chosen orientation, axis "vertical" (strips run up-down).
        """
        from studio.framedetect import detect_frames

        grid = build_grid_strips(self.tmp / "grid.tiff")
        result = detect_frames(str(grid))

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 6)
        self.assertEqual(len(result["frames"]), 6)
        self.assertEqual(result["axis"], "vertical")
        self.assertEqual(result["strips"], 2)

        expected_centers = [
            (col * (GRID_STRIP_W + GRID_GAP) + GRID_STRIP_W / 2,
             row * (GRID_PHOTO_H + GRID_GAP) + GRID_PHOTO_H / 2)
            for row in range(3)
            for col in range(2)
        ]
        for ex, ey in expected_centers:
            near = [
                b for b in result["frames"]
                if abs((b["x0"] + b["x1"]) / 2 - ex) <= GRID_STRIP_W / 2
                and abs((b["y0"] + b["y1"]) / 2 - ey) <= GRID_PHOTO_H / 2
            ]
            self.assertTrue(near, f"no photo box near ({ex}, {ey})")
        # No box may cover more than roughly one photo.
        for box in result["frames"]:
            self.assertLess(box["x1"] - box["x0"], GRID_STRIP_W * 1.5)
            self.assertLess(box["y1"] - box["y0"], GRID_PHOTO_H * 1.5)

    def test_blank_strip_beside_real_one_yields_only_real_photos(self):
        """A blank/unexposed strip beside a real one contributes zero photos."""
        from studio.framedetect import detect_frames

        scan = build_blank_beside_real(self.tmp / "blank.tiff")
        result = detect_frames(str(scan))

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 3)
        self.assertEqual(len(result["frames"]), 3)
        for box in result["frames"]:
            center_x = (box["x0"] + box["x1"]) / 2
            self.assertLess(
                center_x, BLANK_BLANK_X[0],
                f"box centre {center_x:.0f} landed in the blank strip",
            )

    def test_sliver_band_yields_no_box(self):
        """A ~0 x 30 px sliver band is rejected outright (no sliver box)."""
        from studio.framedetect import detect_frames

        scan = build_sliver_only(self.tmp / "sliver.tiff")
        result = detect_frames(str(scan))

        self.assertIsNone(result["error"])
        self.assertEqual(result["frames"], [])
        self.assertEqual(result["count"], 0)
        self.assertIn("below", (result.get("note") or "").lower())

    def test_count_always_matches_frames_length(self):
        """count == len(frames) on every result, including errors."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        grid = build_grid_strips(self.tmp / "grid.tiff")
        uniform = self.tmp / "uniform.tiff"
        Image.new("RGB", (800, 200), (77, 77, 77)).save(uniform, format="TIFF")
        marginal = build_marginal_pair(self.tmp / "marginal.tiff")
        small = build_small_and_large(self.tmp / "small.tiff")
        truncated = write_truncated_tiff(self.tmp / "truncated.tiff")

        cases = [
            (strip, None),
            (grid, None),
            (uniform, None),
            (marginal, {"sensitivity": 0}),
            (marginal, {"sensitivity": 100}),
            (small, {"dpi": (50.0, 50.0)}),
            (truncated, None),
        ]
        for path, options in cases:
            result = detect_frames(str(path), options)
            self.assertEqual(
                result["count"], len(result["frames"]), f"{path.name} {options}"
            )

    def test_sensitivity_zero_versus_hundred_differ(self):
        """Sensitivity 0 vs 100 changes the outcome on a marginal scan."""
        from studio.framedetect import detect_frames

        marginal = build_marginal_pair(self.tmp / "marginal.tiff")
        conservative = detect_frames(str(marginal), {"sensitivity": 0})
        aggressive = detect_frames(str(marginal), {"sensitivity": 100})

        self.assertIsNone(conservative["error"])
        self.assertIsNone(aggressive["error"])
        self.assertEqual(aggressive["count"], 2)
        self.assertEqual(conservative["count"], 1)

    def test_dpi_mm_floors_reject_sub_10mm_boxes(self):
        """With dpi, the min_frame_mm floor rejects sub-10 mm boxes."""
        from studio.framedetect import detect_frames

        scan = build_small_and_large(self.tmp / "small.tiff")
        with_dpi = detect_frames(str(scan), {"dpi": (50.0, 50.0)})
        without_dpi = detect_frames(str(scan))

        self.assertIsNone(with_dpi["error"])
        self.assertEqual(with_dpi["count"], 1)
        floor_px = 10.0 * 50.0 / 25.4
        for box in with_dpi["frames"]:
            self.assertGreaterEqual(box["x1"] - box["x0"], floor_px)
            self.assertGreaterEqual(box["y1"] - box["y0"], floor_px)
        # Without dpi the ratio floor is laxer and both survive.
        self.assertEqual(without_dpi["count"], 2)

    # --- detection v3 (issue #63) --------------------------------------

    def test_realistic_strip_yields_one_box_per_photo(self):
        """v3 acceptance: the owner's strip shape -> four photo boxes.

        A 35mm strip of four photos on a TPU platen (holder-mask rails,
        printed holder labels, film edge markings) must split into
        exactly four boxes hugging the photos — canvases included, so
        no clipping — with one real base gap and two cut-adjacent
        boundaries handled. Nothing may land on the holder labels and
        no box may span a whole strip.
        """
        from studio.framedetect import detect_frames

        scan = build_v3_realistic_strip(self.tmp / "v3.tiff")
        result = detect_frames(str(scan), {"dpi": (400.0, 400.0)})

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 4)
        self.assertEqual(len(result["frames"]), 4)
        self.assertEqual(result["axis"], "vertical")

        expected = [(200, 470), (490, 760), (760, 1030), (1030, 1300)]
        for box, (y0, y1) in zip(result["frames"], expected):
            center = (box["y0"] + box["y1"]) / 2
            self.assertGreaterEqual(center, (y0 + y1) / 2 - 35)
            self.assertLessEqual(center, (y0 + y1) / 2 + 35)
            # The box covers its photo (canvas top included — the v2
            # bug clipped it) without reaching into the next photo.
            self.assertLessEqual(box["y0"], y0 + 15, "canvas top clipped")
            self.assertGreaterEqual(box["y1"], y1 - 10, "matte clipped")
            self.assertLessEqual(box["y1"], y1 + 45, "box crossed into next")
            # Nothing lands on the holder labels or the mask rails.
            self.assertGreaterEqual(box["x0"], 100)
            self.assertLessEqual(box["x1"], 470)

    def test_strip_sized_region_is_not_a_frame(self):
        """v3: a region larger than one frame is honestly rejected.

        Holder printing and whole unsplit strips come out as
        strip-sized regions; with dpi the maximum frame size rejects
        them (with a note) instead of handing over a giant box.
        """
        from studio.framedetect import detect_frames

        scan = self.tmp / "big.tiff"
        im = Image.new("RGB", (200, 600), (250, 250, 250))
        rng = random.Random(42)
        strip = Image.new("RGB", (80, 600))
        strip.putdata(_noise_pixels(rng, strip.size, (80, 80, 120)))
        im.paste(strip, (60, 0))
        im.save(scan, format="TIFF")

        # 80x600 px at 50 dpi = 20.3 x 76.2 mm: taller than the 67.5 mm
        # oversize ceiling, so it cannot be one photo.
        result = detect_frames(str(scan), {"dpi": (50.0, 50.0)})
        self.assertEqual(result["count"], 0)
        self.assertIn("maximum", (result.get("note") or "").lower())

    def test_legacy_options_still_accepted(self):
        """The v1 option keys keep working alongside v2."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        result = detect_frames(str(strip), {
            "min_gap_ratio": 0.02,
            "min_frame_ratio": 0.10,
            "flat_threshold": 0.30,
            "max_frames": 3,
        })

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["count"], len(result["frames"]))
        xs = [b["x0"] for b in result["frames"]]
        self.assertEqual(xs, sorted(xs))  # reading order restored

    def test_strips_key_reports_band_count(self):
        """strips == bands found on the chosen orientation."""
        from studio.framedetect import detect_frames

        grid = build_grid_strips(self.tmp / "grid.tiff")
        self.assertEqual(detect_frames(str(grid))["strips"], 2)

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        self.assertEqual(detect_frames(str(strip))["strips"], 1)

        uniform = self.tmp / "uniform.tiff"
        Image.new("RGB", (800, 200), (77, 77, 77)).save(uniform, format="TIFF")
        self.assertEqual(detect_frames(str(uniform))["strips"], 0)

    def test_truncated_file_returns_error_dict(self):
        """A truncated scan returns an error dict; nothing ever raises."""
        from studio.framedetect import detect_frames

        truncated = write_truncated_tiff(self.tmp / "truncated.tiff")
        result = detect_frames(str(truncated))

        self.assertTrue(result["error"])
        self.assertEqual(result["frames"], [])
        self.assertEqual(result["count"], 0)
        self.assertIsNone(result["width"])
        self.assertIsNone(result["axis"])


class ClaimFramePathTests(unittest.TestCase):
    """Issue #214: ``claim_frame_path`` names a frame by its own number.

    Headless — no GTK, no scanner, no tools. A name is taken when its
    ``.tif`` or its ``<stem>_converted`` folder exists (a dangling
    symlink included); the free name is claimed with an exclusive
    create, so an existing file's bytes are never touched.
    """

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_first_free_name_is_the_frame_number(self):
        """#214: an empty folder gives frame_03.tif for Frame 3, claimed empty."""
        from studio.framedetect import claim_frame_path

        path = claim_frame_path(str(self.tmp), 3)
        self.assertEqual(path, str(self.tmp / "frame_03.tif"))
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(os.path.getsize(path), 0)
        # Two digits minimum, the number itself past 99; a Path works too.
        self.assertEqual(
            claim_frame_path(self.tmp, 12), str(self.tmp / "frame_12.tif")
        )
        self.assertEqual(
            claim_frame_path(self.tmp, 120), str(self.tmp / "frame_120.tif")
        )

    def test_existing_crop_gets_the_next_copy_and_keeps_its_bytes(self):
        """#214: frame_03.tif exists, so frame_03-2.tif, then frame_03-3.tif."""
        from studio.framedetect import claim_frame_path

        earlier = self.tmp / "frame_03.tif"
        earlier.write_bytes(b"frame three, first run")

        self.assertEqual(
            claim_frame_path(self.tmp, 3), str(self.tmp / "frame_03-2.tif")
        )
        self.assertEqual(
            claim_frame_path(self.tmp, 3), str(self.tmp / "frame_03-3.tif")
        )
        self.assertEqual(earlier.read_bytes(), b"frame three, first run")
        # Another frame's number is not affected by frame 3's copies.
        self.assertEqual(
            claim_frame_path(self.tmp, 1), str(self.tmp / "frame_01.tif")
        )

    def test_results_folder_alone_takes_the_name(self):
        """#214: frame_03_converted/ without its crop still takes frame_03."""
        from studio.framedetect import claim_frame_path

        (self.tmp / "frame_03_converted" / "negpy").mkdir(parents=True)

        self.assertEqual(
            claim_frame_path(self.tmp, 3), str(self.tmp / "frame_03-2.tif")
        )
        self.assertFalse((self.tmp / "frame_03.tif").exists())

        # The same rule for a copy: frame_03-3's results take frame_03-3.
        (self.tmp / "frame_03-3_converted").mkdir()
        self.assertEqual(
            claim_frame_path(self.tmp, 3), str(self.tmp / "frame_03-4.tif")
        )

    def test_dangling_symlink_counts_as_taken(self):
        """#214: a broken link at a frame name is taken, and left as it is."""
        from studio.framedetect import claim_frame_path

        link = self.tmp / "frame_03.tif"
        os.symlink(self.tmp / "missing-target.tif", link)
        dangling_results = self.tmp / "frame_03-2_converted"
        os.symlink(self.tmp / "missing-folder", dangling_results)

        self.assertEqual(
            claim_frame_path(self.tmp, 3), str(self.tmp / "frame_03-3.tif")
        )
        self.assertTrue(link.is_symlink())
        self.assertFalse((self.tmp / "missing-target.tif").exists())
        self.assertFalse((self.tmp / "missing-folder").exists())

    def test_name_created_after_the_check_is_never_overwritten(self):
        """#214: a file that appears between the check and the claim is kept."""
        import studio.framedetect as framedetect

        raced = self.tmp / "frame_03.tif"
        raced.write_bytes(b"written by another run")
        real_lexists = os.path.lexists

        def blind_to_raced(path):
            # Simulate the race: the check misses the file just made.
            if os.fspath(path) == str(raced):
                return False
            return real_lexists(path)

        with mock.patch.object(framedetect.os.path, "lexists", blind_to_raced):
            path = framedetect.claim_frame_path(self.tmp, 3)

        self.assertEqual(path, str(self.tmp / "frame_03-2.tif"))
        self.assertEqual(raced.read_bytes(), b"written by another run")

    def test_bad_parameters_raise_value_error(self):
        """#214: pure-module rule — a bad number or folder is a ValueError."""
        from studio.framedetect import claim_frame_path

        for number in (0, -1, 1.0, "3", None, True):
            with self.subTest(number=number):
                with self.assertRaises(ValueError):
                    claim_frame_path(self.tmp, number)
        for folder in (None, "", 7):
            with self.subTest(folder=folder):
                with self.assertRaises(ValueError):
                    claim_frame_path(folder, 3)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_missing_folder_raises_os_error(self):
        """#214: the caller creates the folder; a missing one is an OSError."""
        from studio.framedetect import claim_frame_path

        with self.assertRaises(OSError):
            claim_frame_path(self.tmp / "absent", 3)
        self.assertFalse((self.tmp / "absent").exists())


class FramesGuiWiringTests(unittest.TestCase):
    """Frames group wiring, automated end to end (skips without a display).

    Mirrors test_shortcuts: the full window is built without an
    application, adapter discovery is stubbed with fakes, and
    window-scoped actions are activated directly. The scan page's
    acquire layer is ALSO stubbed: the batch test pumps the GTK main
    loop, which would otherwise dispatch the idle-queued device
    probe. No scanner, no real converter tool.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk, GLib
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk
        cls.GLib = GLib

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.path = self.tmp / "settings.json"

        # Five fake adapters, all "available" — never a real tool.
        fake_adapters = lambda: [
            SimpleNamespace(
                name=name,
                description=f"stub {name}",
                is_available=lambda: True,
            )
            for name in ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")
        ]
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module
        import studio.ui.scan_page as scan_module

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)

        # The batch test pumps the main loop, which dispatches the
        # scan page's idle-queued device probe; stub the acquire
        # layer so no test ever touches the scanner (hard constraint).
        for name, stub in (
            ("list_scanners", lambda: []),
        ):
            patcher = mock.patch.object(scan_module, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

        from studio.settings import Settings
        from studio.ui.window import StudioWindow

        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self, settings=None):
        """Build the full 7-page window against a settings instance."""
        settings = settings if settings is not None else self.Settings(path=self.path)
        # Issue #176: stub the startup probes, then let the loading
        # overlay close before the panes and shortcuts are used.
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        window = self.StudioWindow(settings=settings)
        self._windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def detect_frames_on(self, convert, horizontal=True):
        """Set the strip as input and run detection; returns the page."""
        strip = build_strip(self.tmp / "strip.tiff", horizontal=horizontal)
        convert.set_input_path(str(strip))
        convert._detect_row.activate()
        return convert

    def test_detect_populates_frame_rows(self):
        """Detection lists one row per frame, all checked, button ready."""
        window = self.make_window()
        convert = self.detect_frames_on(window._pages["convert"])

        self.assertEqual(len(convert._frames_rows), 6)
        for entry in convert._frames_rows:
            self.assertTrue(entry["check"].get_active())
        self.assertEqual(
            convert._frames_header_row.get_title(),
            "6 frames detected (horizontal strip)",
        )
        self.assertTrue(convert._frames_convert_button.get_sensitive())
        self.assertIn("6", convert._frames_counter.get_text())

        # Uncheck two: four frames still selected, button stays live.
        convert._frames_rows[0]["check"].set_active(False)
        convert._frames_rows[1]["check"].set_active(False)
        self.assertTrue(convert._frames_convert_button.get_sensitive())
        self.assertIn("4/6", convert._frames_counter.get_text())

        # Uncheck everything: the button must go insensitive.
        for entry in convert._frames_rows:
            entry["check"].set_active(False)
        self.assertFalse(convert._frames_convert_button.get_sensitive())
        self.assertIn("0/6", convert._frames_counter.get_text())

    def test_detect_without_input_shows_hint(self):
        """No input: the row asks for a scan instead of pretending."""
        window = self.make_window()
        convert = window._pages["convert"]

        convert._detect_row.activate()
        self.assertEqual(
            convert._detect_row.get_subtitle(), "Select an input scan first"
        )
        # The 5 s auto-restore is a one-shot GLib timeout; invoke the
        # restore directly so the test stays fast and deterministic.
        convert._restore_detect_subtitle(convert._detect_row)
        self.assertEqual(convert._detect_row.get_subtitle(), convert._DETECT_SUBTITLE)

    def test_batch_converts_selected_frames(self):
        """The frames button runs the nested batch to completion."""
        window = self.make_window()
        convert = self.detect_frames_on(window._pages["convert"])
        self.assertEqual(len(convert._frames_rows), 6)

        # Keep exactly one adapter so item count == checked frame count.
        for name in list(convert._adapter_rows)[1:]:
            convert._adapter_rows[name]["check"].set_active(False)

        # Uncheck two frames: 4 remain, so 4 conversions must run.
        convert._frames_rows[4]["check"].set_active(False)
        convert._frames_rows[5]["check"].set_active(False)

        def fake_result(adapter, input_path, out_dir, options=None):
            return SimpleNamespace(
                exit_code=0,
                outputs=[],
                warnings=[],
                image_stats={},
                duration_seconds=0.1,
                to_dict=lambda: {},
            )

        import studio.ui.convert_page as convert_module

        frames_dir = self.tmp / "strip_frames"
        rows_before = len(convert._result_rows)

        with mock.patch.object(
            convert_module, "run_with_recovery", side_effect=fake_result
        ):
            # emit("clicked") rather than GtkWidget.activate(): a plain
            # Gtk.Button has no activate action for the latter to run.
            convert._frames_convert_button.emit("clicked")
            self.assertTrue(convert._converting)
            self.assertFalse(convert._stop_requested)

            # Worker threads report via GLib.idle_add; pump the main
            # loop (non-blocking iterations, yielding when idle) until
            # the batch finalizes.
            context = self.GLib.MainContext.default()
            deadline = time.monotonic() + 10.0
            for _ in range(4000):
                if not convert._converting and convert._frame_batch is None:
                    break
                if time.monotonic() > deadline:
                    break
                if not context.iteration(False):
                    time.sleep(0.001)

        self.assertFalse(convert._converting)
        self.assertIsNone(convert._frame_batch)

        # One result row per completed item, titled frame · adapter.
        self.assertEqual(len(convert._result_rows) - rows_before, 4)
        self.assertEqual(convert._result_rows[-1].get_title(), "frame_04 · negpy")

        # Extracted frames live under <stem>_frames/, converted per
        # frame into <frame_stem>_converted/<adapter>.
        for position in range(1, 5):
            self.assertTrue((frames_dir / f"frame_{position:02d}.tif").exists())
        self.assertFalse((frames_dir / "frame_05.tif").exists())
        self.assertTrue((frames_dir / "frame_01_converted" / "negpy").is_dir())

        # The one sentence of issue #255: what finished, of how many.
        self.assertEqual(
            convert._progress_label.get_text(), "Done — 4 of 4 conversions finished"
        )
        self.assertFalse(convert._progress_bar.get_visible())
        self.assertFalse(convert._stop_requested)

    def test_escape_requests_stop(self):
        """Escape during a batch sets the existing stop flag (issue #8)."""
        window = self.make_window()
        convert = window._pages["convert"]

        convert._converting = True  # simulate a running batch
        window.activate_action("win.cancel", None)
        self.assertTrue(convert._stop_requested)

    # --- issue #214: frame files carry the frame's own number ---------

    def only_negpy(self, convert):
        """Keep one adapter, so each frame is one conversion."""
        for name in list(convert._adapter_rows)[1:]:
            convert._adapter_rows[name]["check"].set_active(False)

    def tick_only(self, convert, numbers):
        """Tick exactly the frames whose numbers are given."""
        for number, entry in enumerate(convert._frames_rows, start=1):
            entry["check"].set_active(number in numbers)

    def run_frames(self, convert, calls):
        """Click Convert Selected Frames with a stub converter; pump to the end.

        The stub records ``(input, out_dir)`` in ``calls`` and writes the
        SHA-256 of the frame it was given into ``out_dir/positive.txt``,
        so a result folder shows which frame's conversion it holds.
        Returns every text the progress label showed.
        """
        import studio.ui.convert_page as convert_module

        def fake_result(adapter, input_path, out_dir, options=None):
            calls.append((str(input_path), str(out_dir)))
            Path(out_dir, "positive.txt").write_text(_sha256(input_path))
            return SimpleNamespace(
                exit_code=0,
                outputs=[],
                warnings=[],
                image_stats={},
                duration_seconds=0.1,
                to_dict=lambda: {},
            )

        label = convert._progress_label
        shown = []
        real_set_text = label.set_text

        def record(text):
            shown.append(text)
            real_set_text(text)

        with mock.patch.object(
            convert_module, "run_with_recovery", side_effect=fake_result
        ), mock.patch.object(label, "set_text", record):
            convert._frames_convert_button.emit("clicked")
            context = self.GLib.MainContext.default()
            deadline = time.monotonic() + 10.0
            while convert._converting or convert._frame_batch is not None:
                if time.monotonic() > deadline:
                    break
                if not context.iteration(False):
                    time.sleep(0.001)

        self.assertFalse(convert._converting, "the frames batch never finished")
        self.assertIsNone(convert._frame_batch)
        return shown

    def test_reconverting_one_frame_never_overwrites_another(self):
        """#214: frames 1–3, then frame 3 alone, never touches frame 1.

        Each frame's file is named from its own number, so the second
        run writes a new file for frame 3 (``frame_03-2.tif``, because
        ``frame_03.tif`` is the first run's) and its row says frame 3.
        Before the fix it was saved as ``frame_01.tif`` over frame 1's
        crop, with its results in ``frame_01_converted/``.
        """
        window = self.make_window()
        convert = self.detect_frames_on(window._pages["convert"])
        self.assertEqual(len(convert._frames_rows), 6)
        self.only_negpy(convert)
        frames_dir = self.tmp / "strip_frames"

        first_calls = []
        self.tick_only(convert, {1, 2, 3})
        self.run_frames(convert, first_calls)

        names = ("frame_01", "frame_02", "frame_03")
        for stem in names:
            self.assertTrue((frames_dir / f"{stem}.tif").is_file(), stem)
        crops = {stem: _sha256(frames_dir / f"{stem}.tif") for stem in names}
        results = {
            stem: (frames_dir / f"{stem}_converted" / "negpy" / "positive.txt")
            .read_text()
            for stem in names
        }
        self.assertEqual(results["frame_01"], crops["frame_01"])

        second_calls = []
        rows_before = len(convert._result_rows)
        self.tick_only(convert, {3})
        shown = self.run_frames(convert, second_calls)

        # Every first-run crop and result is byte-identical.
        for stem in names:
            self.assertEqual(_sha256(frames_dir / f"{stem}.tif"), crops[stem], stem)
            self.assertEqual(
                (frames_dir / f"{stem}_converted" / "negpy" / "positive.txt")
                .read_text(),
                results[stem],
                stem,
            )

        # Frame 3 went to a new file, the same crop as the first run's.
        again = frames_dir / "frame_03-2.tif"
        self.assertTrue(again.is_file())
        self.assertEqual(_sha256(again), crops["frame_03"])
        self.assertEqual(len(second_calls), 1)
        frame_input, out_dir = second_calls[0]
        self.assertEqual(frame_input, str(again))
        self.assertEqual(
            Path(out_dir).parent, frames_dir / "frame_03-2_converted"
        )

        # The one new row names frame 3; the progress text counts one
        # frame and one conversion (issue #255's wording).
        self.assertEqual(len(convert._result_rows) - rows_before, 1)
        self.assertEqual(
            convert._result_rows[-1].get_title(), "frame_03-2 · negpy"
        )
        self.assertIn("0 of 1 frame extracted…", shown)
        self.assertIn("0 of 1 conversion finished…", shown)
        self.assertEqual(shown[-1], "Done — 1 of 1 conversion finished")
        self.assertEqual(
            sorted(p.name for p in frames_dir.glob("*.tif")),
            ["frame_01.tif", "frame_02.tif", "frame_03-2.tif", "frame_03.tif"],
        )

    def test_unticked_first_frame_keeps_frame_numbers(self):
        """#214: with frame 1 unticked, frames 2 and 3 are frame_02 and frame_03.

        Before the fix they were saved as ``frame_01`` and ``frame_02``.
        Each file holds its own frame's crop.
        """
        window = self.make_window()
        convert = self.detect_frames_on(window._pages["convert"])
        self.assertEqual(len(convert._frames_rows), 6)
        self.only_negpy(convert)
        frames_dir = self.tmp / "strip_frames"
        rows_before = len(convert._result_rows)

        calls = []
        self.tick_only(convert, {2, 3})
        shown = self.run_frames(convert, calls)

        self.assertEqual(
            sorted(p.name for p in frames_dir.glob("*.tif")),
            ["frame_02.tif", "frame_03.tif"],
        )
        with Image.open(self.tmp / "strip.tiff") as strip:
            for number in (2, 3):
                box = convert._frames_rows[number - 1]["box"]
                expected = strip.crop(
                    (box["x0"], box["y0"], box["x1"], box["y1"])
                ).tobytes()
                with Image.open(frames_dir / f"frame_{number:02d}.tif") as im:
                    self.assertEqual(im.tobytes(), expected, number)
                self.assertTrue(
                    (frames_dir / f"frame_{number:02d}_converted" / "negpy").is_dir()
                )
        self.assertEqual(
            [row.get_title() for row in convert._result_rows[rows_before:]],
            ["frame_02 · negpy", "frame_03 · negpy"],
        )
        self.assertIn("0 of 2 frames extracted…", shown)
        self.assertIn("1 of 2 frames extracted…", shown)
        self.assertIn("1 of 2 conversions finished…", shown)
        self.assertEqual(shown[-1], "Done — 2 of 2 conversions finished")

    def test_failed_extraction_leaves_no_empty_frame(self):
        """#214: a failed crop or claim leaves no frame file; the row names frame 3."""
        import studio.ui.convert_page as convert_module

        window = self.make_window()
        convert = self.detect_frames_on(window._pages["convert"])
        self.only_negpy(convert)
        self.tick_only(convert, {3})
        frames_dir = self.tmp / "strip_frames"

        failed = {"success": False, "error": "disk full", "path": None}
        with mock.patch.object(
            convert_module, "extract_frame", return_value=failed
        ):
            self.run_frames(convert, [])
        self.assertEqual(list(frames_dir.iterdir()), [])
        self.assertEqual(convert._result_rows[-1].get_title(), "frame_03 · extract")
        self.assertEqual(convert._result_rows[-1].get_subtitle(), "disk full")

        # The claim itself failing (no permission) is a row too, and
        # the pane is ready again rather than stuck converting.
        with mock.patch.object(
            convert_module,
            "claim_frame_path",
            side_effect=PermissionError("permission denied"),
        ):
            self.run_frames(convert, [])
        self.assertEqual(list(frames_dir.iterdir()), [])
        self.assertEqual(convert._result_rows[-1].get_title(), "frame_03 · extract")
        self.assertTrue(convert._frames_convert_button.get_sensitive())


if __name__ == "__main__":
    unittest.main()
