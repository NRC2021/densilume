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
            shadow_move = max(abs(shifted[0, 0][c] - source[0, 0][c]) for c in range(3))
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

    def test_saturation_scales_chroma_and_keeps_value_and_hue(self):
        """Saturation doubles S at +1 (chroma grows, never shrinks) and
        leaves V — the channel max — exactly where it was, because the
        rescale keeps the max endpoint fixed.
        """
        image, grey_count = mixed_image()
        out = saturation.apply_pil(image, {"saturation": 1.0})
        source = image.load()
        shifted = out.load()
        for index in range(image.size[0]):
            before = source[index, 0]
            after = shifted[index, 0]
            self.assertEqual(max(after), max(before), (before, after))
            self.assertGreaterEqual(chroma(after), chroma(before), (before, after))
        self.assertGreater(chroma(shifted[grey_count + 7, 0]), 0)

    def test_vibrance_weight_is_one_minus_s(self):
        """The docstring's weighting, checked numerically.

        The fixture pixel (200, 100, 100) has HSV saturation S = 0.5
        exactly, so vibrance alone must give S' = S × (1 + vibrance ×
        (1 − S)): 0.75 at vibrance 1, 0.625 at vibrance 0.5, and 0.875
        for saturation 0.5 + vibrance 0.5. V (the channel max) and the
        hue direction stay put.
        """
        pixel = (200, 100, 100)
        image = Image.new("RGB", (1, 1), pixel)
        cases = [
            ({"vibrance": 1.0}, 0.75),
            ({"vibrance": 0.5}, 0.625),
            ({"saturation": 0.5, "vibrance": 0.5}, 0.875),
        ]
        for params, expected_s in cases:
            with self.subTest(params=params):
                out = saturation.apply_pil(image, params).getpixel((0, 0))
                self.assertEqual(max(out), 200, "V must not move")
                self.assertAlmostEqual(
                    (max(out) - min(out)) / max(out), expected_s, delta=1 / 255
                )
                # hue: the middle channel stays the midpoint's side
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


if GTK_AVAILABLE:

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


if __name__ == "__main__":
    unittest.main()
