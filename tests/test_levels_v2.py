"""Issue #77 (PAR-10): per-channel levels v2, clipping mask, Clipping toggle.

Layers (scanner never involved; GUI classes use the display canary):

1. ``LevelsOpTests`` (headless) — the additive ``r``/``g``/``b``
   overrides: validation and normalisation, absent/``None`` = master,
   R-only levels leave G and B byte-identical, master-only renders
   byte-identical to v1 pinned with a 256-input LUT comparison, per-
   channel ``lut()`` matching ``apply_pil``, the effective
   ``is_identity`` rule, ``validate_op`` round-trips, inputs (memory
   and a file on disk) untouched, and the honest "L"-image refusal for
   differing per-channel values (the fused LUT run refuses the same
   case).

2. ``ClippingMaskTests`` (headless) — ``levels.clipping_mask`` marks
   EXACTLY the pixels rendered at 0 (red) or 255 (blue) on fixtures:
   both ends -> red, everything else transparent, "L" handled, input
   untouched.

3. ``LevelsToolTests`` (display canary) — the Levels tool's numeric
   rows: identity defaults, master round-trip, one edit = one change,
   the channel view revealing only its own rows, "Use master levels"
   creating/clearing the override, and view controls never emitting.

4. ``OverlayClippingTests`` (headless) — ``levels.overlay_clipping``
   paints exactly the clipped pixels and leaves every other pixel (and
   the input) unchanged.

5. ``ClippingToggleTests`` (display canary) — the Levels card's
   ``Show clipping`` toggle is view-only: it emits the panel's
   ``view-changed`` (never ``changed``), never alters the recipe, and
   ``AdjustmentPanel.decorate_live_result`` overlays the clipped pixels
   only while it is on. The Preview window's use of it is covered in
   ``tests/test_preview_seam.py``.

Issue: https://github.com/NRC2021/densilume/issues/77

Run from the repo root:

    python3 -m unittest tests.test_levels_v2 -v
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

from tests import gui_harness  # noqa: E402

import studio.adjust as adjust  # noqa: E402
import studio.ops as ops  # noqa: E402
from studio.ops import levels  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Master-only recipes pinned against the v1 behaviour (every one of
#: their 256 possible inputs).
MASTER_RECIPES = (
    {"black": 0, "mid": 1.0, "white": 255},
    {"black": 10, "mid": 1.4, "white": 240},
    {"black": 30, "mid": 0.5, "white": 200},
    {"black": 0, "mid": 0.1, "white": 1},
    {"black": 254, "mid": 10.0, "white": 255},
)


def scene_rgb(size=(32, 8)):
    """A deterministic RGB scene with values across the full range."""
    image = Image.new("RGB", size)
    pixels = [
        ((x * 11 + y) % 256, (x * 5 + y * 17) % 256, (x + y * 23) % 256)
        for y in range(size[1])
        for x in range(size[0])
    ]
    image.putdata(pixels)
    return image


def l_ramp():
    """A 256-wide single-channel ramp holding every input 0..255."""
    ramp = Image.new("L", (256, 1))
    ramp.putdata(list(range(256)))
    return ramp


def v1_curve(black, mid, white):
    """The v1 shared-LUT formula, pinned here verbatim (issue #77).

    out = 255 * ((in - black) / (white - black)) ** (1 / mid),
    clamped to 0 below the black point and 255 above the white point.
    """
    span = white - black
    table = []
    for value in range(256):
        x = (value - black) / span
        if x <= 0.0:
            table.append(0.0)
        elif x >= 1.0:
            table.append(255.0)
        else:
            table.append(min(255.0, 255.0 * (x ** (1.0 / mid))))
    return table


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Graphene", "1.0")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


if GTK_AVAILABLE:
    from studio.ui.adjust_panel import AdjustmentPanel
    from studio.ui.tools import levels_tool as levels_tool_module
    from studio.ui.tools.levels_tool import CLIPPING_LABEL, LevelsTool


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for GUI-wiring test classes."""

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


class LevelsOpTests(unittest.TestCase):
    """The additive r/g/b params and byte-identical v1 rendering."""

    def test_version_stays_one_and_params_are_the_master_three(self):
        """Decision P4: no version bump; r/g/b are additive, not declared."""
        self.assertEqual(levels.VERSION, 1)
        self.assertEqual(
            [param.name for param in levels.PARAMS], ["black", "mid", "white"]
        )

    def test_defaults_stay_the_v1_three_keys(self):
        self.assertEqual(
            levels.validate({}), {"black": 0, "mid": 1.0, "white": 255}
        )
        self.assertEqual(
            levels.validate({"black": 10.0, "mid": 2, "white": 200.0}),
            {"black": 10, "mid": 2.0, "white": 200},
        )

    def test_absent_and_none_overrides_mean_the_master_values(self):
        absent = levels.validate({})
        with_none = levels.validate({"r": None, "g": None, "b": None})
        self.assertEqual(
            {key: with_none[key] for key in ("black", "mid", "white")}, absent
        )
        self.assertIsNone(with_none["r"])
        self.assertIsNone(with_none["g"])
        self.assertIsNone(with_none["b"])
        self.assertEqual(
            levels.apply_pil(scene_rgb(), {"r": None}).tobytes(),
            levels.apply_pil(scene_rgb(), {}).tobytes(),
        )

    def test_present_override_normalises_to_int_float_int(self):
        params = {"r": (10, 2, 240.0), "g": [0, 1.0, 255]}
        checked = levels.validate(params)
        self.assertEqual(checked["r"], [10, 2.0, 240])
        self.assertEqual(checked["g"], [0, 1.0, 255])
        self.assertIsInstance(checked["r"][0], int)
        self.assertIsInstance(checked["r"][1], float)
        self.assertIsInstance(checked["r"][2], int)
        # Absent keys stay absent (additive shape, test_ops pin).
        self.assertNotIn("b", checked)

    def test_bad_override_values_raise_value_error(self):
        bad_values = [
            5,
            "abc",
            [],
            [1.0, 1.0],
            [1.0, 1.0, 1.0, 1.0],
            {"black": 0},
            [200, 1.0, 100],   # black >= white
            [-1, 1.0, 255],    # black below 0
            [0, 0.05, 255],    # mid below 0.1
            [0, 10.5, 255],    # mid above 10
            [0, 1.0, 256],     # white above 255
            [True, 1.0, 255],  # bools are not numbers
            [float("nan"), 1.0, 255],
            [0, float("inf"), 255],
        ]
        for key in levels.CHANNEL_PARAMS:
            for value in bad_values:
                with self.subTest(key=key, value=value):
                    with self.assertRaises(ValueError):
                        levels.validate({key: value})
                    with self.assertRaises(ValueError):
                        levels.apply_pil(scene_rgb(), {key: value})
                    with self.assertRaises(ValueError):
                        levels.lut({key: value})

    def test_override_error_names_the_param(self):
        with self.assertRaises(ValueError) as ctx:
            levels.validate({"r": [200, 1.0, 100]})
        self.assertIn("levels.r", str(ctx.exception))

    def test_r_only_levels_leave_g_and_b_byte_identical(self):
        """Acceptance criterion: an R-only recipe must not touch G/B."""
        image = scene_rgb()
        before = image.tobytes()
        out = levels.apply_pil(image, {"r": [40, 1.0, 200]})
        self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)  # input untouched
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.size, image.size)
        r_in, g_in, b_in = image.split()
        r_out, g_out, b_out = out.split()
        self.assertEqual(g_out.tobytes(), g_in.tobytes())
        self.assertEqual(b_out.tobytes(), b_in.tobytes())
        self.assertNotEqual(r_out.tobytes(), r_in.tobytes())

    def test_master_only_lut_is_the_v1_curve_on_all_256_inputs(self):
        """The 256-input LUT comparison: rounded lut() == untouched v1.

        The v1 formula is recomputed here from the issue text, and the
        untouched ``adjust.levels`` renders the same 256 inputs — both
        must match the op's LUT for every master-only recipe.
        """
        for params in MASTER_RECIPES:
            with self.subTest(params=params):
                tables = levels.lut(params)
                self.assertEqual(len(tables), 3)
                expected = v1_curve(
                    params["black"], params["mid"], params["white"]
                )
                for table in tables:
                    self.assertEqual(len(table), 256)
                    for value in table:
                        self.assertIsInstance(value, float)
                        self.assertTrue(0.0 <= value <= 255.0, value)
                self.assertEqual(tables[0], expected)
                self.assertEqual(tables[1], expected)
                self.assertEqual(tables[2], expected)
                # Rounded entries render exactly like adjust.levels
                # on all 256 possible inputs.
                reference = adjust.levels(
                    l_ramp(), params["black"], params["mid"], params["white"]
                )
                rounded = [int(round(value)) for value in tables[0]]
                self.assertEqual(
                    list(reference.getdata()),
                    [rounded[value] for value in range(256)],
                )

    def test_master_only_apply_pil_is_byte_identical_to_v1(self):
        """A v1 levels recipe renders unchanged (golden in test_ops too)."""
        for params in MASTER_RECIPES:
            for image in (scene_rgb(), scene_rgb().convert("L")):
                with self.subTest(params=params, mode=image.mode):
                    expected = adjust.levels(
                        image, params["black"], params["mid"], params["white"]
                    )
                    out = levels.apply_pil(image, params)
                    self.assertEqual(out.mode, expected.mode)
                    self.assertEqual(out.tobytes(), expected.tobytes())

    def test_lut_rounded_reproduces_apply_pil_with_overrides(self):
        """Per-channel: the rounded fused LUT equals the per-op render."""
        ramp = Image.new("RGB", (256, 1))
        ramp.putdata([(value, value, value) for value in range(256)])
        params = {
            "black": 10,
            "mid": 1.4,
            "white": 240,
            "r": [40, 1.0, 200],
            "b": [0, 0.5, 255],
        }
        table = [
            int(round(value))
            for channel in levels.lut(params)
            for value in channel
        ]
        self.assertEqual(
            ramp.point(table).tobytes(), levels.apply_pil(ramp, params).tobytes()
        )

    def test_is_identity_follows_the_effective_channel_values(self):
        identity = {"black": 0, "mid": 1.0, "white": 255}
        self.assertTrue(levels.is_identity({}))
        self.assertTrue(levels.is_identity(dict(identity)))
        self.assertTrue(
            levels.is_identity({**identity, "r": [0, 1.0, 255]})
        )
        self.assertFalse(levels.is_identity({"black": 10, "mid": 1.4, "white": 240}))
        self.assertFalse(
            levels.is_identity({**identity, "r": [10, 1.4, 240]})
        )
        # Non-identity master, but every channel overridden to identity.
        self.assertTrue(
            levels.is_identity(
                {
                    "black": 10,
                    "mid": 1.4,
                    "white": 240,
                    "r": [0, 1.0, 255],
                    "g": [0, 1.0, 255],
                    "b": [0, 1.0, 255],
                }
            )
        )
        # One channel still following the non-identity master: no.
        self.assertFalse(
            levels.is_identity(
                {
                    "black": 10,
                    "mid": 1.4,
                    "white": 240,
                    "r": [0, 1.0, 255],
                    "g": [0, 1.0, 255],
                }
            )
        )

    def test_validate_op_round_trips_the_override(self):
        op = {"op": "levels", "v": 1, "r": [10, 1.4, 240]}
        before = repr(op)
        checked = ops.validate_op(op)
        self.assertEqual(
            checked,
            {
                "op": "levels",
                "v": 1,
                "black": 0,
                "mid": 1.0,
                "white": 255,
                "r": [10, 1.4, 240],
            },
        )
        self.assertEqual(repr(op), before)  # the input is never mutated
        # A wrong version still refuses (P4: the version never moved).
        with self.assertRaises(ValueError):
            ops.validate_op({"op": "levels", "v": 2, "r": [10, 1.4, 240]})

    def test_l_image_with_differing_channel_values_refuses_honestly(self):
        """The fused LUT run refuses this case too (render._single_band_luts).

        An "L" image has no separate R/G/B; a shared triple still
        renders (one LUT, mode kept), differing ones raise ValueError
        instead of silently promoting the mode.
        """
        grey = scene_rgb().convert("L")
        with self.assertRaises(ValueError):
            levels.apply_pil(grey, {"r": [40, 1.0, 200]})
        # All three effective triples equal -> one shared LUT, L stays L.
        shared = levels.apply_pil(
            grey, {"r": [40, 1.0, 200], "g": [40, 1.0, 200], "b": [40, 1.0, 200]}
        )
        self.assertEqual(shared.mode, "L")
        self.assertEqual(
            shared.tobytes(),
            adjust.levels(grey, 40, 1.0, 200).tobytes(),
        )

    def test_original_file_on_disk_is_byte_identical_after_a_render(self):
        scratch = Path(
            tempfile.mkdtemp(prefix="pn-levels-v2-", dir=_SCRATCH_BASE)
        )
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "original.tiff"
        scene_rgb().save(path, format="TIFF")
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as image:
            levels.apply_pil(image, {"r": [40, 1.0, 200]})
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)


class ClippingMaskTests(unittest.TestCase):
    """clipping_mask marks exactly the pixels rendered at 0 or 255."""

    def test_mask_marks_exactly_the_clipped_pixels(self):
        fixture = Image.new("RGB", (4, 2))
        fixture.putdata(
            [
                (0, 0, 0),          # shadow-clipped -> red
                (255, 255, 255),    # highlight-clipped -> blue
                (10, 20, 30),       # nothing clipped -> transparent
                (255, 0, 128),      # BOTH ends -> red (shadow wins)
                (1, 255, 100),      # G at 255 (R at 1 does not clip) -> blue
                (254, 0, 3),        # G at 0 -> red
                (253, 254, 255),    # B at 255 -> blue
                (0, 255, 0),        # both ends again -> red
            ]
        )
        mask = levels.clipping_mask(fixture)
        self.assertEqual(mask.mode, "RGBA")
        self.assertEqual(mask.size, fixture.size)
        expected = [
            (255, 0, 0, 255),
            (0, 0, 255, 255),
            (0, 0, 0, 0),
            (255, 0, 0, 255),
            (0, 0, 255, 255),   # G at 255 (R at 1 does not clip)
            (255, 0, 0, 255),
            (0, 0, 255, 255),
            (255, 0, 0, 255),
        ]
        self.assertEqual(list(mask.getdata()), expected)

    def test_mask_on_a_256_ramp_marks_only_the_two_ends(self):
        mask = levels.clipping_mask(l_ramp().convert("RGB"))
        pixels = list(mask.getdata())
        self.assertEqual(pixels[0], (255, 0, 0, 255))       # input 0
        self.assertEqual(pixels[255], (0, 0, 255, 255))     # input 255
        self.assertTrue(
            all(pixel == (0, 0, 0, 0) for pixel in pixels[1:255])
        )

    def test_mask_converts_l_and_leaves_the_input_untouched(self):
        grey = l_ramp()
        before = grey.tobytes()
        mask = levels.clipping_mask(grey)
        self.assertEqual(grey.tobytes(), before)
        self.assertEqual(grey.mode, "L")
        self.assertEqual(mask.size, grey.size)
        self.assertEqual(mask.getpixel((0, 0)), (255, 0, 0, 255))
        self.assertEqual(mask.getpixel((255, 0)), (0, 0, 255, 255))

    def test_mask_of_an_unclipped_image_is_fully_transparent(self):
        fixture = Image.new("RGB", (5, 3), (10, 200, 128))
        mask = levels.clipping_mask(fixture)
        self.assertEqual(
            mask.getextrema(), ((0, 0), (0, 0), (0, 0), (0, 0))
        )


class OverlayClippingTests(unittest.TestCase):
    """overlay_clipping paints exactly the clipped pixels (display only)."""

    def test_overlay_marks_exactly_the_clipped_pixels(self):
        fixture = Image.new("RGB", (4, 1))
        fixture.putdata([(0, 50, 60), (255, 10, 10), (10, 20, 30), (1, 254, 128)])
        before = fixture.tobytes()

        shown = levels.overlay_clipping(fixture)

        self.assertEqual(shown.mode, "RGB")
        self.assertEqual(
            list(shown.getdata()),
            [(255, 0, 0), (0, 0, 255), (10, 20, 30), (1, 254, 128)],
        )
        self.assertEqual(fixture.tobytes(), before)  # input untouched

    def test_overlay_of_an_unclipped_image_is_the_same_pixels(self):
        fixture = scene_rgb().point(lambda v: min(254, max(1, v)))
        self.assertEqual(
            levels.overlay_clipping(fixture).tobytes(), fixture.tobytes()
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ClippingToggleTests(_DisplayTestCase):
    """Show clipping is a view setting on the Levels card (issue #77)."""

    def setUp(self):
        self.panel = AdjustmentPanel()
        self.events = []
        self.panel.connect("changed", lambda _p: self.events.append("changed"))
        self.panel.connect("view-changed", lambda _p: self.events.append("view"))

    def test_toggle_is_labelled_and_off_by_default(self):
        toggle = self.panel.tools["levels"].clipping_toggle
        self.assertEqual(toggle.get_label(), CLIPPING_LABEL)
        self.assertFalse(self.panel.show_clipping())

    def test_toggle_emits_view_changed_and_never_changes_the_recipe(self):
        before = self.panel.get_recipe().to_dict()
        self.panel.tools["levels"].clipping_toggle.set_active(True)
        self.assertTrue(self.panel.show_clipping())
        self.panel.tools["levels"].clipping_toggle.set_active(False)
        self.assertEqual(self.events, ["view", "view"])
        self.assertEqual(self.panel.get_recipe().to_dict(), before)

    def test_decorate_live_result_overlays_only_while_on(self):
        fixture = Image.new("RGB", (2, 1))
        fixture.putdata([(0, 40, 40), (40, 40, 40)])
        self.assertIs(self.panel.decorate_live_result(fixture), fixture)
        self.assertIsNone(self.panel.decorate_live_result(None))

        self.panel.tools["levels"].clipping_toggle.set_active(True)
        shown = self.panel.decorate_live_result(fixture)
        self.assertEqual(list(shown.getdata()), [(255, 0, 0), (40, 40, 40)])
        self.assertEqual(fixture.getpixel((0, 0)), (0, 40, 40))  # untouched


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LevelsToolTests(_DisplayTestCase):
    """The Levels tool's numeric rows and per-channel wiring (issue #77)."""

    def make_tool(self):
        self.events = []
        return LevelsTool(lambda: self.events.append(1))

    def test_identity_and_master_round_trip(self):
        tool = self.make_tool()
        self.assertIsNone(tool._params())
        params = {"black": 10, "mid": 1.4, "white": 240}
        tool.set_params(params)
        self.assertEqual(self.events, [])  # set_params never emits
        self.assertEqual(tool._params(), params)
        # The rows show the loaded values.
        self.assertEqual(tool.black_row.get_value(), 10)
        self.assertEqual(tool.mid_row.get_value(), 1.4)
        self.assertEqual(tool.white_row.get_value(), 240)

    def test_master_row_edit_emits_exactly_one_change(self):
        tool = self.make_tool()
        tool.black_row.set_value(40)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(
            tool._params(), {"black": 40, "mid": 1.0, "white": 255}
        )
        tool.black_row.set_value(0)
        self.assertEqual(len(self.events), 2)
        self.assertIsNone(tool._params())  # identity again: no op

    def test_channel_rows_appear_only_for_their_view(self):
        tool = self.make_tool()
        for view in ("red", "green", "blue"):
            self.assertFalse(tool.channel_rows[view]["section"].get_visible())
        tool.channel_dropdown.set_selected(1)  # R
        self.assertTrue(tool.channel_rows["red"]["section"].get_visible())
        self.assertFalse(tool.channel_rows["green"]["section"].get_visible())
        self.assertEqual(tool.histogram.get_channel(), "red")
        tool.channel_dropdown.set_selected(4)  # Luma
        for view in ("red", "green", "blue"):
            self.assertFalse(tool.channel_rows[view]["section"].get_visible())
        self.assertEqual(tool.histogram.get_channel(), "luma")

    def test_view_controls_never_emit(self):
        tool = self.make_tool()
        tool.channel_dropdown.set_selected(2)
        tool.stacked_toggle.set_active(True)
        self.assertEqual(self.events, [])
        self.assertEqual(tool.histogram.get_channel(), "green")
        self.assertTrue(tool.histogram.get_stacked())

    def test_use_master_checkbox_creates_and_clears_the_override(self):
        tool = self.make_tool()
        entry = tool.channel_rows["red"]
        self.assertTrue(entry["use_master"].get_active())
        tool.channel_dropdown.set_selected(1)
        entry["use_master"].set_active(False)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(
            tool._params(),
            {"black": 0, "mid": 1.0, "white": 255, "r": [0, 1.0, 255]},
        )
        entry["use_master"].set_active(True)
        self.assertEqual(len(self.events), 2)
        self.assertIsNone(tool._params())

    def test_editing_a_channel_row_materialises_the_override(self):
        tool = self.make_tool()
        tool.channel_dropdown.set_selected(1)
        entry = tool.channel_rows["red"]
        entry["black"].set_value(40)  # while "Use master levels" is ticked
        self.assertEqual(len(self.events), 1)
        self.assertFalse(entry["use_master"].get_active())
        params = tool._params()
        self.assertEqual(params["r"], [40, 1.0, 255])
        self.assertEqual(params["black"], 0)  # the master stays identity

    def test_channel_and_master_params_both_round_trip(self):
        tool = self.make_tool()
        tool.set_params(
            {"black": 10, "mid": 1.4, "white": 240, "r": [40, 1.0, 200]}
        )
        self.assertEqual(
            tool._params(),
            {"black": 10, "mid": 1.4, "white": 240, "r": [40, 1.0, 200]},
        )
        tool.set_params(None)
        self.assertIsNone(tool._params())

    def test_single_band_locks_the_view_to_rgb_without_emitting(self):
        """Review fix: a grey file cannot render per-channel levels."""
        tool = self.make_tool()
        tool.channel_dropdown.set_selected(1)   # R
        self.assertTrue(tool.channel_rows["red"]["use_master"].get_visible())
        tool.set_single_band(True)
        self.assertEqual(tool.channel_dropdown.get_selected(), 0)
        self.assertFalse(tool.channel_dropdown.get_sensitive())
        self.assertFalse(tool.channel_rows["red"]["use_master"].get_visible())
        self.assertEqual(
            tool.channel_dropdown.get_tooltip_text(),
            levels_tool_module.CHANNEL_SINGLE_BAND_TOOLTIP,
        )
        tool.set_single_band(False)
        self.assertTrue(tool.channel_dropdown.get_sensitive())
        self.assertEqual(
            tool.channel_dropdown.get_tooltip_text(),
            levels_tool_module.CHANNEL_TOOLTIP,
        )
        self.assertEqual(self.events, [])

    def test_marker_drag_syncs_the_rows_and_emits_once(self):
        tool = self.make_tool()
        tool.set_params({"black": 0, "mid": 1.0, "white": 255})
        # The histogram's real drag path: state first, then the hook.
        tool.histogram.set_levels(10, 1.0, 200)
        tool.histogram.on_levels_changed(10, 1.0, 200)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(tool.black_row.get_value(), 10)
        self.assertEqual(tool.white_row.get_value(), 200)
        self.assertEqual(
            tool._params(), {"black": 10, "mid": 1.0, "white": 200}
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class EditPageSingleBandTests(_DisplayTestCase):
    """Review fix: the Edit pane tells the Levels card about a grey file."""

    def setUp(self):
        from studio.ui.edit_page import EditPage

        self.tmp = Path(tempfile.mkdtemp(prefix="levels_v2_", dir=_SCRATCH_BASE))
        patch = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # The real loads open_files starts, the histogram counts and the
        # live render land here, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = EditPage(presets_dir=self.tmp / "presets")

    def load(self, path, single_band):
        from studio.ui.edit_page import _dpi_pair

        self.page.open_files([str(path)])
        with Image.open(path) as handle:
            dpi = _dpi_pair(handle.info)
            base = handle.convert("RGB")
        self.page._on_load_done(
            self.page._load_generation, str(path), base, dpi, None, single_band
        )

    def test_grey_file_locks_and_colour_file_unlocks_the_levels_view(self):
        grey = self.tmp / "grey.tiff"
        Image.new("L", (16, 16), 100).save(grey)
        before = grey.read_bytes()
        self.load(grey, True)
        levels_card = self.page._panel.tools["levels"]
        self.assertFalse(levels_card.channel_dropdown.get_sensitive())

        colour = self.tmp / "colour.tiff"
        Image.new("RGB", (16, 16), (100, 120, 140)).save(colour)
        self.load(colour, False)
        self.assertTrue(levels_card.channel_dropdown.get_sensitive())
        self.assertEqual(grey.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
