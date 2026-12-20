"""Issue #82 (PAR-15): global colour — colour balance and saturation.

Headless and scanner-free (the panel tests skip without a display,
like ``tests/test_adjust_panel.py``). Covers:

- the registry seam: both ops at version 1 in canonical order, their
  labels, and NEITHER offers ``lut()`` — both are cross-channel, so
  ``studio.render`` breaks its LUT run and calls ``apply_pil``
  (verified through ``render``, ``render_proxy`` and the high-bit
  refusal that names the op);
- identity at 0 for both ops (acceptance criterion 1) on RGB and "L"
  input, with the input image and the params dict never touched;
- neutral greys stay neutral under saturation AND vibrance —
  byte-exact (acceptance criterion 2);
- a full-strength shadow shift moves highlights by no more than the
  tolerance THIS TEST states, while shadows do move (acceptance
  criterion 3); the symmetric test pins the highlight window's other
  end;
- ``preserve_luminosity`` holds Rec.601 luminance within 2 levels on
  moderate patches, and the same shift without the flag moves it by at
  least 5 levels;
- the vibrance weighting of the op's docstring — weight ``(1 − S)``
  with ``S`` the pixel's HSV saturation — checked numerically;
- the ValueError contract, driven from each op's ``PARAMS``;
- ``PARAMS`` declared cleanly, one row per parameter, so issue #87's
  numeric introspection can generate controls by construction;
- the panel tools (GUI): registration in ``TOOL_CLASSES``, the slider
  round trip, identity → no op, exactly one ``changed`` per slider
  move, and ``set_recipe`` emitting nothing.

Originals are never modified: a TIFF's SHA-256 is compared before and
after both ops run against it. No scanner and no installed converter
is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/82

Run from the repo root:

    python3 -m unittest tests.test_color_ops -v
"""

import hashlib
import os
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
from studio.ops import color_balance, saturation  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Acceptance criterion 3's tolerance — stated here, by this test: a
#: full-strength shadow shift moves a highlight pixel (luma >= 235) by
#: NO MORE THAN ONE level per channel. The smooth (1 − t)² shadow
#: window is <= 0.0061 over that band, so the shift rounds to 0..1
#: levels. Both ``preserve_luminosity`` settings are checked.
HIGHLIGHT_TOLERANCE = 1
HIGHLIGHT_MIN_LUMA = 235


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-color-ops-", dir=_SCRATCH_BASE)).resolve()


def grey_ramp(height=4):
    """A 256-wide RGB ramp: column x is the neutral grey (x, x, x)."""
    band = Image.new("L", (256, height))
    band.putdata(list(range(256)) * height)
    return Image.merge("RGB", (band, band, band))


def scene_rgb(size=(48, 32)):
    """A small colour scene with exact neutral greys embedded in it."""
    width, height = size
    image = Image.new("RGB", size)
    pixels = []
    for y in range(height):
        for x in range(width):
            pixels.append(
                (
                    (x * 5) % 256,
                    (y * 7) % 256,
                    (x * 3 + y * 2) % 256,
                )
            )
    image.putdata(pixels)
    px = image.load()
    for x in range(4, 12):
        px[x, 0] = (128, 128, 128)   # exact neutrals embedded in colour
        px[x, 1] = (0, 0, 0)
        px[x, 2] = (255, 255, 255)
    return image


def mixed_image():
    """Greys, fully saturated primaries and muted colours, in one row.

    Returns ``(image, grey_count)``: the first ``grey_count`` pixels
    are neutral greys, then six S = 1 primaries, then the muted ones.
    """
    greys = [(value, value, value) for value in (0, 1, 64, 128, 200, 254, 255)]
    colours = [
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 0),
        (0, 255, 255),
        (255, 0, 255),
        (140, 130, 120),
        (200, 100, 100),
        (90, 140, 190),
    ]
    pixels = greys + colours
    image = Image.new("RGB", (len(pixels), 1))
    image.putdata(pixels)
    return image, len(greys)


def luminance(pixel):
    """Pillow's Rec.601 "L" value of one RGB pixel (the op's own luma)."""
    return Image.new("RGB", (1, 1), pixel).convert("L").getpixel((0, 0))


def chroma(pixel):
    return max(pixel) - min(pixel)


def luma(pixel):
    """Rec.601 brightness, the value the saturation op keeps."""
    return 0.299 * pixel[0] + 0.587 * pixel[1] + 0.114 * pixel[2]


def _gtk_available():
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


class RegistryTests(unittest.TestCase):
    """The registry seam: ids, order, labels, versions, no lut()."""

    def test_both_ops_are_registered_in_canonical_order(self):
        self.assertIs(ops.get("color_balance"), color_balance)
        self.assertIs(ops.get("saturation"), saturation)
        order = ops.CANONICAL_ORDER
        self.assertLess(order.index("levels"), order.index("color_balance"))
        self.assertLess(order.index("color_balance"), order.index("saturation"))
        self.assertLess(order.index("saturation"), order.index("grain"))

    def test_labels_and_versions_are_pinned(self):
        self.assertEqual(color_balance.LABEL, "colour balance")
        self.assertEqual(saturation.LABEL, "saturation")
        # P4: additive params, no version bump — existing recipes keep rendering.
        self.assertEqual(color_balance.VERSION, 1)
        self.assertEqual(saturation.VERSION, 1)
        self.assertEqual(
            ops.step_labels(
                [
                    {"op": "color_balance", "v": 1},
                    {"op": "saturation", "v": 1},
                ]
            ),
            ["colour balance", "saturation"],
        )

    def test_neither_op_offers_a_lut(self):
        """Cross-channel: no lut(), so a LUT run stops and apply_pil runs."""
        self.assertFalse(hasattr(color_balance, "lut"))
        self.assertFalse(hasattr(saturation, "lut"))

    def test_params_declare_cleanly_for_numeric_introspection(self):
        """One clean PARAMS row per parameter (issue #87 reads these)."""
        self.assertEqual(
            [(p.name, p.kind, p.lo, p.hi) for p in color_balance.PARAMS],
            [
                ("shadows", "number3", -100.0, 100.0),
                ("midtones", "number3", -100.0, 100.0),
                ("highlights", "number3", -100.0, 100.0),
                ("preserve_luminosity", "bool", None, None),
            ],
        )
        self.assertEqual(
            [(p.name, p.kind, p.lo, p.hi) for p in saturation.PARAMS],
            [
                ("saturation", "number", -1.0, 1.0),
                ("vibrance", "number", 0.0, 1.0),
            ],
        )
        self.assertEqual(
            [p.default for p in color_balance.PARAMS],
            [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], True],
        )
        self.assertEqual([p.default for p in saturation.PARAMS], [0.0, 0.0])
        self.assertEqual(
            list(color_balance.validate({})), [p.name for p in color_balance.PARAMS]
        )
        self.assertEqual(
            list(saturation.validate({})), [p.name for p in saturation.PARAMS]
        )

    def test_apply_ops_runs_them_in_canonical_order(self):
        image = scene_rgb()
        before = image.tobytes()
        out, steps = ops.apply_ops(
            image,
            [
                {"op": "color_balance", "v": 1, "shadows": [40, 0, -20]},
                {"op": "saturation", "v": 1, "saturation": 0.3},
            ],
        )
        self.assertEqual(steps, ["colour balance", "saturation"])
        self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)


class ColorBalanceTests(unittest.TestCase):
    """Acceptance criteria 1 and 3, the windows and preserve_luminosity."""

    def test_identity_at_zero(self):
        """Criterion 1: identity at 0, whatever preserve_luminosity says."""
        for params in ({}, {"preserve_luminosity": False}):
            self.assertTrue(color_balance.is_identity(params))
        self.assertFalse(color_balance.is_identity({"shadows": [0, 0, 1]}))
        for source in (scene_rgb(), scene_rgb().convert("L"), grey_ramp()):
            out = color_balance.apply_pil(source, {})
            self.assertIsNot(out, source)
            self.assertEqual(out.mode, source.mode)
            self.assertEqual(out.size, source.size)
            self.assertEqual(out.tobytes(), source.tobytes())

    def test_value_error_contract(self):
        image = scene_rgb()
        bad_params = [
            "not a dict",
            None,
            {"bogus": 1},
            {"shadows": [101, 0, 0]},
            {"shadows": [0, 0, -101]},
            {"shadows": [0, 0]},
            {"shadows": [0, 0, 0, 0]},
            {"shadows": "abc"},
            {"shadows": None},
            {"shadows": 5},
            {"shadows": [True, 0, 0]},
            {"shadows": [float("nan"), 0, 0]},
            {"midtones": [0, -101, 0]},
            {"highlights": [0, 0, 101]},
            {"preserve_luminosity": 1},
            {"preserve_luminosity": "true"},
            {"preserve_luminosity": None},
        ]
        for params in bad_params:
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    color_balance.validate(params)
                with self.assertRaises(ValueError):
                    color_balance.is_identity(params)
                with self.assertRaises(ValueError):
                    color_balance.apply_pil(image, params)

    def test_full_shadow_shift_moves_highlights_within_the_stated_tolerance(self):
        """Acceptance criterion 3, with the tolerance stated here.

        A full-strength shadow shift — ``shadows = [100, 0, 0]``,
        midtones and highlights 0 — moves a highlight pixel (luma
        >= HIGHLIGHT_MIN_LUMA) by AT MOST HIGHLIGHT_TOLERANCE levels
        per channel, while the shadows themselves move by at least 50
        levels, so the smooth luminance window is doing the work and
        the whole image is not simply skipped. Both
        ``preserve_luminosity`` settings are checked.
        """
        ramp = grey_ramp()
        source = ramp.load()
        for preserve in (True, False):
            out = color_balance.apply_pil(
                ramp,
                {
                    "shadows": [100, 0, 0],
                    "midtones": [0, 0, 0],
                    "highlights": [0, 0, 0],
                    "preserve_luminosity": preserve,
                },
            )
            shifted = out.load()
            for value in range(HIGHLIGHT_MIN_LUMA, 256):
                for channel in range(3):
                    moved = abs(
                        shifted[value, 0][channel] - source[value, 0][channel]
                    )
                    self.assertLessEqual(
                        moved,
                        HIGHLIGHT_TOLERANCE,
                        f"preserve={preserve} luma={value} channel={channel}: "
                        f"{source[value, 0]} -> {shifted[value, 0]}",
                    )
            # Measured across the dark end, not at pure black alone: with
            # preserve_luminosity on, black itself stays black (PR #153
            # review), while the greys just above it take the tint.
            shadow_move = max(
                abs(shifted[x, 0][c] - source[x, 0][c])
                for x in range(1, 64)
                for c in range(3)
            )
            self.assertGreaterEqual(
                shadow_move, 50, f"preserve={preserve}: shadows must move"
            )

    def test_full_highlight_shift_leaves_shadows_alone(self):
        """The symmetric pin: the t² highlight window is <= 0.0035 at
        luma <= 15, so a full highlight shift leaves the shadow end
        within the same one-level tolerance, while a mid-highlight
        pixel moves by more than 20 levels.
        """
        ramp = grey_ramp()
        source = ramp.load()
        for preserve in (True, False):
            out = color_balance.apply_pil(
                ramp,
                {
                    "shadows": [0, 0, 0],
                    "midtones": [0, 0, 0],
                    "highlights": [100, 0, 0],
                    "preserve_luminosity": preserve,
                },
            )
            shifted = out.load()
            for value in range(0, 16):
                for channel in range(3):
                    moved = abs(
                        shifted[value, 0][channel] - source[value, 0][channel]
                    )
                    self.assertLessEqual(
                        moved,
                        HIGHLIGHT_TOLERANCE,
                        f"preserve={preserve} luma={value} channel={channel}: "
                        f"{source[value, 0]} -> {shifted[value, 0]}",
                    )
            highlight_move = max(
                abs(shifted[200, 0][c] - source[200, 0][c]) for c in range(3)
            )
            self.assertGreater(
                highlight_move, 20, f"preserve={preserve}: highlights must move"
            )

    def test_preserve_luminosity_holds_luminance(self):
        """With the flag on, moderate patches keep their Rec.601
        luminance within TWO levels (projection plus 8-bit rounding);
        the same shift with the flag off moves luminance by at least
        FIVE — so the flag does real work.
        """
        patches = [
            (100, 100, 100),
            (80, 120, 160),
            (160, 120, 80),
            (120, 100, 140),
            (60, 90, 120),
        ]
        image = Image.new("RGB", (len(patches), 1))
        image.putdata(patches)
        deltas = {"kept": [], "dropped": []}
        for key, preserve in (("kept", True), ("dropped", False)):
            out = color_balance.apply_pil(
                image,
                {"shadows": [60, 0, 0], "preserve_luminosity": preserve},
            )
            for index, patch in enumerate(patches):
                before = luminance(patch)
                after = luminance(out.getpixel((index, 0)))
                deltas[key].append(after - before)
        for delta in deltas["kept"]:
            self.assertLessEqual(abs(delta), 2, deltas["kept"])
        self.assertGreaterEqual(max(deltas["dropped"]), 5, deltas["dropped"])

    def test_preserve_luminosity_keeps_black_and_white(self):
        """PR #153 review: with the flag on, a full shadow shift leaves
        black black and a full highlight shift leaves white white,
        because the brightness the clamp cuts off is handed back. With
        the flag off they still take the tint.
        """
        cases = (
            ((0, 0, 0), {"shadows": [100, 0, 0]}),
            ((0, 0, 0), {"shadows": [-100, 100, -100]}),
            ((255, 255, 255), {"highlights": [0, 0, -100]}),
            ((255, 255, 255), {"highlights": [-100, 100, 100]}),
        )
        for pixel, params in cases:
            with self.subTest(pixel=pixel, params=params):
                image = Image.new("RGB", (1, 1), pixel)
                kept = color_balance.apply_pil(
                    image, {**params, "preserve_luminosity": True}
                )
                self.assertEqual(kept.getpixel((0, 0)), pixel)
                tinted = color_balance.apply_pil(
                    image, {**params, "preserve_luminosity": False}
                )
                self.assertNotEqual(tinted.getpixel((0, 0)), pixel)

    def test_preserve_luminosity_holds_brightness_across_a_ramp(self):
        """Every grey of a full ramp keeps its brightness within one
        level under strong shifts in every range, clipped or not. Luz's
        three review samples are pinned: (20, 20, 20) lands where her
        prototype put it; the other two moved when the brightness came
        out along the grey axis (PR #153 probe), and now keep the hue of
        the shift — (153, 116, 126) became (150, 119, 119) and
        (238, 245, 130) became (242, 242, 138).
        """
        ramp = grey_ramp()
        for params in (
            {"shadows": [100, 0, 0]},
            {"highlights": [0, 0, -100]},
            {"midtones": [-80, 60, 40]},
            {"shadows": [-100, 100, -100], "highlights": [100, -100, 100]},
        ):
            with self.subTest(params=params):
                out = color_balance.apply_pil(ramp, params)
                for before, after in zip(ramp.getdata(), out.getdata()):
                    self.assertLessEqual(
                        abs(luminance(after) - luminance(before)), 1.0, (before, after)
                    )
        samples = (
            ((20, 20, 20), {"shadows": [100, 0, 0]}, (67, 0, 0)),
            ((128, 128, 128), {"shadows": [100, 0, 0]}, (150, 119, 119)),
            ((230, 230, 230), {"highlights": [0, 0, -100]}, (242, 242, 138)),
        )
        for pixel, params, expected in samples:
            with self.subTest(pixel=pixel):
                out = color_balance.apply_pil(Image.new("RGB", (1, 1), pixel), params)
                self.assertEqual(out.getpixel((0, 0)), expected)

    def test_preserve_luminosity_leaves_a_neutral_push_alone(self):
        """PR #153 probe: an equal push on all three axes is pure
        brightness, so with the flag on every grey of a ramp stays
        exactly as it was (the first draft turned grey 50 purple,
        (77, 24, 111)). With the flag off the greys stay grey but
        brighten or darken.
        """
        ramp = grey_ramp()
        for name in ("shadows", "midtones", "highlights"):
            for value in (100, -60):
                params = {name: [value, value, value]}
                with self.subTest(params=params):
                    kept = color_balance.apply_pil(
                        ramp, {**params, "preserve_luminosity": True}
                    )
                    self.assertEqual(kept.tobytes(), ramp.tobytes())
                    moved = color_balance.apply_pil(
                        ramp, {**params, "preserve_luminosity": False}
                    )
                    for pixel in moved.getdata():
                        self.assertEqual(pixel[0], pixel[1], pixel)
                        self.assertEqual(pixel[1], pixel[2], pixel)
                    self.assertNotEqual(moved.tobytes(), ramp.tobytes())

    def test_preserve_luminosity_keeps_the_hue_of_a_single_axis_shift(self):
        """PR #153 probe: a one-axis shift on a grey moves only along
        that axis's hue — the other two channels stay equal — instead of
        picking up a second hue (midtones Cyan–Red +50 on grey 128 gave
        the magenta-red (179, 103, 123)).
        """
        grey = Image.new("RGB", (1, 1), (128, 128, 128))
        cases = (
            ({"midtones": [50, 0, 0]}, 0, 1),
            ({"midtones": [-50, 0, 0]}, 0, -1),
            ({"midtones": [0, 50, 0]}, 1, 1),
            ({"midtones": [0, 0, -50]}, 2, -1),
            ({"shadows": [0, -80, 0]}, 1, -1),
            ({"highlights": [0, 0, 80]}, 2, 1),
        )
        for params, axis, sign in cases:
            with self.subTest(params=params):
                pixel = color_balance.apply_pil(grey, params).getpixel((0, 0))
                others = [pixel[c] for c in range(3) if c != axis]
                self.assertEqual(others[0], others[1], pixel)
                self.assertGreater(sign * (pixel[axis] - 128), 0, pixel)
                self.assertLessEqual(abs(luminance(pixel) - 128), 1.0, pixel)
        self.assertEqual(
            color_balance.apply_pil(grey, {"midtones": [50, 0, 0]}).getpixel((0, 0)),
            (173, 109, 109),
        )

    def test_l_mode_is_returned_unchanged(self):
        """An "L" input has no chroma to rebalance: an equal copy."""
        source = scene_rgb().convert("L")
        for params in ({}, {"shadows": [100, -100, 50]}):
            out = color_balance.apply_pil(source, params)
            self.assertIsNot(out, source)
            self.assertEqual(out.mode, "L")
            self.assertEqual(out.tobytes(), source.tobytes())

    def test_input_image_and_params_are_never_modified(self):
        image = scene_rgb()
        before = image.tobytes()
        params = {
            "shadows": [50, -30, 10],
            "midtones": [0, 0, 0],
            "highlights": [0, 0, 0],
            "preserve_luminosity": False,
        }
        snapshot = repr(params)
        out = color_balance.apply_pil(image, params)
        self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)
        self.assertEqual(repr(params), snapshot)


class SaturationTests(unittest.TestCase):
    """Acceptance criteria 1 and 2, plus the vibrance weighting."""

    def test_identity_at_zero(self):
        """Criterion 1: identity at 0 for both parameters."""
        self.assertTrue(saturation.is_identity({}))
        self.assertTrue(saturation.is_identity({"saturation": 0, "vibrance": 0}))
        self.assertFalse(saturation.is_identity({"saturation": 0.1}))
        self.assertFalse(saturation.is_identity({"vibrance": 0.1}))
        for source in (scene_rgb(), scene_rgb().convert("L"), grey_ramp()):
            out = saturation.apply_pil(source, {})
            self.assertIsNot(out, source)
            self.assertEqual(out.mode, source.mode)
            self.assertEqual(out.size, source.size)
            self.assertEqual(out.tobytes(), source.tobytes())

    def test_value_error_contract(self):
        image = scene_rgb()
        bad_params = [
            "not a dict",
            None,
            {"bogus": 1},
            {"saturation": 1.5},
            {"saturation": -1.5},
            {"saturation": True},
            {"saturation": "1"},
            {"saturation": None},
            {"saturation": float("nan")},
            {"saturation": float("inf")},
            {"vibrance": -0.1},
            {"vibrance": 1.01},
            {"vibrance": True},
            {"vibrance": None},
            {"vibrance": float("-inf")},
        ]
        for params in bad_params:
            with self.subTest(params=params):
                with self.assertRaises(ValueError):
                    saturation.validate(params)
                with self.assertRaises(ValueError):
                    saturation.is_identity(params)
                with self.assertRaises(ValueError):
                    saturation.apply_pil(image, params)

    def test_neutral_greys_stay_neutral_under_both_parameters(self):
        """Acceptance criterion 2: neutral greys stay neutral under
        saturation AND vibrance — byte-exact on a full grey ramp
        (S = 0 maps to S' = 0 whatever the parameters are), and greys
        embedded in a colour scene stay exactly on the grey axis.
        """
        ramp = grey_ramp()
        for params in (
            {"saturation": 1.0},
            {"saturation": -1.0},
            {"vibrance": 1.0},
            {"saturation": 0.7, "vibrance": 0.4},
            {"saturation": -0.4, "vibrance": 1.0},
        ):
            with self.subTest(params=params):
                out = saturation.apply_pil(ramp, params)
                self.assertEqual(out.tobytes(), ramp.tobytes())
        scene = scene_rgb()
        out = saturation.apply_pil(scene, {"saturation": 0.6, "vibrance": 0.6})
        source = scene.load()
        shifted = out.load()
        for y in range(scene.size[1]):
            for x in range(scene.size[0]):
                before = source[x, y]
                if before[0] == before[1] == before[2]:
                    self.assertEqual(shifted[x, y], before, (x, y))

    def test_full_desaturation_neutralises_every_pixel(self):
        out = saturation.apply_pil(scene_rgb(), {"saturation": -1.0})
        shifted = out.load()
        for y in range(out.size[1]):
            for x in range(out.size[0]):
                red, green, blue = shifted[x, y]
                self.assertEqual(red, green, (x, y))
                self.assertEqual(green, blue, (x, y))

    def test_saturation_scales_chroma_and_keeps_brightness_and_hue(self):
        """Saturation +1 grows chroma (never shrinks it) and keeps each
        pixel's Rec.601 brightness within rounding: the colour scales
        around Y, and Y itself does not move. The channels' order (the
        hue) is kept.
        """
        image, grey_count = mixed_image()
        out = saturation.apply_pil(image, {"saturation": 1.0})
        source = image.load()
        shifted = out.load()
        for index in range(image.size[0]):
            before = source[index, 0]
            after = shifted[index, 0]
            self.assertLessEqual(abs(luma(after) - luma(before)), 0.5, (before, after))
            self.assertGreaterEqual(chroma(after), chroma(before), (before, after))
            # Hue: the channels keep their order from darkest to brightest.
            self.assertEqual(
                sorted(range(3), key=lambda ch: (before[ch], ch)),
                sorted(range(3), key=lambda ch: (after[ch], ch)),
                (before, after),
            )
        self.assertGreater(chroma(shifted[grey_count + 7, 0]), 0)

    def test_full_desaturation_keeps_brightness(self):
        """PR #153 review: −1 gives a grey at the pixel's own brightness,
        as in SilverFast and Lightroom, never a brighter one. Pure blue
        (brightness 29) and pure red (76) used to turn white.
        """
        cases = {
            (0, 0, 255): 29,
            (255, 0, 0): 76,
            (0, 255, 0): 150,
            (200, 100, 100): 130,
        }
        for pixel, grey in cases.items():
            with self.subTest(pixel=pixel):
                image = Image.new("RGB", (1, 1), pixel)
                out = saturation.apply_pil(image, {"saturation": -1.0})
                self.assertEqual(out.getpixel((0, 0)), (grey, grey, grey))
                self.assertEqual(grey, image.convert("L").getpixel((0, 0)))
        half = saturation.apply_pil(
            Image.new("RGB", (1, 1), (0, 0, 255)), {"saturation": -0.5}
        ).getpixel((0, 0))
        self.assertLessEqual(abs(luma(half) - 29.07), 0.5, half)
        self.assertLess(max(half), 255, "a muted blue must not brighten")

    def test_vibrance_weight_is_one_minus_s(self):
        """The docstring's weighting, checked numerically.

        The fixture pixel (200, 100, 100) has HSV saturation S = 0.5
        exactly, so its colour must scale around its brightness Y by
        k = 1 + saturation + vibrance × (1 − S): 1.5 at vibrance 1,
        1.25 at vibrance 0.5, and 1.75 for saturation 0.5 + vibrance
        0.5 (all below this pixel's 0..255 ceiling of about 1.78).
        """
        pixel = (200, 100, 100)
        y = luma(pixel)
        image = Image.new("RGB", (1, 1), pixel)
        cases = [
            ({"vibrance": 1.0}, 1.5),
            ({"vibrance": 0.5}, 1.25),
            ({"saturation": 0.5, "vibrance": 0.5}, 1.75),
        ]
        for params, expected_k in cases:
            with self.subTest(params=params):
                out = saturation.apply_pil(image, params).getpixel((0, 0))
                self.assertAlmostEqual((out[0] - y) / (pixel[0] - y), expected_k, delta=0.01)
                self.assertLessEqual(abs(luma(out) - y), 0.5, out)
                self.assertGreater(out[0], out[1])
                self.assertEqual(out[1], out[2], out)

    def test_vibrance_protects_fully_saturated_pixels(self):
        """Weight (1 − S) = 0 at S = 1: primaries come back
        byte-identical under a full vibrance boost, while a muted
        patch gains chroma.
        """
        image, grey_count = mixed_image()
        out = saturation.apply_pil(
            image, {"vibrance": 1.0, "saturation": 0.4}
        )
        source = image.load()
        shifted = out.load()
        for offset in range(6):   # the six S = 1 primaries
            index = grey_count + offset
            self.assertEqual(shifted[index, 0], source[index, 0], index)
        muted = grey_count + 6   # (140, 130, 120): S = 20/140
        self.assertGreater(chroma(shifted[muted, 0]), chroma(source[muted, 0]))

    def test_l_mode_is_returned_unchanged(self):
        """Every pixel of an "L" image is neutral, so S never moves:
        an equal copy comes back on a NEW image.
        """
        source = scene_rgb().convert("L")
        for params in ({"saturation": 1.0}, {"vibrance": 1.0}, {"saturation": -1.0}):
            out = saturation.apply_pil(source, params)
            self.assertIsNot(out, source)
            self.assertEqual(out.mode, "L")
            self.assertEqual(out.tobytes(), source.tobytes())

    def test_input_image_and_params_are_never_modified(self):
        image = scene_rgb()
        before = image.tobytes()
        params = {"saturation": 0.5, "vibrance": 0.5}
        snapshot = repr(params)
        out = saturation.apply_pil(image, params)
        self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)
        self.assertEqual(repr(params), snapshot)


class IdentityWorkModeTests(unittest.TestCase):
    """PR #153 review: identity returns the same mode as a real setting.

    "L" and "RGB" keep their mode at identity; any other mode (here
    RGBA) comes back as the input converted to RGB, exactly what a
    non-zero setting returns, on a NEW image (the #209 op contract).
    """

    def test_identity_on_rgba_returns_rgb_for_both_ops(self):
        rgba = scene_rgb().convert("RGBA")
        rgba.putalpha(128)
        for module, params in (
            (color_balance, {}),
            (color_balance, {"preserve_luminosity": False}),
            (saturation, {}),
        ):
            with self.subTest(op=module.ID, params=params):
                out = module.apply_pil(rgba, params)
                self.assertIsNot(out, rgba)
                self.assertEqual(out.mode, "RGB")
                self.assertEqual(out.tobytes(), rgba.convert("RGB").tobytes())
                self.assertEqual(rgba.mode, "RGBA")  # the input is untouched

    def test_identity_keeps_l_and_rgb(self):
        for image in (scene_rgb(), grey_ramp().convert("L")):
            for module in (color_balance, saturation):
                with self.subTest(op=module.ID, mode=image.mode):
                    out = module.apply_pil(image, {})
                    self.assertIsNot(out, image)
                    self.assertEqual(out.mode, image.mode)
                    self.assertEqual(out.tobytes(), image.tobytes())


class RowStripTests(unittest.TestCase):
    """PR #153 review: strips of rows give the whole-image bytes.

    The float paths ran on the whole image at once (2.7 GB at 24 MP);
    they now run strip by strip. ``STRIP_ROWS`` is shrunk to 7 so the
    32-row scene needs five strips, the last one ragged (4 rows).
    """

    CASES = (
        (color_balance, {"shadows": [70, -40, 20], "highlights": [0, 10, -60]}),
        (
            color_balance,
            {"shadows": [70, -40, 20], "highlights": [0, 10, -60],
             "preserve_luminosity": False},
        ),
        (saturation, {"saturation": 0.6, "vibrance": 0.8}),
        (saturation, {"saturation": -0.7}),
    )

    def test_strips_give_the_whole_image_bytes(self):
        from studio.ops import _rows

        scene = scene_rgb()
        self.assertEqual(scene.size[1] % 7, 4)  # a ragged last strip
        for module, params in self.CASES:
            with self.subTest(op=module.ID, params=params):
                with mock.patch.object(_rows, "STRIP_ROWS", 10**6):
                    whole = module.apply_pil(scene, params)
                with mock.patch.object(_rows, "STRIP_ROWS", 7):
                    strips = module.apply_pil(scene, params)
                self.assertEqual(strips.mode, whole.mode)
                self.assertEqual(strips.size, whole.size)
                self.assertEqual(strips.tobytes(), whole.tobytes())
                self.assertNotEqual(whole.tobytes(), scene.tobytes())

    def test_the_float_paths_really_run_in_strips(self):
        from studio.ops import _rows

        scene = scene_rgb()
        for module, name, params in (
            (color_balance, "_preserved", {"shadows": [70, -40, 20]}),
            (saturation, "_saturated", {"saturation": 0.6}),
        ):
            with self.subTest(op=module.ID):
                with mock.patch.object(_rows, "STRIP_ROWS", 7), mock.patch.object(
                    module, name, wraps=getattr(module, name)
                ) as spy:
                    module.apply_pil(scene, params)
                heights = [call.args[0].size[1] for call in spy.call_args_list]
                self.assertEqual(heights, [7, 7, 7, 7, 4])


class OriginalFileTests(unittest.TestCase):
    """Standing requirement: originals are never modified."""

    def test_source_tiff_bytes_survive_both_ops(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "original.tiff"
        scene_rgb().save(path, format="TIFF")
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as image:
            color_balance.apply_pil(
                image, {"shadows": [70, -40, 20], "preserve_luminosity": False}
            )
            saturation.apply_pil(image, {"saturation": 0.6, "vibrance": 0.8})
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)


class RenderTests(unittest.TestCase):
    """Both ops are cross-channel: no lut(), apply_pil inside the run."""

    def test_both_ops_break_a_lut_run_through_render(self):
        image = scene_rgb()
        before = image.tobytes()
        recipe = Recipe(
            ops=[
                {"op": "levels", "v": 1, "black": 10, "mid": 1.2, "white": 245},
                {
                    "op": "color_balance",
                    "v": 1,
                    "shadows": [40, 0, -20],
                    "midtones": [0, 0, 0],
                    "highlights": [0, 0, 0],
                    "preserve_luminosity": True,
                },
                {"op": "saturation", "v": 1, "saturation": 0.3, "vibrance": 0.2},
                {"op": "sharpen", "v": 1, "amount": 1.0},
            ]
        )
        with mock.patch.object(
            color_balance, "apply_pil", wraps=color_balance.apply_pil
        ) as balance_apply, mock.patch.object(
            saturation, "apply_pil", wraps=saturation.apply_pil
        ) as saturation_apply:
            rendered, steps = render_module.render(image, recipe)

        self.assertEqual(
            steps, ["levels", "colour balance", "saturation", "sharpen"]
        )
        self.assertEqual(balance_apply.call_count, 1)
        self.assertEqual(saturation_apply.call_count, 1)
        self.assertIsNot(rendered, image)
        self.assertEqual(image.tobytes(), before)

    def test_high_bit_fusion_refuses_them_by_name(self):
        """The 16/48-bit path must fail honestly, naming the op."""
        for op in (
            {"op": "color_balance", "v": 1, "shadows": [30, 0, 0]},
            {"op": "saturation", "v": 1, "saturation": 0.5},
        ):
            with self.subTest(op=op["op"]), self.assertRaises(ValueError) as caught:
                render_module._fused_luts(Recipe(ops=[op]))
            self.assertIn(op["op"], str(caught.exception))

    def test_proxy_renders_a_recipe_with_both_ops(self):
        image = scene_rgb()
        before = image.tobytes()
        recipe = Recipe(
            ops=[
                {
                    "op": "color_balance",
                    "v": 1,
                    "midtones": [0, 25, -25],
                    "preserve_luminosity": True,
                },
                {"op": "saturation", "v": 1, "vibrance": 0.7},
            ]
        )
        proxy = render_module.render_proxy(image, recipe, max_edge=40)
        self.assertLessEqual(max(proxy.size), 40)
        self.assertEqual(proxy.mode, "RGB")
        self.assertEqual(image.tobytes(), before)


# Defined whatever GTK_AVAILABLE says: the classes below subclass it
# at import time, and setUpClass already skips without a display.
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
            raise unittest.SkipTest(
                f"no usable display for GUI wiring tests: {exc}"
            )
        cls.Gtk = Gtk


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PanelTests(_DisplayTestCase):
    """The two panels: registration, slider round trip, one change each."""

    def setUp(self):
        self.panel = AdjustmentPanel()
        self.changes = []
        self.panel.connect("changed", lambda panel: self.changes.append(1))

    def test_tools_registered_in_display_order(self):
        ids = [tool_class.OP_ID for tool_class in TOOL_CLASSES]
        self.assertIn("color_balance", ids)
        self.assertIn("saturation", ids)
        self.assertLess(ids.index("color_balance"), ids.index("saturation"))
        self.assertTrue(self.panel.has_tool("color_balance"))
        self.assertTrue(self.panel.has_tool("saturation"))

    def test_color_balance_slider_round_trip_and_identity(self):
        tool = self.panel.tools["color_balance"]
        tool.set_params(
            {
                "shadows": [10, -20, 30],
                "midtones": [0, 5, 0],
                "highlights": [-100, 0, 100],
                "preserve_luminosity": False,
            }
        )
        self.assertEqual(
            tool.get_op(),
            {
                "op": "color_balance",
                "v": 1,
                "shadows": [10.0, -20.0, 30.0],
                "midtones": [0.0, 5.0, 0.0],
                "highlights": [-100.0, 0.0, 100.0],
                "preserve_luminosity": False,
            },
        )
        # identity — every slider at 0 — means the op is off
        tool.set_params(
            {
                "shadows": [0, 0, 0],
                "midtones": [0, 0, 0],
                "highlights": [0, 0, 0],
                "preserve_luminosity": False,
            }
        )
        self.assertIsNone(tool.get_op())
        tool.set_params(None)
        self.assertIsNone(tool.get_op())

    def test_saturation_slider_round_trip_and_identity(self):
        tool = self.panel.tools["saturation"]
        tool.set_params({"saturation": 0.25, "vibrance": 0.5})
        self.assertEqual(
            tool.get_op(),
            {"op": "saturation", "v": 1, "saturation": 0.25, "vibrance": 0.5},
        )
        tool.set_params({"saturation": 0.0, "vibrance": 0.0})
        self.assertIsNone(tool.get_op())
        tool.set_params(None)
        self.assertIsNone(tool.get_op())

    def test_each_slider_move_emits_exactly_one_change(self):
        balance = self.panel.tools["color_balance"]
        saturation_tool = self.panel.tools["saturation"]
        balance.set_params(None)
        saturation_tool.set_params(None)
        self.assertEqual(self.changes, [])

        balance.scales[("shadows", 0)].set_value(25)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(balance.get_op()["shadows"], [25.0, 0.0, 0.0])
        balance.preserve_switch.set_active(False)
        self.assertEqual(len(self.changes), 2)
        self.assertFalse(balance.get_op()["preserve_luminosity"])

        saturation_tool.saturation_scale.set_value(0.4)
        self.assertEqual(len(self.changes), 3)
        self.assertEqual(
            saturation_tool.get_op(),
            {"op": "saturation", "v": 1, "saturation": 0.4, "vibrance": 0.0},
        )
        # set_params is a load, never an edit: no signal may fire
        balance.set_params({"shadows": [1, 2, 3]})
        saturation_tool.set_params({"vibrance": 0.2})
        self.assertEqual(len(self.changes), 3)

    def test_a_dragged_colour_balance_slider_stores_the_value_it_shows(self):
        # Probe of PR #153: a mouse drag reaches the slider as an unrounded
        # change-value (33.714285…), so the recipe stored a value the label
        # showed as "34", and dragging back to what read "0" (0.04) left
        # the colour balance op on: still rendered, copied, pasted and
        # listed as unapplied in the Preview window.
        balance = self.panel.tools["color_balance"]
        scale = balance.scales[("shadows", 0)]
        scale.emit("change-value", self.Gtk.ScrollType.JUMP, 33.714285)
        self.assertEqual(balance.value_labels[("shadows", 0)].get_text(), "34")
        self.assertEqual(balance.get_op()["shadows"], [34.0, 0.0, 0.0])
        scale.emit("change-value", self.Gtk.ScrollType.JUMP, 0.04)
        self.assertEqual(balance.value_labels[("shadows", 0)].get_text(), "0")
        self.assertIsNone(balance.get_op())
        # A loaded value is shown as it is: rounding is for the hand only.
        balance.set_params({"shadows": [12.5, 0, 0]})
        self.assertEqual(balance.get_op()["shadows"], [12.5, 0.0, 0.0])

    def test_set_recipe_round_trips_and_emits_nothing(self):
        recipe = Recipe(
            ops=[
                {
                    "op": "color_balance",
                    "v": 1,
                    "shadows": [40, 0, 0],
                    "midtones": [0, 0, 0],
                    "highlights": [0, 0, 0],
                    "preserve_luminosity": True,
                },
                {"op": "saturation", "v": 1, "saturation": 0.4, "vibrance": 0.0},
            ]
        )
        self.panel.set_recipe(recipe)
        self.assertEqual(self.changes, [])
        self.assertEqual(
            self.panel.get_recipe().to_dict()["ops"], recipe.to_dict()["ops"]
        )
        self.assertEqual(self.changes, [])


def _reference_saturation(pixel, saturation_amount, vibrance):
    """The module docstring's formula in float64, one pixel (a reference)."""
    high, low = max(pixel), min(pixel)
    span = high - low
    if span == 0:
        return tuple(pixel)
    y = luma(pixel)
    factor = 1.0 + saturation_amount + vibrance * (1.0 - span / high)
    ceiling = min(
        (255.0 - y) / (high - y) if high > y else float("inf"),
        y / (y - low) if y > low else float("inf"),
    )
    k = min(max(factor, 0.0), ceiling)
    return tuple(int(min(max(y + k * (c - y), 0.0), 255.0) + 0.5) for c in pixel)


class SaturationFormulaTests(unittest.TestCase):
    """The per-band ImageMath implementation against the docstring (issue #82 finish)."""

    def test_matches_the_docstring_formula_within_one_level(self):
        import random

        rng = random.Random(82)
        pixels = [tuple(rng.randrange(256) for _ in range(3)) for _ in range(4000)]
        image = Image.new("RGB", (len(pixels), 1))
        image.putdata(pixels)
        for amount, vibrance in ((0.3, 0.5), (-0.4, 0.2), (1.0, 1.0), (0.0, 1.0), (-1.0, 0.0)):
            out = saturation.apply_pil(
                image, {"saturation": amount, "vibrance": vibrance}
            )
            worst = 0
            for got, pixel in zip(out.getdata(), pixels):
                want = _reference_saturation(pixel, amount, vibrance)
                worst = max(worst, max(abs(a - b) for a, b in zip(got, want)))
            # float32 per band vs float64 here: at most one level apart.
            self.assertLessEqual(worst, 1, (amount, vibrance))

    def test_brightness_is_kept_within_rounding(self):
        image = scene_rgb()
        for params in ({"saturation": 0.6, "vibrance": 0.4}, {"saturation": -0.7}):
            out = saturation.apply_pil(image, params)
            for got, pixel in zip(out.getdata(), image.getdata()):
                self.assertLessEqual(abs(luma(got) - luma(pixel)), 0.5, (pixel, got))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SingleBandLockTests(_DisplayTestCase):
    """A grey (L) file greys out both colour tools, which cannot act on it."""

    def test_tools_lock_and_unlock_without_emitting(self):
        changes = []
        panel = AdjustmentPanel()
        panel.connect("changed", lambda *_: changes.append(1))
        panel.set_single_band(True)
        for op_id in ("color_balance", "saturation"):
            tool = panel.tools[op_id]
            for row in tool.rows:
                self.assertFalse(row.get_sensitive(), op_id)
                self.assertIn("one grey channel", row.get_tooltip_text())
        panel.set_single_band(False)
        for op_id in ("color_balance", "saturation"):
            for row in panel.tools[op_id].rows:
                self.assertTrue(row.get_sensitive(), op_id)
        self.assertEqual(
            panel.tools["saturation"].saturation_row.get_tooltip_text(),
            "Colour saturation, -1 to 1 (0 = unchanged)",
        )
        self.assertEqual(changes, [])

    def test_edit_pane_locks_them_on_a_grey_file(self):
        from studio.ui.edit_page import EditPage

        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        grey = tmp / "bw.tiff"
        Image.linear_gradient("L").resize((32, 24)).save(grey)
        before = grey.read_bytes()
        page = EditPage(presets_dir=tmp / "presets")
        page.open_files([str(grey)])
        doc = page._docs[str(grey)]
        loop = __import__("gi.repository.GLib", fromlist=["GLib"]).MainContext.default()
        import time

        deadline = time.monotonic() + 15
        while doc["base"] is None and time.monotonic() < deadline:
            loop.iteration(False)
        self.assertIsNotNone(doc["base"], "the grey file never loaded")
        for op_id in ("color_balance", "saturation"):
            self.assertFalse(page._panel.tools[op_id].rows[0].get_sensitive())
        self.assertEqual(grey.read_bytes(), before)

    def _loaded_page(self, path):
        """An EditPage with ``path`` open and its base image loaded."""
        import time

        from gi.repository import GLib

        from studio.ui.edit_page import EditPage

        page = EditPage(presets_dir=Path(path).parent / "presets")
        page.open_files([str(path)])
        doc = page._docs[str(path)]
        loop = GLib.MainContext.default()
        deadline = time.monotonic() + 15
        while doc["base"] is None and time.monotonic() < deadline:
            loop.iteration(False)
        self.assertIsNotNone(doc["base"], f"{path} never loaded")
        return page

    def test_a_grey_file_previews_as_the_grey_it_saves(self):
        """PR #153 probe: a colour balance pasted onto a grey file showed
        a cast in the live preview while the saved file stayed grey. The
        live render now gets the file's own "L" image, so the preview
        equals the saved pixels; the canvas base stays RGB for display.
        """
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        grey = tmp / "bw.tiff"
        Image.linear_gradient("L").resize((32, 24)).save(grey)
        before = grey.read_bytes()
        page = self._loaded_page(grey)
        doc = page._docs[str(grey)]
        self.assertEqual(doc["base"].mode, "RGB")
        recipe = Recipe(
            ops=[
                {
                    "op": "color_balance",
                    "v": 1,
                    "shadows": [100, -60, 40],
                    "midtones": [50, 0, -50],
                    "highlights": [0, 0, 0],
                    "preserve_luminosity": False,
                },
                {"op": "saturation", "v": 1, "saturation": 0.8, "vibrance": 0.5},
            ]
        )
        requests = []
        page._live.request = lambda image, sent: requests.append((image, sent))
        self.assertTrue(page.commit_recipe(recipe))
        self.assertEqual(len(requests), 1)
        image, sent = requests[0]
        self.assertEqual(image.mode, "L")
        with Image.open(grey) as source:
            self.assertEqual(image.tobytes(), source.tobytes())
        self.assertIn("color_balance", [op["op"] for op in sent.ops])
        live = render_module.render_proxy(image, sent)
        out = tmp / "bw_saved.tiff"
        result = render_module.render_file(str(grey), sent, str(out))
        self.assertTrue(result["success"], result)
        with Image.open(out) as saved:
            self.assertEqual(live.mode, saved.mode)
            self.assertEqual(live.tobytes(), saved.tobytes())
        self.assertEqual(grey.read_bytes(), before)

    def test_a_colour_file_still_previews_as_rgb(self):
        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        colour = tmp / "colour.tiff"
        scene_rgb().save(colour)
        page = self._loaded_page(colour)
        requests = []
        page._live.request = lambda image, sent: requests.append(image)
        page._request_render()
        self.assertEqual([image.mode for image in requests], ["RGB"])
        self.assertIs(requests[0], page._docs[str(colour)]["base"])


class GuideColourStepTests(unittest.TestCase):
    """The Guide's colour step points at the real colour ops."""

    def test_colour_step_names_the_colour_ops(self):
        from studio.guide_steps import STEPS

        step = next(s for s in STEPS if s.id == "colour")
        # Selective colour (issue #83) and Convert to black and white
        # (issue #84) join the step in canonical order.
        self.assertEqual(
            step.op_ids,
            ("color_balance", "selective_color", "to_grey", "saturation"),
        )
        for op_id in step.op_ids:
            self.assertIn(op_id, ops.REGISTRY)

    @unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
    def test_guide_focuses_the_colour_balance_tool(self):
        from studio.guide_steps import STEPS
        from studio.ui.guide import TOOL_OP_IDS

        step = next(s for s in STEPS if s.id == "colour")
        first = next(op for op in step.op_ids if op in TOOL_OP_IDS)
        self.assertEqual(first, "color_balance")


from tests.test_preview_seam import _SidecarWindowCase  # noqa: E402


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowColourTests(_SidecarWindowCase):
    """The #141 seam with the colour tools: no raise, honest toasts."""

    def test_colour_sliders_do_not_raise_and_reach_the_live_preview(self):
        window = self.make_window()
        panel = window._adjust_panel
        with mock.patch.object(window, "_request_live_preview") as live:
            panel.tools["color_balance"].scales[("shadows", 0)].set_value(30.0)
            panel.tools["saturation"].saturation_scale.set_value(0.4)
        self.assertTrue(live.called)
        ops_now = [op["op"] for op in panel.get_recipe().ops]
        self.assertIn("color_balance", ops_now)
        self.assertIn("saturation", ops_now)
        # Since #245 (issue #158) the exposure keeps them, so scans apply them.
        exposure = window._canvas.exposures[0]
        self.assertEqual(
            [op["op"] for op in exposure["extra_ops"]], ["color_balance", "saturation"]
        )


    def test_load_toast_names_the_colour_tools(self):
        from studio import recipe as recipe_module
        from tests.test_preview_seam import write_capture

        capture = write_capture(self.tmp / "colour.tiff")
        before = capture.read_bytes()
        recipe_module.save_sidecar(
            Recipe(
                ops=[
                    {"op": "color_balance", "v": 1, "shadows": [20, 0, -10]},
                    {"op": "saturation", "v": 1, "saturation": 0.3},
                ]
            ),
            capture,
        )
        window = self.make_window()
        toasts = self.apply(window, capture)
        # Since #245 (issue #158) both load and scans apply them.
        self.assertEqual(toasts, ["Settings loaded from colour.tiff"])
        ops_now = [op["op"] for op in window._adjust_panel.get_recipe().ops]
        self.assertEqual(ops_now, ["color_balance", "saturation"])
        self.assertEqual(
            [op["op"] for op in window._canvas.exposures[0]["extra_ops"]],
            ["color_balance", "saturation"],
        )
        self.assertEqual(capture.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
