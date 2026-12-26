"""Issue #86: faded-colour restoration (``Restore faded colour``).

Headless and scanner-free, except the display-canary GUI classes:

- ``DeltaE2000Tests`` — the test's own sRGB -> CIELAB (D65) conversion
  and CIEDE2000 colour difference, written out here from the published
  formulas (IEC 61966-2-1 sRGB; CIE 15 CIELAB; Sharma, Wu & Dalal,
  "The CIEDE2000 Color-Difference Formula: Implementation Notes,
  Supplementary Test Data, and Mathematical Observations", Color Res.
  Appl. 30(1), 2005), checked against eleven of that paper's Table 1
  test pairs to four decimals;
- ``AcceptanceTests`` — a colourful reference (hue ramp, saturated
  patches, a neutral ramp, skin and natural tones) is faded
  deterministically (per-channel range compression and black lift,
  then a 40 % desaturation toward luma); the estimator's recipe,
  rendered with ``studio.render.render``, cuts the mean ΔE00 to the
  reference by at least half (the issue's acceptance criterion);
- ``ColourfulPictureTests`` — a picture with a strong colour of its own
  (a blue sky over green foliage), faded the same way, comes back closer
  to the original than the faded copy (Luz, PR #369 review): nothing
  pulls its channels toward grey;
- ``CurvesTests`` / ``BalanceTests`` / ``SaturationTests`` — the three
  steps: the stretch curve's shape and its documented accuracy, colour
  balance written neutral, the saturation lift reaching its target and
  its clamps;
- ``FadeAmountTests`` / ``FadeScaledLiftTests`` — the lift follows how
  faded the picture is, judged by how much its colours had to be
  stretched (River, 2026-12-24): an unfaded picture gets little, a
  strongly faded version of it the whole lift, the lift never drops as
  the same picture fades more, and it never exceeds the fade-scaled cap
  or what the rule before gave;
- ``ParamsTests`` — every written op passes ``ops.validate_op``; a
  neutral grey ramp gets no cast correction and stays neutral; a
  single colour gives nothing to change; the result is deterministic;
- ``MeasurementTests`` — it measures what ``curves`` sees (after
  levels), keeps the user's master curve, and replaces only curves,
  colour balance and saturation;
- ``ContractTests`` — ValueError on bad parameters; images and files
  are never modified; no "AI" or LaserSoft names;
- ``RestorePanelTests`` / ``RestoreEditPaneTests`` /
  ``RestorePreviewWindowTests`` (GUI) — the ``Restore faded colour``
  row: disabled with an explanation without an image or on a grey
  file, the values land in the Curves, Colour balance and Saturation
  tools, exactly one change and one undo step, stale runs dropped, the
  original file untouched; in the Preview window it reaches the live
  preview and the exposure, so a scan applies it (issue #158);
- ``ManualStringsTests`` — every new UI string is quoted in
  ``docs/USER_MANUAL.md``.

Issue: https://github.com/NRC2021/densilume/issues/86

Run from the repo root:

    python3 -m unittest tests.test_restore_faded -v
"""

import colorsys
import copy
import math
import os
import re
import shutil
import sys
import tempfile
import time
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
from studio import recipe as recipe_module  # noqa: E402
from studio.ops import color_balance, curves, saturation  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from studio.render import render  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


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


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="restore-faded-", dir=_SCRATCH_BASE)).resolve()


# --- colour science, written out from the standards --------------------------


def srgb_to_lab(rgb):
    """An 8-bit sRGB triple as CIELAB (D65), per IEC 61966-2-1 and CIE 15."""

    def linear(value):
        c = value / 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (linear(value) for value in rgb)
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b

    def f(t):
        delta = 6.0 / 29.0
        if t > delta ** 3:
            return t ** (1.0 / 3.0)
        return t / (3.0 * delta * delta) + 4.0 / 29.0

    fx, fy, fz = f(x / 0.95047), f(y / 1.0), f(z / 1.08883)
    return 116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)


def delta_e_2000(lab1, lab2):
    """CIEDE2000 (kL = kC = kH = 1), as in Sharma, Wu & Dalal 2005, eqs. 1-22."""
    l1, a1, b1 = lab1
    l2, a2, b2 = lab2
    c1 = math.hypot(a1, b1)
    c2 = math.hypot(a2, b2)
    c_bar = (c1 + c2) / 2.0
    g = 0.5 * (1.0 - math.sqrt(c_bar ** 7 / (c_bar ** 7 + 25.0 ** 7)))
    a1p, a2p = (1.0 + g) * a1, (1.0 + g) * a2
    c1p, c2p = math.hypot(a1p, b1), math.hypot(a2p, b2)

    def hue(b, ap):
        if b == 0 and ap == 0:
            return 0.0
        angle = math.degrees(math.atan2(b, ap))
        return angle + 360.0 if angle < 0 else angle

    h1p, h2p = hue(b1, a1p), hue(b2, a2p)
    d_l = l2 - l1
    d_c = c2p - c1p
    if c1p * c2p == 0:
        d_h = 0.0
    else:
        d_h = h2p - h1p
        if d_h > 180.0:
            d_h -= 360.0
        elif d_h < -180.0:
            d_h += 360.0
    d_hh = 2.0 * math.sqrt(c1p * c2p) * math.sin(math.radians(d_h / 2.0))
    l_bar = (l1 + l2) / 2.0
    c_bar_p = (c1p + c2p) / 2.0
    if c1p * c2p == 0:
        h_bar = h1p + h2p
    elif abs(h1p - h2p) <= 180.0:
        h_bar = (h1p + h2p) / 2.0
    elif h1p + h2p < 360.0:
        h_bar = (h1p + h2p + 360.0) / 2.0
    else:
        h_bar = (h1p + h2p - 360.0) / 2.0
    t = (
        1.0
        - 0.17 * math.cos(math.radians(h_bar - 30.0))
        + 0.24 * math.cos(math.radians(2.0 * h_bar))
        + 0.32 * math.cos(math.radians(3.0 * h_bar + 6.0))
        - 0.20 * math.cos(math.radians(4.0 * h_bar - 63.0))
    )
    d_theta = 30.0 * math.exp(-(((h_bar - 275.0) / 25.0) ** 2))
    r_c = 2.0 * math.sqrt(c_bar_p ** 7 / (c_bar_p ** 7 + 25.0 ** 7))
    s_l = 1.0 + 0.015 * (l_bar - 50.0) ** 2 / math.sqrt(20.0 + (l_bar - 50.0) ** 2)
    s_c = 1.0 + 0.045 * c_bar_p
    s_h = 1.0 + 0.015 * c_bar_p * t
    r_t = -math.sin(math.radians(2.0 * d_theta)) * r_c
    return math.sqrt(
        (d_l / s_l) ** 2
        + (d_c / s_c) ** 2
        + (d_hh / s_h) ** 2
        + r_t * (d_c / s_c) * (d_hh / s_h)
    )


def mean_delta_e(first, second):
    """Mean CIEDE2000 between two same-size RGB images, pixel by pixel."""
    a, b = first.convert("RGB"), second.convert("RGB")
    assert a.size == b.size
    data_a, data_b = a.tobytes(), b.tobytes()
    pairs = zip(
        zip(data_a[0::3], data_a[1::3], data_a[2::3]),
        zip(data_b[0::3], data_b[1::3], data_b[2::3]),
    )
    total = sum(delta_e_2000(srgb_to_lab(p), srgb_to_lab(q)) for p, q in pairs)
    return total / (a.width * a.height)


#: Sharma, Wu & Dalal 2005, Table 1: pairs 1, 2, 3, 7, 12, 13-16 (the
#: hue-angle discontinuity), 17 and 25 — ((L, a, b), (L, a, b), ΔE00).
SHARMA_PAIRS = (
    ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
    ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
    ((50.0, 2.8361, -74.0200), (50.0, 0.0, -82.7485), 3.4412),
    ((50.0, 0.0, 0.0), (50.0, -1.0, 2.0), 2.3669),
    ((50.0, 2.5, 0.0), (50.0, 0.0, -2.5), 4.3065),
    ((50.0, 2.49, -0.001), (50.0, -2.49, 0.0009), 7.1792),
    ((50.0, 2.49, -0.001), (50.0, -2.49, 0.0010), 7.1792),
    ((50.0, 2.49, -0.001), (50.0, -2.49, 0.0011), 7.2195),
    ((50.0, 2.49, -0.001), (50.0, -2.49, 0.0012), 7.2195),
    ((50.0, 2.5, 0.0), (73.0, 25.0, -18.0), 27.1492),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
)


# --- fixtures -------------------------------------------------------------------

#: Saturated patches: red, green, blue, cyan, magenta, yellow, orange, purple.
PATCHES = (
    (190, 40, 40), (50, 160, 60), (40, 60, 180), (40, 170, 190),
    (170, 50, 160), (220, 200, 50), (230, 130, 40), (110, 60, 150),
)

#: Skin and natural tones: light, mid and dark skin, foliage, sky, sand,
#: brick, wood.
NATURALS = (
    (233, 190, 160), (200, 140, 110), (140, 95, 70), (70, 110, 50),
    (120, 160, 210), (210, 190, 150), (150, 70, 55), (120, 85, 60),
)


def reference_image(width=64, height=48):
    """The colourful reference: four bands, top to bottom.

    A hue ramp (HSV saturation 0.75, value rising 0.55 -> 0.95 down the
    band), the eight saturated patches, a neutral ramp from pure black
    to pure white, and the eight skin and natural tones.
    """
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    quarter = height // 4
    for y in range(height):
        band = y // quarter
        for x in range(width):
            if band == 0:
                value = 0.55 + 0.4 * (y / (quarter - 1))
                rgb = colorsys.hsv_to_rgb(x / width, 0.75, value)
                pixels[x, y] = tuple(int(round(c * 255)) for c in rgb)
            elif band == 1:
                pixels[x, y] = PATCHES[x * len(PATCHES) // width]
            elif band == 2:
                grey = int(round(x * 255 / (width - 1)))
                pixels[x, y] = (grey, grey, grey)
            else:
                pixels[x, y] = NATURALS[x * len(NATURALS) // width]
    return image


#: The fade: per channel, a lifted black and a compressed range —
#: R' = 40 + 0.70 R, G' = 30 + 0.62 G, B' = 55 + 0.50 B — then every
#: pixel pulled 40 % of the way toward its own Rec.601 luma.
FADE = ((40.0, 0.70), (30.0, 0.62), (55.0, 0.50))
FADE_DESATURATION = 0.40


def fade(image, strength=1.0):
    """``image`` faded deterministically by :data:`FADE` (a NEW image).

    ``strength`` scales the fade: 0 leaves the picture as it is, 1 is
    :data:`FADE` exactly, 0.5 lifts black and squeezes the range half as
    much and desaturates 20 %; up to 1.5 stays a valid fade.
    """
    if strength == 1.0:
        steps, desaturation = FADE, FADE_DESATURATION
    else:
        steps = tuple(
            (lift * strength, 1.0 - strength * (1.0 - gain)) for lift, gain in FADE
        )
        desaturation = FADE_DESATURATION * strength
    out = Image.new("RGB", image.size)
    source, target = image.load(), out.load()
    keep = 1.0 - desaturation
    for y in range(image.height):
        for x in range(image.width):
            faded = [lift + gain * c for (lift, gain), c in zip(steps, source[x, y])]
            luma = 0.299 * faded[0] + 0.587 * faded[1] + 0.114 * faded[2]
            target[x, y] = tuple(
                min(255, max(0, int(luma + keep * (c - luma) + 0.5))) for c in faded
            )
    return out


def sky_image(width=64, height=48):
    """A picture with a strong colour of its own: two thirds blue sky
    (a gradient from deep to pale blue) with one white cloud, one third
    green foliage with deep shadows. The cloud and the shadows give it
    the white and the near-black a real photograph has, which a
    per-channel stretch relies on."""
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    horizon = 2 * height // 3
    for y in range(height):
        for x in range(width):
            if y < horizon:
                t = y / (horizon - 1)
                pixels[x, y] = (
                    int(round(60 + 90 * t)),
                    int(round(110 + 80 * t)),
                    int(round(195 + 40 * t)),
                )
            else:
                pixels[x, y] = (
                    40 + (x * 7) % 30,
                    95 + (x * 11 + y * 5) % 50,
                    35 + (y * 3) % 20,
                )
                if (x * 5 + y * 3) % 9 == 0:
                    pixels[x, y] = (12, 18, 10)    # deep shadow under the leaves
    for y in range(3, 9):
        for x in range(12, 34):
            pixels[x, y] = (246, 248, 252)         # the cloud
    return image


def overcast_image(width=64, height=48):
    """An unfaded picture with quiet colours, like PR #369's real scans
    (an overcast street): a grey-blue sky with a bright patch, muted grass
    and a grey road with deep shadows, and one dull red mailbox. Its
    tones span nearly the full range (nothing faded), but its most
    saturated tenth only reaches an HSV saturation of about 0.34, so the
    lift it would need to reach :data:`studio.auto.TARGET_SATURATION`
    is over the cap: before River's 2026-12-24 decision it got the full
    +0.5, like those scans."""
    image = Image.new("RGB", (width, height))
    pixels = image.load()
    horizon = height // 2
    for y in range(height):
        for x in range(width):
            if y < horizon:
                t = y / (horizon - 1)
                pixels[x, y] = (
                    int(round(150 + 50 * t)),
                    int(round(160 + 48 * t)),
                    int(round(178 + 40 * t)),
                )
            elif x < width // 2:
                pixels[x, y] = (
                    78 + (x * 7 + y * 3) % 24,
                    96 + (x * 5 + y * 11) % 28,
                    70 + (x * 3 + y * 7) % 18,
                )
            else:
                pixels[x, y] = (
                    112 + (x * 3 + y * 5) % 16,
                    108 + (x * 7 + y * 3) % 16,
                    104 + (x * 5 + y * 7) % 16,
                )
            if y >= horizon and (x * 5 + y * 3) % 11 == 0:
                pixels[x, y] = (14, 15, 13)    # deep shadow
    for y in range(4, 10):
        for x in range(40, 60):
            pixels[x, y] = (247, 248, 250)     # the bright patch
    for y in range(horizon + 4, horizon + 12):
        for x in range(34, 44):
            pixels[x, y] = (150, 70, 62)       # the mailbox
    return image


def grey_ramp(width=256, height=8):
    """A neutral RGB ramp, column x = (x, x, x)."""
    return Image.linear_gradient("L").resize((width, height)).convert("RGB")


def restored(image, result, base_ops=()):
    """``image`` rendered through ``base_ops`` plus a restoration result."""
    return render(image, auto.apply_to_recipe(Recipe(ops=list(base_ops)), result))[0]


def _run_inline(fn):
    """The runner's worker seam, synchronous: the job runs at request()."""
    fn()


def _post_inline(fn, *args):
    """The runner's main-thread seam, synchronous: delivered at once."""
    fn(*args)


# --- the test's own colour science ------------------------------------------------


class DeltaE2000Tests(unittest.TestCase):
    """The ΔE00 the acceptance uses, checked against published data."""

    def test_sharma_2005_pairs(self):
        for lab1, lab2, expected in SHARMA_PAIRS:
            with self.subTest(lab1=lab1, lab2=lab2):
                self.assertAlmostEqual(delta_e_2000(lab1, lab2), expected, places=4)
                # Symmetric, as the paper notes.
                self.assertAlmostEqual(delta_e_2000(lab2, lab1), expected, places=4)

    def test_srgb_to_lab_reference_points(self):
        for rgb, lab in (
            ((255, 255, 255), (100.0, 0.0, 0.0)),
            ((0, 0, 0), (0.0, 0.0, 0.0)),
            ((255, 0, 0), (53.24, 80.09, 67.20)),
            ((0, 0, 255), (32.30, 79.19, -107.86)),
        ):
            with self.subTest(rgb=rgb):
                for got, want in zip(srgb_to_lab(rgb), lab):
                    self.assertAlmostEqual(got, want, delta=0.02)


# --- acceptance: a faded fixture is restored toward its reference --------------------


class AcceptanceTests(unittest.TestCase):
    """Mean ΔE00 to the reference drops by at least 50 % (issue #86)."""

    @classmethod
    def setUpClass(cls):
        cls.reference = reference_image()
        cls.faded = fade(cls.reference)
        cls.result = auto.restore_faded_for_recipe(cls.faded, Recipe())
        cls.output = restored(cls.faded, cls.result)

    def test_mean_delta_e_drops_by_at_least_half(self):
        before = mean_delta_e(self.reference, self.faded)
        after = mean_delta_e(self.reference, self.output)
        self.assertGreater(before, 10.0, "the fixture must actually be faded")
        self.assertLessEqual(
            after,
            0.5 * before,
            f"mean ΔE00 {before:.2f} -> {after:.2f} is not a 50 % drop",
        )

    def test_every_step_is_needed(self):
        """The saturation lift does real work here: without it ΔE00 is worse."""
        after = mean_delta_e(self.reference, self.output)
        flat = copy.deepcopy(self.result)
        flat["saturation"] = {"saturation": 0.0, "vibrance": 0.0}
        without_lift = mean_delta_e(self.reference, restored(self.faded, flat))
        self.assertGreater(self.result["saturation"]["saturation"], 0.0)
        self.assertLess(after, without_lift)

    def test_the_fixture_is_what_the_docstring_says(self):
        self.assertEqual(self.reference.size, (64, 48))
        neutral_row = [self.reference.getpixel((x, 30)) for x in range(64)]
        self.assertEqual(neutral_row[0], (0, 0, 0))
        self.assertEqual(neutral_row[-1], (255, 255, 255))
        black = self.faded.getpixel((0, 30))
        # The fade lifted black by a different amount per channel.
        self.assertEqual(len(set(black)), 3)
        self.assertTrue(all(value > 25 for value in black))


class ColourfulPictureTests(unittest.TestCase):
    """A picture's own strong colour survives (Luz, PR #369 review).

    Evening the three channels' midtones out, or trimming a colour
    balance "cast", assumes the picture averages to grey; on a blue sky
    over green foliage that turned the sky brown. The estimator does
    neither, so the restored picture is closer to the original than the
    faded one.
    """

    @classmethod
    def setUpClass(cls):
        cls.reference = sky_image()
        cls.faded = fade(cls.reference)
        cls.result = auto.restore_faded_for_recipe(cls.faded, Recipe())
        cls.output = restored(cls.faded, cls.result)

    def test_the_restored_picture_is_closer_to_the_original_than_the_faded_one(self):
        """Closer, and by at least half (the issue's bar); evening the
        channels out left it at 14.7 from 16.0 (PR #369, c5c1e38)."""
        before = mean_delta_e(self.reference, self.faded)
        after = mean_delta_e(self.reference, self.output)
        self.assertLess(after, before, f"mean ΔE00 {before:.2f} -> {after:.2f}")
        self.assertLessEqual(
            after, 0.5 * before, f"mean ΔE00 {before:.2f} -> {after:.2f} is not a 50 % drop"
        )

    def test_the_sky_stays_blue(self):
        """The sky below the cloud: blue well above red, as in the original
        (evening the channels out turned it grey-purple)."""
        def means(image):
            sky = image.crop((0, 9, image.width, image.height // 2))
            count = sky.width * sky.height
            return [sum(band.tobytes()) / count for band in sky.split()]

        r0, g0, b0 = means(self.reference)
        r, g, b = means(self.output)
        self.assertGreater(b0 - r0, 100)              # the fixture's sky is blue
        self.assertGreater(b - r, 60)
        self.assertGreater(b, g)


# --- the three steps --------------------------------------------------------------


class CurvesTests(unittest.TestCase):
    """Step 1: the per-channel stretch, drawn as curve points."""

    def test_black_maps_to_0_and_white_to_255(self):
        for black, white, gamma in ((40, 208, 1.0), (12, 245, 0.7), (0, 200, 1.4), (30, 255, 1.0)):
            with self.subTest(black=black, white=white, gamma=gamma):
                points = auto.stretch_curve_points(black, white, gamma)
                table = curves.sample_curve(points)
                self.assertEqual(table[black], 0.0)
                self.assertEqual(table[white], 255.0)
                self.assertTrue(all(value == 0.0 for value in table[: black + 1]))
                self.assertTrue(all(value == 255.0 for value in table[white:]))
                for x, y in points:
                    self.assertEqual((x, y), (int(x), int(y)))  # whole numbers

    def test_follows_a_straight_stretch_within_about_two_levels(self):
        """The anchors keep the monotone cubic's toe and shoulder short."""
        for black, white in ((40, 208), (10, 245), (60, 180), (0, 200), (30, 255)):
            with self.subTest(black=black, white=white):
                table = curves.sample_curve(auto.stretch_curve_points(black, white))
                worst = max(
                    abs(table[x] - 255.0 * (x - black) / (white - black))
                    for x in range(black, white + 1)
                )
                self.assertLessEqual(worst, 2.5)

    def test_the_midpoint_carries_the_gamma(self):
        black, white = 40, 208
        middle = black + (white - black) // 2
        for gamma in (0.6, 1.0, 1.6):
            points = auto.stretch_curve_points(black, white, gamma)
            mid = dict((int(x), y) for x, y in points)[middle]
            self.assertEqual(mid, round(255 * 0.5 ** (1 / gamma)))

    def test_full_range_at_gamma_one_is_the_default_line(self):
        self.assertEqual(auto.stretch_curve_points(0, 255), [[0, 0], [255, 255]])

    def test_a_narrow_range_drops_colliding_anchors(self):
        points = auto.stretch_curve_points(100, 103, 1.0)
        xs = [x for x, _y in points]
        self.assertEqual(xs, sorted(set(xs)))
        curves.validate({"r": points})

    def test_channels_get_their_own_stretch(self):
        result = auto.restore_faded(fade(reference_image()))
        r, g, b = (result["curves"][key] for key in ("r", "g", "b"))
        # Each channel's black point is its own (FADE lifts them differently).
        self.assertEqual(len({r[1][0], g[1][0], b[1][0]}), 3)
        self.assertEqual({r[1][1], g[1][1], b[1][1]}, {0.0})


class BalanceTests(unittest.TestCase):
    """Step 2: colour balance is written, and always neutral."""

    def _tinted_ramp(self):
        ramp = grey_ramp()
        return Image.merge(
            "RGB",
            [
                ramp.split()[0].point(lambda v: round(255 * (v / 255) ** 0.3)),
                ramp.split()[1],
                ramp.split()[2].point(lambda v: round(255 * (v / 255) ** 2.5)),
            ],
        )

    def test_colour_balance_is_neutral_with_preserve_luminosity_on(self):
        for name, image in (
            ("faded reference", fade(reference_image())),
            ("tinted ramp", self._tinted_ramp()),
            ("sky", fade(sky_image())),
        ):
            with self.subTest(image=name):
                balance = auto.restore_faded(image)["color_balance"]
                self.assertTrue(color_balance.is_identity(balance))
                for key in ("shadows", "midtones", "highlights"):
                    self.assertEqual(balance[key], [0.0, 0.0, 0.0])
                self.assertTrue(balance["preserve_luminosity"])

    def test_the_curves_have_no_midpoint_gamma(self):
        """Each channel is a straight stretch: nothing evens them out."""
        result = auto.restore_faded(self._tinted_ramp())
        for key in ("r", "g", "b"):
            points = result["curves"][key]
            black, white = points[1][0], points[-2][0]
            with self.subTest(channel=key):
                self.assertEqual(points, auto.stretch_curve_points(black, white))


class SaturationTests(unittest.TestCase):
    """Step 3: the saturation lift."""

    def test_the_lift_brings_the_percentile_to_the_target(self):
        # The reference faded at 0.9 strength: faded enough that the
        # whole lift is allowed (fade amount 1), muted enough to need a
        # lift, not so much that the lift is clamped. (Until River's
        # 2026-12-24 decision this used the reference with 30 % of its
        # colour gone; that picture now gets no lift, see below.)
        faded = fade(reference_image(), 0.9)
        result = auto.restore_faded(faded)
        lift = result["saturation"]["saturation"]
        self.assertGreater(lift, 0.0)
        self.assertLess(lift, auto.SATURATION_LIMITS[1])  # not clamped here
        stretched = curves.apply_pil(faded, result["curves"])
        self.assertLess(auto.saturation_percentile(stretched), auto.TARGET_SATURATION)
        lifted = saturation.apply_pil(stretched, result["saturation"])
        self.assertAlmostEqual(
            auto.saturation_percentile(lifted), auto.TARGET_SATURATION, delta=0.02
        )
        self.assertEqual(result["saturation"]["vibrance"], 0.0)

    def test_a_picture_that_lost_only_colour_gets_no_lift(self):
        """The lift follows how much the colours had to be stretched
        (River, 2026-12-24). The reference with 30 % of its colour gone
        kept its full range of tones, so nothing was stretched and
        nothing is lifted, although +0.28 would bring it to the target
        (what it got before that decision). Saturation stays editable:
        the user raises it by hand."""
        reference = reference_image()
        faded = Image.blend(reference.convert("L").convert("RGB"), reference, 0.7)
        result = auto.restore_faded(faded)
        self.assertEqual(result["saturation"]["saturation"], 0.0)
        stretched = curves.apply_pil(faded, result["curves"])
        self.assertEqual(auto._saturation_lift(stretched), 0.28)  # what it would need

    def test_a_saturated_picture_gets_no_lift(self):
        image = Image.new("RGB", (8, 1))
        image.putdata([(200, 30, 30), (30, 200, 30), (30, 30, 200), (200, 200, 30)] * 2)
        self.assertEqual(auto._saturation_lift(image), 0.0)

    def test_a_very_muted_picture_is_clamped(self):
        image = Image.new("RGB", (8, 1))
        image.putdata([(130, 120, 118), (118, 128, 120), (120, 118, 131), (126, 126, 116)] * 2)
        self.assertEqual(auto._saturation_lift(image), auto.SATURATION_LIMITS[1])

    def test_neutral_and_dark_pictures_get_no_lift(self):
        self.assertEqual(auto._saturation_lift(grey_ramp()), 0.0)
        noise = Image.new("RGB", (4, 1))
        noise.putdata([(130, 128, 129), (90, 91, 89), (200, 199, 201), (60, 60, 61)])
        self.assertEqual(auto._saturation_lift(noise), 0.0)
        dark = Image.new("RGB", (2, 1))
        dark.putdata([(40, 5, 5), (5, 30, 5)])  # below SATURATION_FLOOR
        self.assertEqual(auto._saturation_lift(dark), 0.0)

    def test_saturation_percentile(self):
        image = Image.new("RGB", (4, 1))
        image.putdata([(200, 100, 100), (100, 100, 100), (10, 0, 0), (100, 50, 0)])
        # Counted: S = 0.5, 0.0, 1.0 (the dark pixel is below the floor).
        self.assertEqual(auto.saturation_percentile(image, 50), 0.5)
        self.assertEqual(auto.saturation_percentile(image, 100), 1.0)
        self.assertEqual(auto.saturation_percentile(image.convert("L")), 0.0)


class FadeAmountTests(unittest.TestCase):
    """How faded a picture is: how much its colours had to be stretched."""

    def test_full_range_gives_0_a_narrow_one_1_and_linear_between(self):
        self.assertLess(0.0, auto.FADED_RANGE)
        self.assertLess(auto.FADED_RANGE, auto.UNFADED_RANGE)
        self.assertLessEqual(auto.UNFADED_RANGE, 1.0)
        self.assertEqual(auto.fade_amount([(0, 255)] * 3), 0.0)
        self.assertEqual(auto.fade_amount([(10, 245)]), 0.0)  # 92 % of the levels
        self.assertEqual(auto.fade_amount([(50, 200)]), 1.0)  # 59 %
        span = auto.UNFADED_RANGE - auto.FADED_RANGE
        for black, white in ((20, 220), (40, 220), (25, 235)):
            mean = (white - black) / 255.0
            with self.subTest(black=black, white=white):
                self.assertAlmostEqual(
                    auto.fade_amount([(black, white)]),
                    (auto.UNFADED_RANGE - mean) / span,
                    places=12,
                )

    def test_every_colour_counts_through_the_mean(self):
        """One colour at full range does not make a faded picture unfaded."""
        wide, narrow = (0, 255), (60, 195)
        both = auto.fade_amount([wide, narrow])
        mean = (1.0 + 135 / 255.0) / 2.0
        self.assertAlmostEqual(
            both,
            (auto.UNFADED_RANGE - mean) / (auto.UNFADED_RANGE - auto.FADED_RANGE),
            places=12,
        )
        self.assertGreater(both, auto.fade_amount([wide]))
        self.assertLess(both, auto.fade_amount([narrow]))
        self.assertEqual(both, auto.fade_amount([narrow, wide]))

    def test_more_stretch_is_never_less_faded(self):
        amounts = [auto.fade_amount([(black, 255 - black)] * 3) for black in range(0, 101, 4)]
        self.assertEqual(amounts, sorted(amounts))
        self.assertEqual((amounts[0], amounts[-1]), (0.0, 1.0))

    def test_bad_points_raise_value_error(self):
        for points in (
            [], None, "0,255", [None], [(10,)], [(0, 255, 3)], [(10, 10)], [(200, 100)],
            [(-1, 200)], [(0, 256)], [(True, 200)], [(0.5, 200)], [(0, float("nan"))],
        ):
            with self.subTest(points=points), self.assertRaises(ValueError):
                auto.fade_amount(points)


class FadeScaledLiftTests(unittest.TestCase):
    """The saturation lift follows how faded the picture is (River, 2026-12-24).

    A badly faded picture gets the whole lift, a barely faded one little:
    the +0.5 cap is scaled by ``studio.auto.fade_amount``. The overcast
    picture needs more than +0.5 at every strength, so before this rule
    it got the full +0.5 whether it was faded or not.
    """

    STRENGTHS = (0.0, 0.25, 0.5, 0.75, 1.0, 1.25)

    @staticmethod
    def lift(image):
        return auto.restore_faded(image)["saturation"]["saturation"]

    def test_an_unfaded_picture_gets_a_small_lift(self):
        self.assertLessEqual(self.lift(overcast_image()), 0.1)

    def test_a_strongly_faded_version_gets_a_clearly_larger_lift(self):
        unfaded = self.lift(overcast_image())
        faded = self.lift(fade(overcast_image()))
        self.assertGreaterEqual(faded, unfaded + 0.3)
        self.assertEqual(faded, auto.SATURATION_LIMITS[1])  # the whole lift

    def test_the_lift_never_drops_as_the_picture_fades_more(self):
        lifts = {}
        for name, maker in (
            ("overcast", overcast_image), ("reference", reference_image), ("sky", sky_image)
        ):
            lifts[name] = [self.lift(fade(maker(), s)) for s in self.STRENGTHS]
            with self.subTest(picture=name, lifts=lifts[name]):
                self.assertEqual(lifts[name], sorted(lifts[name]))
        # It follows the fade: from little, through values in between,
        # to the whole lift.
        overcast = lifts["overcast"]
        self.assertLessEqual(overcast[0], 0.1, overcast)
        self.assertTrue(overcast[0] < overcast[2] < overcast[-1], overcast)
        self.assertEqual(overcast[-1], auto.SATURATION_LIMITS[1], overcast)

    def test_the_cap_is_never_exceeded(self):
        """At most +0.5 times the fade amount, and never more than the
        rule before 2026-12-24 gave; a badly faded picture keeps exactly
        that. A colour-only fade is in the set too."""
        pictures = []
        for name, maker in (
            ("overcast", overcast_image), ("reference", reference_image), ("sky", sky_image)
        ):
            for strength in (0.0, 0.25, 0.5, 0.75, 1.0):
                pictures.append((f"{name} at {strength}", fade(maker(), strength)))
            base = maker()
            pictures.append(
                (f"{name}, colour only", Image.blend(base.convert("L").convert("RGB"), base, 0.7))
            )
        scaled_down = 0
        for name, image in pictures:
            result = auto.restore_faded(image)
            lift = result["saturation"]["saturation"]
            points = [
                auto.clip_points(histogram, auto.RESTORE_CLIP)
                for histogram in auto.channel_histograms(image)
                if auto._occupied_levels(histogram) > 1
            ]
            amount = auto.fade_amount(points)
            stretched = auto._stats_copy(curves.apply_pil(image, result["curves"]))
            before = auto._saturation_lift(stretched)  # the unscaled rule
            with self.subTest(picture=name, lift=lift, amount=amount, before=before):
                self.assertGreaterEqual(lift, 0.0)
                self.assertLessEqual(lift, round(auto.SATURATION_LIMITS[1] * amount, 2))
                self.assertLessEqual(lift, before)
                if amount == 1.0:
                    self.assertEqual(lift, before)
            if 0.0 < amount < 1.0 and lift < before:
                scaled_down += 1
        self.assertGreater(scaled_down, 0)  # the scaled cap really bites

    def test_only_channels_with_a_range_count(self):
        """A channel holding one level is not stretched and does not count."""
        r, g, _b = fade(reference_image()).split()
        image = Image.merge("RGB", (r, g, Image.new("L", r.size, 128)))
        with mock.patch.object(auto, "fade_amount", wraps=auto.fade_amount) as spy:
            auto.restore_faded(image)
        spy.assert_called_once_with(
            [auto.clip_points(band.histogram(), auto.RESTORE_CLIP) for band in (r, g)]
        )


class ParamsTests(unittest.TestCase):
    """The result is ordinary, valid op params."""

    def test_every_written_op_validates(self):
        result = auto.restore_faded(fade(reference_image()))
        self.assertEqual(set(result), {"curves", "color_balance", "saturation"})
        for op in auto.to_ops(result):
            with self.subTest(op=op["op"]):
                self.assertEqual(ops.validate_op(op), op)

    def test_a_neutral_ramp_gets_no_cast_correction_and_stays_neutral(self):
        ramp = grey_ramp()
        result = auto.restore_faded(ramp)
        self.assertEqual(result["curves"]["r"], result["curves"]["g"])
        self.assertEqual(result["curves"]["g"], result["curves"]["b"])
        self.assertTrue(color_balance.is_identity(result["color_balance"]))
        self.assertTrue(saturation.is_identity(result["saturation"]))
        out = restored(ramp, result)
        data = out.tobytes()
        self.assertTrue(
            all(r == g == b for r, g, b in zip(data[0::3], data[1::3], data[2::3]))
        )

    def test_a_single_colour_has_nothing_to_change(self):
        result = auto.restore_faded(Image.new("RGB", (16, 16), (90, 120, 60)))
        self.assertTrue(auto.restore_is_identity(result))
        self.assertEqual(auto.to_ops(result), [])

    def test_pure_black_and_white_has_nothing_to_change(self):
        image = Image.new("RGB", (8, 8), (0, 0, 0))
        image.paste((255, 255, 255), (0, 0, 4, 8))
        self.assertTrue(auto.restore_is_identity(auto.restore_faded(image)))

    def test_deterministic(self):
        faded = fade(reference_image())
        first = auto.restore_faded_for_recipe(faded, Recipe())
        second = auto.restore_faded_for_recipe(faded.copy(), Recipe())
        self.assertEqual(first, second)

    def test_restore_is_identity_ignores_the_master_curve(self):
        master = [[0, 0], [100, 130], [255, 255]]
        result = auto.restore_faded(Image.new("RGB", (4, 4), (10, 20, 30)), master=master)
        self.assertTrue(auto.restore_is_identity(result))
        self.assertEqual(result["curves"]["master"], [[0.0, 0.0], [100.0, 130.0], [255.0, 255.0]])


class MeasurementTests(unittest.TestCase):
    """It measures what ``curves`` sees and replaces only its own ops."""

    LEVELS = {"op": "levels", "v": 1, "black": 20, "mid": 1.2, "white": 230}
    MASTER = {"op": "curves", "v": 1, "master": [[0, 0], [64, 56], [192, 200], [255, 255]]}

    def test_measures_after_levels(self):
        faded = fade(reference_image())
        recipe = Recipe(ops=[self.LEVELS])
        got = auto.restore_faded_for_recipe(faded, recipe)
        seen = auto.measurement_image(faded, recipe, "curves")
        self.assertEqual(got, auto.restore_faded(seen))
        self.assertNotEqual(got["curves"], auto.restore_faded(faded)["curves"])

    def test_keeps_the_master_curve_and_replaces_its_own_ops(self):
        faded = fade(reference_image())
        old_balance = {"op": "color_balance", "v": 1, "shadows": [30, 0, 0]}
        old_saturation = {"op": "saturation", "v": 1, "saturation": -0.5}
        recipe = Recipe(ops=[self.LEVELS, self.MASTER, old_balance, old_saturation])
        result = auto.restore_faded_for_recipe(faded, recipe)
        self.assertEqual(
            result["curves"]["master"], [[float(x), float(y)] for x, y in self.MASTER["master"]]
        )
        merged = auto.apply_to_recipe(recipe, result)
        by_id = {op["op"]: op for op in merged.ops}
        self.assertEqual(by_id["levels"], ops.validate_op(self.LEVELS))
        self.assertEqual(by_id["curves"]["r"], result["curves"]["r"])
        self.assertNotIn("color_balance", by_id)  # identity here: removed
        self.assertEqual(by_id["saturation"]["saturation"], result["saturation"]["saturation"])

    def test_a_second_click_gives_the_same_result(self):
        faded = fade(reference_image())
        first = auto.restore_faded_for_recipe(faded, Recipe(ops=[self.LEVELS]))
        again = auto.restore_faded_for_recipe(
            faded, auto.apply_to_recipe(Recipe(ops=[self.LEVELS]), first)
        )
        self.assertEqual(first, again)

    SIX_HUES = ("red", "yellow", "green", "cyan", "blue", "magenta")

    def test_saturation_is_measured_after_selective_colour(self):
        """Selective colour runs between Colour balance and Saturation.

        The lift is sized on the picture the Saturation tool receives,
        so a selective-colour boost already in the recipe leaves less to
        lift. Curves and Colour balance run before it: they are unchanged.
        """
        faded = fade(reference_image())
        boost = {"op": "selective_color", "v": 1}
        boost.update({f"{hue}_saturation": 1.0 for hue in self.SIX_HUES})
        plain = auto.restore_faded_for_recipe(faded, Recipe())
        boosted = auto.restore_faded_for_recipe(faded, Recipe(ops=[boost]))
        self.assertEqual(boosted["curves"], plain["curves"])
        self.assertEqual(boosted["color_balance"], plain["color_balance"])
        self.assertGreater(plain["saturation"]["saturation"], 0.0)
        self.assertLess(
            boosted["saturation"]["saturation"], plain["saturation"]["saturation"]
        )

    def test_no_lift_when_convert_to_black_and_white_is_on(self):
        """With Convert to black and white on, Saturation sees a grey picture."""
        faded = fade(reference_image())
        grey = {"op": "to_grey", "v": 1}
        result = auto.restore_faded_for_recipe(faded, Recipe(ops=[grey]))
        self.assertEqual(result["saturation"]["saturation"], 0.0)
        self.assertEqual(
            result["curves"], auto.restore_faded_for_recipe(faded, Recipe())["curves"]
        )

    def test_auto_tone_results_still_round_trip(self):
        """to_ops/apply_to_recipe serve both estimators (refactor guard)."""
        faded = fade(reference_image())
        tone = auto.auto_tone(faded, preset="punchy")
        merged = auto.apply_to_recipe(Recipe(ops=[{"op": "saturation", "v": 1, "saturation": 0.2}]), tone)
        self.assertEqual([op["op"] for op in merged.ops], ["levels", "curves", "saturation"])


class ContractTests(unittest.TestCase):
    """ValueError on bad parameters; nothing is ever modified."""

    def test_bad_parameters_raise_value_error(self):
        image = fade(reference_image())
        for clip in (-0.1, 5.1, True, "0.5", None, float("nan")):
            with self.subTest(clip=clip), self.assertRaises(ValueError):
                auto.restore_faded(image, clip=clip)
        for master in ([[0, 0], [100, 50]], [[0, 0], [200, 100], [100, 150], [255, 255]], "s", [[0, 0, 0], [255, 255]]):
            with self.subTest(master=master), self.assertRaises(ValueError):
                auto.restore_faded(image, master=master)
        for bad_image in (None, "scan.tif", Image.new("RGB", (0, 0))):
            with self.subTest(image=bad_image), self.assertRaises(ValueError):
                auto.restore_faded(bad_image)
        bad_betweens = (
            "to_grey",
            [{"op": "levels", "v": 1}],
            [{"op": "saturation", "v": 1}],
            [{"op": "to_grey", "v": 2}],
            [None],
        )
        for between in bad_betweens:
            with self.subTest(between=between), self.assertRaises(ValueError):
                auto.restore_faded(image, between=between)
        with self.assertRaises(ValueError):
            auto.restore_faded_for_recipe(image, {"ops": []})
        with self.assertRaises(ValueError):
            auto.restore_faded_for_recipe(None, Recipe())
        with self.assertRaises(ValueError):
            auto.restore_faded_for_recipe(image, Recipe(), max_edge=0)

    def test_bad_primitive_arguments_raise_value_error(self):
        for args in ((50, 50), (60, 40), (-1, 200), (0, 256), (True, 200), (10, 200, 0.05), (10, 200, 11), (10, 200, "1")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                auto.stretch_curve_points(*args)
        for bad in (None, "image"):
            with self.subTest(image=bad):
                with self.assertRaises(ValueError):
                    auto.saturation_percentile(bad)
        with self.assertRaises(ValueError):
            auto.saturation_percentile(grey_ramp(), percentile=101)

    def test_bad_results_raise_value_error(self):
        good = auto.restore_faded(fade(reference_image()))
        for bad in ({}, None, {"sharpen": {"amount": 1.0}}, dict(good, grain={})):
            with self.subTest(result=bad):
                with self.assertRaises(ValueError):
                    auto.to_ops(bad)
                with self.assertRaises(ValueError):
                    auto.apply_to_recipe(Recipe(), bad)
        for bad in ({}, {"curves": good["curves"]}, None):
            with self.subTest(result=bad), self.assertRaises(ValueError):
                auto.restore_is_identity(bad)
        broken = copy.deepcopy(good)
        broken["saturation"]["saturation"] = 3.0
        with self.assertRaises(ValueError):
            auto.to_ops(broken)

    def test_in_memory_image_is_untouched(self):
        faded = fade(reference_image())
        before = faded.tobytes()
        recipe = Recipe(ops=[MeasurementTests.LEVELS])
        auto.restore_faded(faded)
        auto.restore_faded_for_recipe(faded, recipe, max_edge=40)
        auto.saturation_percentile(faded)
        self.assertEqual(faded.tobytes(), before)

    def test_source_file_bytes_unchanged(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = tmp / "faded.tiff"
        fade(reference_image()).save(path, format="TIFF")
        before = path.read_bytes()
        with Image.open(path) as handle:
            result = auto.restore_faded_for_recipe(handle, Recipe(ops=[MeasurementTests.LEVELS]))
            restored(handle, result, [MeasurementTests.LEVELS])
        self.assertEqual(path.read_bytes(), before)

    def test_no_ai_or_trademark_claims(self):
        texts = [(REPO_ROOT / "studio" / "auto.py").read_text(encoding="utf-8")]
        texts.append((REPO_ROOT / "studio" / "ui" / "adjust_panel.py").read_text(encoding="utf-8"))
        for text in texts:
            for word in ("NegaFix", "SRDx", "iSRD", "GANE", "AACO", "Digital ICE"):
                self.assertNotIn(word, text)
            self.assertIsNone(re.search(r"\bAI\b", text))
            self.assertIsNone(re.search(r"\bACR\b", text))


# --- the Restore faded colour control (GUI) ----------------------------------------


class _DisplayTestCase(unittest.TestCase):
    """Display canary shared by the widget-building classes."""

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


def _shown_values(panel):
    """What the Curves, Colour balance and Saturation tools show now."""
    balance = panel.tools["color_balance"]
    return {
        "curves": panel.tools["curves"].widget.get_points(),
        "midtones": [balance.scales[("midtones", i)].get_value() for i in range(3)],
        "shadows": [balance.scales[("shadows", i)].get_value() for i in range(3)],
        "highlights": [balance.scales[("highlights", i)].get_value() for i in range(3)],
        "preserve": balance.preserve_switch.get_active(),
        "saturation": panel.tools["saturation"].saturation_scale.get_value(),
        "vibrance": panel.tools["saturation"].vibrance_scale.get_value(),
        "saturation_label": panel.tools["saturation"].saturation_value.get_text(),
    }


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class RestorePanelTests(_DisplayTestCase):
    """The AdjustmentPanel's ``Restore faded colour`` row, runs inline."""

    def setUp(self):
        self.panel = self.make_panel()
        self.changes = []
        self.panel.connect("changed", lambda _panel: self.changes.append(1))
        self.faded = fade(reference_image())

    @staticmethod
    def make_panel(jobs=None):
        return AdjustmentPanel(
            auto_start_worker=(jobs.append if jobs is not None else _run_inline),
            auto_post_to_main=_post_inline,
        )

    def test_disabled_with_an_explanation_without_a_source_or_colour(self):
        button = self.panel.restore_button
        self.assertEqual(button.get_label(), panel_module.RESTORE_BUTTON_LABEL)
        self.assertEqual(self.panel.restore_row.get_title(), panel_module.RESTORE_ROW_TITLE)
        self.assertFalse(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), panel_module.RESTORE_NO_SOURCE_TOOLTIP)
        self.assertFalse(self.panel.apply_restore_faded())

        self.panel.set_source_image(self.faded)
        self.assertTrue(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), panel_module.RESTORE_TOOLTIP)
        self.assertEqual(
            self.panel.restore_row.get_subtitle(), panel_module.RESTORE_ROW_SUBTITLE
        )

        self.panel.set_single_band(True)
        self.assertFalse(button.get_sensitive())
        self.assertEqual(button.get_tooltip_text(), panel_module.RESTORE_SINGLE_BAND_TOOLTIP)
        self.assertFalse(self.panel.apply_restore_faded())
        self.panel.set_single_band(False)
        self.assertTrue(button.get_sensitive())
        self.assertEqual(self.changes, [])

    def test_the_row_sits_after_levels_and_leaves_auto_tone_in_place(self):
        # The button carries the row's full name, as Auto tone's does.
        self.assertEqual(self.panel.restore_button.get_label(), "Restore faded colour")
        listbox = self.panel.restore_row.get_parent()
        self.assertIs(listbox, self.panel.auto_row.get_parent())
        rows = []
        child = listbox.get_first_child()
        while child is not None:
            rows.append(child)
            child = child.get_next_sibling()
        at = rows.index(self.panel.restore_row)
        # Right after the Levels rows (whose result it measures) ...
        self.assertIn(rows[at - 1], self.panel.tools["levels"].rows)
        # ... and right before the first list row of a tool that runs
        # after Curves (the Curves card itself is not a list row).
        after = ops.CANONICAL_ORDER[ops.CANONICAL_ORDER.index("curves") + 1 :]
        owner = next(
            op_id for op_id in after
            if op_id in self.panel.tools and rows[at + 1] in self.panel.tools[op_id].rows
        )
        self.assertIn(owner, after)
        # The Auto tone rows still come straight before the Levels card.
        start = rows.index(self.panel.auto_row)
        self.assertIn(rows[start + 3], self.panel.tools["levels"].rows)

    def test_tooltip_says_what_it_does(self):
        tip = panel_module.RESTORE_TOOLTIP.lower()
        for phrase in (
            "stretches each colour channel", "saturation", "neutral", "editable",
            # The lift follows how faded the picture is (River, 2026-12-24).
            "as much as the picture has faded", "had to be stretched",
        ):
            self.assertIn(phrase, tip)
        self.assertIn(f"{auto.RESTORE_CLIP:g} %", panel_module.RESTORE_TOOLTIP)

    def test_click_fills_the_tools_with_one_change(self):
        self.panel.set_recipe(Recipe(ops=[MeasurementTests.MASTER]))
        self.panel.set_source_image(self.faded)
        self.panel.restore_button.emit("clicked")
        self.assertEqual(len(self.changes), 1)

        expected = auto.restore_faded_for_recipe(self.faded, Recipe(ops=[MeasurementTests.MASTER]))
        shown = _shown_values(self.panel)
        self.assertEqual(shown["curves"], expected["curves"])
        self.assertEqual(shown["midtones"], expected["color_balance"]["midtones"])
        self.assertAlmostEqual(
            shown["saturation"], expected["saturation"]["saturation"], places=6
        )
        self.assertEqual(
            shown["saturation_label"], f"{expected['saturation']['saturation']:.2f}"
        )
        by_id = {op["op"]: op for op in self.panel.get_recipe().ops}
        self.assertEqual(by_id["curves"]["master"], expected["curves"]["master"])
        self.assertEqual(by_id["saturation"]["saturation"], expected["saturation"]["saturation"])
        self.assertEqual(
            self.panel.restore_row.get_subtitle(), panel_module.RESTORE_ROW_SUBTITLE
        )

    def test_the_number_fields_show_the_restored_values(self):
        """Expert's number fields follow a restore, as the sliders do (#87)."""
        self.panel.set_source_image(self.faded)
        self.assertTrue(self.panel.apply_restore_faded())
        lift = _shown_values(self.panel)["saturation"]
        self.assertGreater(lift, 0.0)
        rows = {
            row.get_title(): row.get_value()
            for row, _params, _index in self.panel.tools["saturation"]._auto_rows
        }
        self.assertAlmostEqual(rows["Saturation"], lift, places=2)

    def test_the_row_shows_in_expert_only(self):
        """River: Expert-only. Hiding it never undoes what it set (#87)."""
        self.panel.set_source_image(self.faded)
        self.assertTrue(self.panel.apply_restore_faded())
        before = self.panel.get_recipe().to_dict()
        self.assertTrue(self.panel.restore_row.get_visible())
        self.panel.set_mode("beginner")
        self.assertFalse(self.panel.restore_row.get_visible())
        self.assertEqual(self.panel.get_recipe().to_dict(), before)
        self.panel.set_mode("expert")
        self.assertTrue(self.panel.restore_row.get_visible())

    def test_a_colour_balance_already_set_goes_back_to_neutral(self):
        tinted = BalanceTests()._tinted_ramp()
        self.panel.set_recipe(
            Recipe(ops=[{
                "op": "color_balance", "v": 1,
                "midtones": [12.0, -5.0, 3.0], "preserve_luminosity": True,
            }])
        )
        self.panel.set_source_image(tinted)
        self.changes.clear()
        self.assertTrue(self.panel.apply_restore_faded())
        shown = _shown_values(self.panel)
        self.assertEqual(shown["midtones"], [0.0, 0.0, 0.0])
        self.assertEqual(shown["shadows"], [0.0, 0.0, 0.0])
        self.assertEqual(shown["highlights"], [0.0, 0.0, 0.0])
        self.assertTrue(shown["preserve"])
        self.assertNotIn(
            "color_balance", [op["op"] for op in self.panel.get_recipe().ops]
        )
        self.assertEqual(len(self.changes), 1)

    def test_a_single_colour_reports_nothing_to_change(self):
        kept = Recipe(ops=[{"op": "saturation", "v": 1, "saturation": -0.3}])
        self.panel.set_recipe(kept)
        self.panel.set_source_image(Image.new("RGB", (16, 16), (90, 120, 60)))
        self.assertTrue(self.panel.apply_restore_faded())
        self.assertEqual(self.changes, [])
        self.assertEqual(
            self.panel.restore_row.get_subtitle(), panel_module.RESTORE_NOTHING_SUBTITLE
        )
        self.assertEqual(self.panel.get_recipe().ops, kept.ops)

    def test_failure_is_reported_and_changes_nothing(self):
        self.panel.set_source_image(self.faded)
        with mock.patch.object(
            panel_module.auto, "restore_faded_for_recipe", side_effect=ValueError("boom")
        ):
            self.assertFalse(self.panel.apply_restore_faded())
        self.assertEqual(self.changes, [])
        self.assertEqual(self.panel.get_recipe().ops, [])
        self.assertEqual(
            self.panel.restore_row.get_subtitle(),
            panel_module.RESTORE_FAILED_SUBTITLE.format(message="boom"),
        )
        self.assertTrue(self.panel.restore_button.get_sensitive())

    def test_a_settings_change_while_measuring_drops_the_run(self):
        jobs = []
        panel = self.make_panel(jobs=jobs)
        changes = []
        panel.connect("changed", lambda _p: changes.append(1))
        panel.set_source_image(self.faded)
        self.assertTrue(panel.apply_restore_faded())
        self.assertEqual(len(jobs), 1)
        # One measurement at a time: both buttons wait.
        self.assertFalse(panel.restore_button.get_sensitive())
        self.assertFalse(panel.auto_button.get_sensitive())
        self.assertEqual(
            panel.restore_row.get_subtitle(), panel_module.AUTO_MEASURING_SUBTITLE
        )
        panel._on_tool_changed()  # the user edits a setting meanwhile
        self.assertEqual(
            panel.restore_row.get_subtitle(), panel_module.RESTORE_CANCELLED_SUBTITLE
        )
        self.assertTrue(panel.restore_button.get_sensitive())
        self.assertTrue(panel.auto_button.get_sensitive())
        del changes[:]
        jobs[0]()  # the stale run finishes late
        self.assertEqual(changes, [])
        self.assertEqual(panel.get_recipe().ops, [])

    def test_a_new_image_while_measuring_drops_the_run(self):
        jobs = []
        panel = self.make_panel(jobs=jobs)
        panel.set_source_image(self.faded)
        panel.apply_restore_faded()
        panel.set_source_image(reference_image())
        self.assertEqual(
            panel.restore_row.get_subtitle(), panel_module.RESTORE_CANCELLED_SUBTITLE
        )
        self.assertEqual(panel.auto_row.get_subtitle(), panel_module.AUTO_ROW_SUBTITLE)
        jobs[0]()
        self.assertEqual(panel.get_recipe().ops, [])

    def test_auto_tone_still_works_beside_it(self):
        self.panel.set_source_image(self.faded)
        self.assertTrue(self.panel.apply_auto_tone())
        self.assertTrue(self.panel.apply_restore_faded())
        self.assertEqual(len(self.changes), 2)
        by_id = {op["op"]: op for op in self.panel.get_recipe().ops}
        # Restore measured after Auto's levels and kept them.
        self.assertIn("levels", by_id)
        expected = auto.restore_faded_for_recipe(
            self.faded, Recipe(ops=[by_id["levels"]])
        )
        self.assertEqual(by_id["curves"]["r"], expected["curves"]["r"])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class RestoreEditPaneTests(_DisplayTestCase):
    """A real Edit pane, a real worker thread: values visible, one undo step."""

    def setUp(self):
        from tests.test_preview_seam import stub_scanner_probes

        stub_scanner_probes(self)  # this test pumps the main loop
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # The histogram count and the last live render land here, never
        # in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)

    def _pump_until(self, condition, seconds=15):
        from gi.repository import GLib

        context = GLib.MainContext.default()
        deadline = time.monotonic() + seconds
        while not condition() and time.monotonic() < deadline:
            context.iteration(False)
        return condition()

    def test_click_shows_the_values_in_their_tools_as_one_undo_step(self):
        from studio.ui.edit_page import EditPage

        path = self.tmp / "faded.tiff"
        fade(reference_image()).save(path, format="TIFF")
        before = path.read_bytes()
        page = EditPage(presets_dir=self.tmp / "presets")
        page.open_files([str(path)])
        doc = page._docs[str(path)]
        self.assertTrue(self._pump_until(lambda: doc["base"] is not None), "never loaded")
        panel = page._panel
        self.assertTrue(panel.restore_button.get_sensitive())
        self.assertFalse(doc["history"].can_undo)

        changes = []
        panel.connect("changed", lambda _p: changes.append(1))
        panel.restore_button.emit("clicked")
        self.assertTrue(
            self._pump_until(lambda: changes and page._edit_timer is None),
            "the restoration never landed",
        )
        self._pump_until(lambda: False, seconds=0.3)  # nothing else may follow
        self.assertEqual(len(changes), 1)

        expected = auto.restore_faded_for_recipe(doc["base"], Recipe())
        shown = _shown_values(panel)
        self.assertEqual(shown["curves"], expected["curves"])
        self.assertEqual(shown["midtones"], expected["color_balance"]["midtones"])
        self.assertAlmostEqual(
            shown["saturation"], expected["saturation"]["saturation"], places=6
        )
        self.assertGreater(shown["saturation"], 0.0)

        # Exactly one undo step: undo returns to the untouched recipe.
        self.assertTrue(doc["history"].can_undo)
        self.assertTrue(page.undo())
        self.assertFalse(doc["history"].can_undo)
        self.assertEqual(page._panel.get_recipe().ops, [])
        self.assertTrue(page.redo())
        self.assertEqual(_shown_values(page._panel)["curves"], expected["curves"])
        # Originals are never modified.
        self.assertEqual(path.read_bytes(), before)

    def test_a_grey_file_greys_the_button_out(self):
        from studio.ui.edit_page import EditPage

        grey = self.tmp / "bw.tiff"
        Image.linear_gradient("L").resize((32, 24)).save(grey)
        before = grey.read_bytes()
        page = EditPage(presets_dir=self.tmp / "presets")
        page.open_files([str(grey)])
        doc = page._docs[str(grey)]
        self.assertTrue(self._pump_until(lambda: doc["base"] is not None), "never loaded")
        self.assertFalse(page._panel.restore_button.get_sensitive())
        self.assertEqual(
            page._panel.restore_button.get_tooltip_text(),
            panel_module.RESTORE_SINGLE_BAND_TOOLTIP,
        )
        self.assertEqual(grey.read_bytes(), before)


if GTK_AVAILABLE:
    from tests.test_preview_seam import _SidecarWindowCase
else:  # pragma: no cover - the class is skipped without GTK anyway
    _SidecarWindowCase = unittest.TestCase


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class RestorePreviewWindowTests(_SidecarWindowCase):
    """The same row in the Preview window: live preview, and the scan applies it."""

    def test_restore_reaches_the_live_preview_and_the_exposure(self):
        window = self.make_window()
        panel = window._adjust_panel
        panel._auto_runner._start_worker = _run_inline
        panel._auto_runner._post = _post_inline
        # The sky: its top-left corner, which the exposure box measures,
        # is muted enough by the fade to get a saturation lift.
        window._preview_image = fade(sky_image()).resize((600, 300))
        window._update_exposure_settings()
        self.assertTrue(panel.restore_button.get_sensitive())
        with mock.patch.object(window, "_request_live_preview") as live:
            panel.restore_button.emit("clicked")
        self.assertTrue(live.called)
        shown = {op["op"]: op for op in panel.get_recipe().ops}
        self.assertIn("curves", shown)
        self.assertIn("saturation", shown)
        exposure = window._canvas.exposures[0]
        # The six legacy keys stay as they were; the restoration travels
        # in the exposure's extra ops, so a scan applies what the live
        # preview shows (issue #158).
        for key in ("curves", "color_balance", "saturation"):
            self.assertNotIn(key, exposure)
        scanned = {
            op["op"]: op for op in recipe_module.exposure_full_recipe(exposure).ops
        }
        for op_id in ("curves", "saturation"):
            self.assertEqual(scanned[op_id], shown[op_id])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ManualStringsTests(unittest.TestCase):
    """docs/USER_MANUAL.md quotes every Restore faded colour string verbatim."""

    def test_every_ui_string_is_in_the_manual(self):
        manual = " ".join(
            (REPO_ROOT / "docs" / "USER_MANUAL.md").read_text(encoding="utf-8").split()
        )
        strings = [
            panel_module.RESTORE_ROW_TITLE,
            panel_module.RESTORE_ROW_SUBTITLE,
            panel_module.RESTORE_BUTTON_LABEL,
            panel_module.RESTORE_TOOLTIP,
            panel_module.RESTORE_NO_SOURCE_TOOLTIP,
            panel_module.RESTORE_SINGLE_BAND_TOOLTIP,
            panel_module.RESTORE_FAILED_SUBTITLE.split("{")[0].strip(),
            panel_module.RESTORE_CANCELLED_SUBTITLE,
            panel_module.RESTORE_NOTHING_SUBTITLE,
        ]
        for text in strings:
            with self.subTest(text=text):
                self.assertIn(" ".join(text.split()), manual)


if __name__ == "__main__":
    unittest.main()
