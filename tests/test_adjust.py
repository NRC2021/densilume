"""Issue #52 — image adjustment engine (studio/adjust).

Headless and scanner-free, like tests/test_icc.py. Covers the Block A
contract: histogram bucket sums + Rec.601 integer luma, levels
endpoints and gamma direction, sharpening/grain on new images, top-hat
defect detection on synthetic specks (and [] on clean images),
software healing that reduces defect contrast, white-balance gain
neutralization, and the ValueError contract on every parameter.

Every image function is asserted to leave its input untouched: pixels
compared before/after, and a real TIFF on disk compared byte-for-byte
before/after — originals are sacred (AGENTS.md hard constraint).

Issue: https://github.com/NRC2021/densilume/issues/52

Run from the repo root:

    python3 -m unittest tests.test_adjust -v
"""

import os
import random
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw, ImageFilter

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.adjust as adjust

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-adjust-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def flat_rgb(size=(64, 48), color=(100, 100, 100)):
    return Image.new("RGB", size, color)


def flat_l(size=(64, 48), value=100):
    return Image.new("L", size, value)


def paint_speck(image, x, y, w, h, color):
    """Paint a solid rectangular speck (defect) into ``image``."""
    ImageDraw.Draw(image).rectangle([x, y, x + w - 1, y + h - 1], fill=color)


def texture_l(size=128):
    """Dense 2x2 mid-contrast speckle — texture that floods naive detection.

    Deterministic (issue #66 regression): every 4x4 cell carries a 2x2
    block at +100 over the background, so 25% of the pixels beat a
    contrast threshold of 64 while the median background stays flat.
    """
    img = Image.new("L", (size, size), 100)
    px = img.load()
    for y in range(0, size, 4):
        for x in range(0, size, 4):
            for dy in (0, 1):
                for dx in (0, 1):
                    px[x + dx, y + dy] = 200
    return img


class HistogramTests(unittest.TestCase):
    def test_bucket_sums_match_pixel_count(self):
        img = Image.new("RGB", (64, 48), (200, 100, 50))
        for x in range(64):
            for y in range(48):
                img.putpixel((x, y), ((x * 4) % 256, (y * 5) % 256, (x + y) % 256))
        hist = adjust.histogram(img)
        self.assertEqual(sorted(hist), ["blue", "green", "luma", "red"])
        for key in ("red", "green", "blue", "luma"):
            self.assertEqual(len(hist[key]), 256)
            self.assertEqual(sum(hist[key]), 64 * 48, key)

    def test_luma_uses_rec601_integer_weights(self):
        # (77*100 + 150*150 + 29*200) >> 8 = 36000 >> 8 = 140.
        img = flat_rgb((16, 16), (100, 150, 200))
        hist = adjust.histogram(img)
        self.assertEqual(hist["luma"][140], 256)
        self.assertEqual(hist["red"][100], 256)
        self.assertEqual(hist["green"][150], 256)
        self.assertEqual(hist["blue"][200], 256)

    def test_input_untouched(self):
        img = flat_rgb()
        before = img.tobytes()
        adjust.histogram(img)
        self.assertEqual(img.tobytes(), before)


class LevelsTests(unittest.TestCase):
    def test_identity_at_defaults(self):
        img = Image.new("L", (256, 1), 0)
        img.putdata(list(range(256)))
        out = adjust.levels(img)
        self.assertEqual(list(out.getdata()), list(range(256)))

    def test_endpoints_map_to_endpoints(self):
        img = Image.new("L", (8, 1), 0)
        img.putdata([0, 32, 100, 128, 160, 200, 255, 64])
        out = adjust.levels(img, black=32, mid=1.0, white=200)
        values = list(out.getdata())
        self.assertEqual(values[0], 0)    # 0 clamps under black
        self.assertEqual(values[1], 0)    # black maps to 0
        self.assertEqual(values[5], 255)  # white maps to 255
        self.assertEqual(values[6], 255)  # 255 clamps over white

    def test_mid_above_one_brightens_mid_gray(self):
        img = flat_rgb((8, 8), (128, 128, 128))
        out = adjust.levels(img, mid=2.0)
        r, g, b = out.getpixel((4, 4))
        self.assertEqual((r, g, b), (r, r, r))
        self.assertGreater(r, 128)
        self.assertAlmostEqual(r, 255 * (128 / 255) ** 0.5, delta=2)

    def test_mid_below_one_darkens_mid_gray(self):
        img = flat_rgb((8, 8), (128, 128, 128))
        out = adjust.levels(img, mid=0.5)
        r, _, _ = out.getpixel((4, 4))
        self.assertLess(r, 128)

    def test_returns_new_image_and_input_untouched(self):
        img = flat_rgb()
        before = img.tobytes()
        out = adjust.levels(img, black=10, mid=1.2, white=200)
        self.assertIsNot(out, img)
        self.assertEqual(img.tobytes(), before)

    def test_preserves_grayscale_mode(self):
        img = flat_l()
        out = adjust.levels(img, black=10, mid=2.0, white=200)
        self.assertEqual(out.mode, "L")

    def test_rejects_invalid_parameters(self):
        img = flat_rgb()
        for kwargs in (
            {"black": -1}, {"black": 256}, {"black": 10.5},
            {"white": 0}, {"white": 256},
            {"black": 10, "white": 10}, {"black": 20, "white": 10},
            {"mid": 0.05}, {"mid": 10.5}, {"mid": "1"},
        ):
            with self.assertRaises(ValueError, msg=kwargs):
                adjust.levels(img, **kwargs)


class UnsharpMaskTests(unittest.TestCase):
    def test_returns_new_image_and_input_untouched(self):
        img = flat_rgb()
        before = img.tobytes()
        out = adjust.unsharp_mask(img, radius=2.0, amount=1.5, threshold=3)
        self.assertIsNot(out, img)
        self.assertEqual(img.tobytes(), before)

    def test_sharpening_changes_edge_pixels(self):
        # A pure 0/255 edge would overshoot straight into the clamps,
        # so the step sits below the rails where sharpening is visible.
        img = Image.new("RGB", (32, 32), (64, 64, 64))
        ImageDraw.Draw(img).rectangle([16, 0, 31, 31], fill=(192, 192, 192))
        out = adjust.unsharp_mask(img, radius=2.0, amount=1.0, threshold=0)
        self.assertNotEqual(out.tobytes(), img.tobytes())

    def test_rejects_invalid_parameters(self):
        img = flat_rgb()
        for kwargs in (
            {"radius": 0.05}, {"radius": 101}, {"radius": -1},
            {"amount": -0.5}, {"amount": 11},
            {"threshold": -1}, {"threshold": 256}, {"threshold": 1.5},
        ):
            with self.assertRaises(ValueError, msg=kwargs):
                adjust.unsharp_mask(img, **kwargs)


class ReduceGrainTests(unittest.TestCase):
    def noisy(self):
        img = Image.new("L", (32, 32), 100)
        for x in range(32):
            for y in range(32):
                if (x * 7 + y * 13) % 5 == 0:
                    img.putpixel((x, y), 200 if (x + y) % 2 else 0)
        return img

    def test_strength_zero_is_plain_copy(self):
        img = flat_rgb()
        out = adjust.reduce_grain(img, 0)
        self.assertIsNot(out, img)
        self.assertEqual(out.mode, img.mode)
        self.assertEqual(out.tobytes(), img.tobytes())

    def test_strength_zero_returns_rgba_as_rgb_like_strength_one(self):
        """Issue #209: strength 0 returns the same mode as strength 1.

        An RGBA input used to come back RGBA at 0 and RGB at every
        other strength. At 0 the pixels are the input's, alpha dropped.
        """
        img = flat_rgb((16, 16), (100, 150, 200)).convert("RGBA")
        img.putpixel((3, 3), (10, 20, 30, 40))
        before = img.tobytes()
        out = adjust.reduce_grain(img, 0)
        self.assertIsNot(out, img)
        self.assertEqual(out.mode, adjust.reduce_grain(img, 1).mode)
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.tobytes(), img.convert("RGB").tobytes())
        self.assertEqual(img.mode, "RGBA")
        self.assertEqual(img.tobytes(), before)

    def test_returns_new_image_and_input_untouched(self):
        img = self.noisy()
        before = img.tobytes()
        out = adjust.reduce_grain(img, 3)
        self.assertIsNot(out, img)
        self.assertEqual(img.tobytes(), before)
        self.assertNotEqual(out.tobytes(), before)

    def test_even_strength_is_forced_odd(self):
        img = self.noisy()
        for strength in (2, 4, 6):
            out = adjust.reduce_grain(img, strength)
            self.assertEqual(out.size, img.size)

    def test_rejects_invalid_strength(self):
        img = flat_rgb()
        for bad in (-1, 8, 2.5, "3", None):
            with self.assertRaises(ValueError, msg=bad):
                adjust.reduce_grain(img, bad)


class DetectDefectsTests(unittest.TestCase):
    def speckled(self):
        img = flat_rgb((96, 96), (100, 100, 100))
        paint_speck(img, 10, 10, 5, 5, (255, 255, 255))   # dust
        paint_speck(img, 50, 40, 4, 4, (0, 0, 0))          # dark speck
        paint_speck(img, 80, 20, 3, 3, (255, 255, 255))    # dust
        return img

    def test_finds_injected_specks(self):
        boxes = adjust.detect_defects(self.speckled())
        self.assertEqual(len(boxes), 3)
        for box in boxes:
            self.assertIsInstance(box["x"], int)
            self.assertIsInstance(box["y"], int)
            self.assertGreaterEqual(box["w"], 1)
            self.assertGreaterEqual(box["h"], 1)
        for sx, sy, sw, sh in ((10, 10, 5, 5), (50, 40, 4, 4), (80, 20, 3, 3)):
            covering = [
                b for b in boxes
                if b["x"] <= sx and b["y"] <= sy
                and b["x"] + b["w"] >= sx + sw
                and b["y"] + b["h"] >= sy + sh
            ]
            self.assertTrue(covering, (sx, sy))

    def test_boxes_are_exact_largest_first(self):
        img = flat_rgb((96, 96), (100, 100, 100))
        paint_speck(img, 5, 5, 6, 6, (255, 255, 255))
        paint_speck(img, 40, 40, 4, 4, (255, 255, 255))
        paint_speck(img, 80, 80, 2, 2, (255, 255, 255))
        boxes = adjust.detect_defects(img)
        self.assertEqual(
            boxes,
            [
                {"x": 5, "y": 5, "w": 6, "h": 6},
                {"x": 40, "y": 40, "w": 4, "h": 4},
                {"x": 80, "y": 80, "w": 2, "h": 2},
            ],
        )

    def test_clean_images_have_no_defects(self):
        self.assertEqual(adjust.detect_defects(flat_rgb()), [])
        self.assertEqual(adjust.detect_defects(flat_l()), [])
        ramp = Image.new("L", (64, 64), 0)
        ramp.putdata([min(255, x * 4 + y) for y in range(64) for x in range(64)])
        self.assertEqual(adjust.detect_defects(ramp), [])

    def test_caps_at_500_boxes(self):
        img = flat_rgb((500, 750), (100, 100, 100))
        for row in range(30):
            for col in range(20):
                paint_speck(img, col * 25 + 2, row * 25 + 2, 3, 3, (255, 255, 255))
        boxes = adjust.detect_defects(img)
        self.assertEqual(len(boxes), 500)

    def test_rejects_invalid_sensitivity(self):
        img = flat_rgb()
        for bad in (-1, 101, "50", None):
            with self.assertRaises(ValueError, msg=bad):
                adjust.detect_defects(img, bad)

    def test_texture_flood_is_contained(self):
        img = texture_l()
        for sensitivity in (25, 50, 75, 100):
            boxes = adjust.detect_defects(img, sensitivity=sensitivity)
            total = sum(b["w"] * b["h"] for b in boxes)
            self.assertLessEqual(
                total, img.size[0] * img.size[1] * 0.05, sensitivity
            )
            for box in boxes:
                self.assertLessEqual(
                    box["w"] * box["h"],
                    img.size[0] * img.size[1] * adjust._DEFECT_MAX_BOX_FRACTION,
                )

    def test_speck_survives_texture_guard(self):
        img = texture_l()
        paint_speck(img, 20, 20, 3, 3, 255)
        self.assertEqual(
            adjust.detect_defects(img, sensitivity=75),
            [{"x": 20, "y": 20, "w": 3, "h": 3}],
        )

    def test_sensitivity_100_still_finds_specks(self):
        boxes = adjust.detect_defects(self.speckled(), sensitivity=100)
        self.assertEqual(len(boxes), 3)

    def test_sensitivity_zero_finds_nothing_on_white_speck_on_black(self):
        """Issue #209: sensitivity 0 finds nothing, even at full contrast.

        A pure-white speck on pure black (a hot pixel, a clipped film
        border) used to beat the 255 threshold at sensitivity 0.
        """
        for mode in ("RGB", "L"):
            with self.subTest(mode=mode):
                img = flat_rgb((64, 48), (0, 0, 0)).convert(mode)
                paint_speck(img, 20, 20, 2, 2, 255 if mode == "L" else (255, 255, 255))
                self.assertEqual(adjust.detect_defects(img, sensitivity=0), [])
                self.assertEqual(adjust._detect_defects_mask(img, 0), ([], None))
                # Any other sensitivity still finds the speck.
                self.assertEqual(
                    adjust.detect_defects(img, sensitivity=1),
                    [{"x": 20, "y": 20, "w": 2, "h": 2}],
                )

    def test_default_reaches_low_contrast_film_band(self):
        # Issue #68: film dust measured at 32..63 contrast levels must
        # be found at the DEFAULT sensitivity; below the band stays quiet.
        img = flat_l((64, 64), 100)
        paint_speck(img, 10, 10, 4, 4, 139)   # 39-level contrast
        paint_speck(img, 40, 40, 4, 4, 148)   # 48-level contrast
        paint_speck(img, 20, 45, 4, 4, 128)   # 28-level contrast
        covered = {
            (b["x"], b["y"]) for b in adjust.detect_defects(img)
        }
        self.assertIn((10, 10), covered)
        self.assertIn((40, 40), covered)
        self.assertNotIn((20, 45), covered)

    def test_no_box_is_a_large_structure_at_any_sensitivity(self):
        img = texture_l()
        paint_speck(img, 64, 64, 3, 3, 255)
        for sensitivity in (0, 25, 50, 75, 100):
            for box in adjust.detect_defects(img, sensitivity=sensitivity):
                self.assertLess(
                    box["w"] * box["h"],
                    img.size[0] * img.size[1] * adjust._DEFECT_MAX_BOX_FRACTION,
                    sensitivity,
                )

    def test_heal_touches_only_detected_pixels(self):
        # Issue #68 contract: repairs are pixel-scoped — every changed
        # pixel is a detected defect pixel, so flat blocks are impossible.
        img = flat_rgb((96, 96), (100, 100, 100))
        paint_speck(img, 20, 20, 6, 6, (255, 255, 255))
        paint_speck(img, 60, 30, 2, 40, (255, 255, 255))
        before = img.tobytes()
        healed = adjust.smart_heal(img)
        _boxes, mask = adjust._detect_defects_mask(img, 50)
        mp, hp, ip = mask.load(), healed.load(), img.load()
        for y in range(96):
            for x in range(96):
                if not mp[x, y]:
                    self.assertEqual(hp[x, y], ip[x, y], (x, y))
        self.assertEqual(img.tobytes(), before)

    def test_structure_interior_never_repainted(self):
        img = flat_rgb((96, 96), (100, 100, 100))
        paint_speck(img, 20, 20, 20, 20, (255, 255, 255))   # structure blob
        healed = adjust.smart_heal(img)
        self.assertEqual(healed.getpixel((30, 30)), (255, 255, 255))


class SmartHealTests(unittest.TestCase):
    def speckled(self):
        img = flat_rgb((64, 64), (100, 100, 100))
        paint_speck(img, 20, 20, 5, 5, (255, 255, 255))
        paint_speck(img, 40, 40, 4, 4, (0, 0, 0))
        return img

    def deviation(self, img, x, y, w, h):
        worst = 0
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                pixel = img.getpixel((xx, yy))
                if not isinstance(pixel, tuple):
                    pixel = (pixel,)
                for value in pixel:
                    worst = max(worst, abs(value - 100))
        return worst

    def test_reduces_defect_contrast(self):
        img = self.speckled()
        self.assertEqual(self.deviation(img, 20, 20, 5, 5), 155)
        self.assertEqual(self.deviation(img, 40, 40, 4, 4), 100)
        healed = adjust.smart_heal(img)
        self.assertLessEqual(self.deviation(healed, 20, 20, 5, 5), 2)
        self.assertLessEqual(self.deviation(healed, 40, 40, 4, 4), 2)

    def test_returns_new_image_and_input_untouched(self):
        img = self.speckled()
        before = img.tobytes()
        out = adjust.smart_heal(img)
        self.assertIsNot(out, img)
        self.assertEqual(img.tobytes(), before)

    def test_clean_image_is_plain_copy(self):
        img = flat_rgb()
        out = adjust.smart_heal(img)
        self.assertIsNot(out, img)
        self.assertEqual(out.tobytes(), img.tobytes())

    def test_sensitivity_zero_leaves_white_speck_on_black_unchanged(self):
        """Issue #209: smart heal at sensitivity 0 changes no pixel.

        The pure-white speck on pure black used to be repaired to black.
        """
        for mode in ("RGB", "L"):
            with self.subTest(mode=mode):
                img = flat_rgb((64, 48), (0, 0, 0)).convert(mode)
                paint_speck(img, 20, 20, 2, 2, 255 if mode == "L" else (255, 255, 255))
                before = img.tobytes()
                out = adjust.smart_heal(img, 0)
                self.assertIsNot(out, img)
                self.assertEqual(out.mode, mode)
                self.assertEqual(out.tobytes(), before)
                self.assertEqual(img.tobytes(), before)

    def test_heal_leaves_dense_texture_alone(self):
        img = texture_l()
        out = adjust.smart_heal(img)
        self.assertIsNot(out, img)
        self.assertEqual(out.tobytes(), img.tobytes())


def noise_image(mode, size, seed):
    """Seeded random noise in ``mode``: every pixel independent."""
    w, h = size
    data = random.Random(seed).randbytes(w * h * Image.getmodebands(mode))
    return Image.frombytes(mode, size, data)


def gentle_scene(size=(150, 300)):
    """A smooth gradient with a little noise and four small specks.

    The specks sit across and beside the 64-row strip edges, and stay
    under smart heal's inpainting thresholds (48 pixels, 12 boxes).
    """
    w, h = size
    noise = random.Random(298).randbytes(w * h * 3)
    data = bytearray(w * h * 3)
    for i in range(w * h):
        base = 60 + ((i % w) + (i // w)) // 4
        for c in range(3):
            data[3 * i + c] = base + noise[3 * i + c] % 9 - 4
    image = Image.frombytes("RGB", size, bytes(data))
    paint_speck(image, 20, 62, 3, 3, (255, 255, 255))   # across rows 63/64
    paint_speck(image, 80, 126, 2, 4, (255, 255, 255))  # across rows 127/128
    paint_speck(image, 40, 200, 3, 3, (0, 0, 0))
    paint_speck(image, 100, 64, 2, 2, (0, 0, 0))        # first row of a strip
    return image


class MedianInStripsTests(unittest.TestCase):
    """Issue #298 (#337 review): the median filter runs in row strips.

    Pillow holds Python's global lock for all of one ``MedianFilter``
    call, so one call on a full-size scan froze the window even from a
    worker thread (Smart Heal's background step, grain reduction). The
    strips must give exactly the whole image's bytes, and no single
    call may see more than one strip.
    """

    SIZES = (
        (1, 1), (1, 200), (200, 1), (5, 64), (37, 63), (37, 65),
        (37, 127), (37, 128), (37, 129), (53, 203), (4, 300),
    )

    def test_strips_give_the_whole_image_bytes(self):
        seed = 0
        for mode in ("L", "RGB"):
            for kernel in (3, 5, 7, 9):
                for size in self.SIZES:
                    seed += 1
                    with self.subTest(mode=mode, kernel=kernel, size=size):
                        image = noise_image(mode, size, seed)
                        image.info["dpi"] = (1600, 1600)
                        before = image.tobytes()
                        whole = image.filter(ImageFilter.MedianFilter(size=kernel))
                        strips = adjust._median_filter(image, kernel)
                        self.assertIsNot(strips, image)
                        self.assertEqual(strips.mode, whole.mode)
                        self.assertEqual(strips.size, whole.size)
                        self.assertEqual(strips.tobytes(), whole.tobytes())
                        self.assertEqual(strips.info, whole.info)
                        self.assertEqual(image.tobytes(), before)

    def test_smart_heal_and_grain_give_the_same_bytes_as_one_whole_image_call(self):
        image = gentle_scene()
        results = {}
        with mock.patch("studio.inpaint.heal", return_value=None):
            for label, rows in (("strips", adjust._MEDIAN_STRIP_ROWS), ("whole", 10**9)):
                with mock.patch.object(adjust, "_MEDIAN_STRIP_ROWS", rows):
                    results[label] = (
                        adjust.detect_defects(image, 50),
                        adjust.smart_heal(image, 50).tobytes(),
                        adjust.reduce_grain(image, 7).tobytes(),
                        adjust.reduce_grain(image.convert("L"), 3).tobytes(),
                    )
        self.assertEqual(len(results["whole"][0]), 4, "the scene's four specks")
        self.assertNotEqual(results["whole"][1], image.tobytes())
        self.assertEqual(results["strips"], results["whole"])

    def test_no_median_call_sees_more_than_one_strip(self):
        """A single long call, which froze the window, cannot come back."""
        image = gentle_scene()
        height = image.size[1]
        calls = []
        real_filter = ImageFilter.MedianFilter.filter

        def spy(median, core):
            calls.append((median.size, core.size[1]))
            return real_filter(median, core)

        with mock.patch("studio.inpaint.heal", return_value=None):
            with mock.patch.object(ImageFilter.MedianFilter, "filter", spy):
                adjust.smart_heal(image, 50)
                adjust.reduce_grain(image, 7)
        self.assertEqual({kernel for kernel, _ in calls}, {9, 7})
        tallest = max(rows for _, rows in calls)
        self.assertLess(
            tallest, height, f"one median-filter call saw all {height} rows"
        )
        for kernel, rows in calls:
            self.assertLessEqual(rows, adjust._MEDIAN_STRIP_ROWS + 2 * (kernel // 2))


class WhiteBalanceTests(unittest.TestCase):
    def test_gains_neutralize_known_cast(self):
        gains = adjust.white_balance_gains((200, 100, 50))
        self.assertAlmostEqual(gains[0], 124.2 / 200, places=3)
        self.assertAlmostEqual(gains[1], 124.2 / 100, places=3)
        self.assertAlmostEqual(gains[2], 124.2 / 50, places=3)
        img = flat_rgb((8, 8), (200, 100, 50))
        out = adjust.apply_white_balance(img, gains)
        r, g, b = out.getpixel((4, 4))
        self.assertLessEqual(max(r, g, b) - min(r, g, b), 1)
        self.assertAlmostEqual((r + g + b) / 3, 124.2, delta=1)

    def test_gains_reject_bad_samples(self):
        for bad in ((), [], (0, 0, 0), (1, 2), (1, 2, 3, 4), (1, 2, "x"), (-1, 1, 1), 5):
            with self.assertRaises(ValueError, msg=bad):
                adjust.white_balance_gains(bad)

    def test_apply_clamps(self):
        img = flat_rgb((8, 8), (200, 200, 200))
        out = adjust.apply_white_balance(img, (2.0, 2.0, 2.0))
        self.assertEqual(out.getpixel((4, 4)), (255, 255, 255))

    def test_apply_returns_new_image_input_untouched(self):
        img = flat_rgb()
        before = img.tobytes()
        out = adjust.apply_white_balance(img, (1.1, 1.0, 0.9))
        self.assertIsNot(out, img)
        self.assertEqual(img.tobytes(), before)

    def test_apply_rejects_bad_gains(self):
        img = flat_rgb()
        for bad in ((), (1, 2), (1, 2, 3, 4), (-1, 1, 1), (1, 2, None), "rgb"):
            with self.assertRaises(ValueError, msg=bad):
                adjust.apply_white_balance(img, bad)


class OriginalsNeverModifiedTests(unittest.TestCase):
    def operations(self):
        return [
            lambda im: adjust.histogram(im),
            lambda im: adjust.levels(im, 10, 1.2, 200),
            lambda im: adjust.unsharp_mask(im, 2.0, 1.5, 3),
            lambda im: adjust.reduce_grain(im, 3),
            lambda im: adjust.detect_defects(im),
            lambda im: adjust.smart_heal(im),
            lambda im: adjust.apply_white_balance(im, (1.1, 1.0, 0.9)),
        ]

    def test_every_function_leaves_input_pixels_untouched(self):
        for factory in (flat_rgb, flat_l):
            img = factory()
            before = img.tobytes()
            for op in self.operations():
                op(img)
                img.load()  # input object must still be usable
                self.assertEqual(img.tobytes(), before)

    def test_source_file_bytes_unchanged(self):
        scratch = make_scratch_dir()
        path = scratch / "scan.tiff"
        img = flat_rgb((32, 24), (120, 130, 140))
        paint_speck(img, 8, 8, 3, 3, (255, 255, 255))
        img.save(path, format="TIFF")
        before = path.read_bytes()
        handle = Image.open(path)
        try:
            for op in self.operations():
                op(handle)
            handle.load()  # input object must still be usable
        finally:
            handle.close()  # we close our own handle; modules never do
        self.assertEqual(path.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
