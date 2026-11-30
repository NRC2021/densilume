"""Issue #68 — content-aware repair via the filmscan venv (studio/inpaint).

Headless and scanner-free. The contract tests (fallback behavior,
argument validation, never-mutate) run everywhere; the venv
round-trip tests run only when the sanctioned filmscan venv can
import cv2 + numpy + tifffile (skipped on CI, which has no venv).

Run from the repo root:

    python3 -m unittest tests.test_inpaint -v
"""

import sys
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.inpaint as inpaint


def specked_rgb(size=(64, 64)):
    img = Image.new("RGB", size, (100, 100, 100))
    mask = Image.new("L", size, 0)
    draw = img.load()
    mpx = mask.load()
    for y in range(size[1]):
        draw[32, y] = (220, 220, 220)   # a bright vertical streak
        mpx[32, y] = 255
    return img, mask


class InpaintContractTests(unittest.TestCase):
    """Environment-independent contracts."""

    def test_returns_none_without_venv(self):
        img, mask = specked_rgb()
        before = img.tobytes()
        original = inpaint.available
        inpaint.available = lambda: False
        try:
            self.assertIsNone(inpaint.heal(img, mask))
        finally:
            inpaint.available = original
        self.assertEqual(img.tobytes(), before)

    def test_returns_none_on_empty_mask(self):
        img = Image.new("RGB", (32, 32), (100, 100, 100))
        mask = Image.new("L", (32, 32), 0)
        self.assertIsNone(inpaint.heal(img, mask))

    def test_rejects_mismatched_or_invalid_inputs(self):
        img = Image.new("RGB", (32, 32), (100, 100, 100))
        mask = Image.new("L", (32, 32), 255)
        self.assertIsNone(inpaint.heal(img, Image.new("L", (16, 16), 255)))
        self.assertIsNone(inpaint.heal(img, Image.new("RGB", (32, 32), 255)))
        self.assertIsNone(inpaint.heal(Image.new("P", (32, 32), 0), mask))
        self.assertIsNone(inpaint.heal(Image.new("RGB", (0, 0), 0), Image.new("L", (0, 0))))

    def test_available_returns_bool(self):
        self.assertIsInstance(inpaint.available(), bool)


class InpaintVenvTests(unittest.TestCase):
    """Round-trips through the real venv (skipped where absent)."""

    @unittest.skipUnless(inpaint.available(), "filmscan venv unavailable")
    def test_repairs_streak_content_aware(self):
        img, mask = specked_rgb()
        before = img.tobytes()
        healed = inpaint.heal(img, mask)
        self.assertIsNotNone(healed)
        self.assertEqual(healed.size, img.size)
        self.assertEqual(healed.mode, "RGB")
        self.assertEqual(img.tobytes(), before)
        # the streak is rebuilt from its surroundings: the repaired
        # column sits close to the (100, 100, 100) background
        for y in (5, 32, 60):
            r, g, b = healed.getpixel((32, y))
            self.assertLess(abs(r - 100), 12, (y, (r, g, b)))
        # pixels outside the mask are preserved exactly
        self.assertEqual(healed.getpixel((10, 10)), (100, 100, 100))

    @unittest.skipUnless(inpaint.available(), "filmscan venv unavailable")
    def test_grayscale_mode_roundtrip(self):
        img = Image.new("L", (48, 48), 100)
        mask = Image.new("L", (48, 48), 0)
        px, mp = img.load(), mask.load()
        for y in range(48):
            px[24, y] = 220
            mp[24, y] = 255
        healed = inpaint.heal(img, mask)
        self.assertIsNotNone(healed)
        self.assertEqual(healed.mode, "L")
        self.assertEqual(healed.size, (48, 48))
        self.assertLess(abs(healed.getpixel((24, 24)) - 100), 12)


if __name__ == "__main__":
    unittest.main()
