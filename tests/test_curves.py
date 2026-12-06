"""Issue #78 (PAR-11): the curves op and its editor.

Headless and scanner-free:

- ``CurvesValidateTests`` — the point contract: endpoints pinned at
  ``[0, 0]`` / ``[255, 255]``, in-values strictly increasing,
  out-values non-decreasing, ``[in, out]`` pairs, >= 2 entries (the
  schema's ``points`` kind bounds the count), every failure a ValueError
  naming ``curves.<param>`` from validate/apply_pil/is_identity/lut;
- ``CurvesIdentityTests`` — identity at default: the float LUT is the
  identity table, ``apply_pil`` returns an equal image on RGB and L,
  and a longer curve whose points all sit on the diagonal is identity
  too (it renders byte-identically);
- ``CurvesMonotoneTests`` — Fritsch--Carlson: monotone control points
  give a monotone 256-sample curve with no overshoot, even on a steep
  flat-then-rise curve; flat plateaus stay flat;
- ``CurvesLutFusionTests`` — render equals the sequential float
  application within 0.5 LSB on all 256 inputs, copied from the
  ``tests/test_render.py`` pattern, with the input untouched;
- ``CurvesApplyTests`` — apply_pil matches the rounded LUT, the L-mode
  rules, and the source file on disk stays byte-identical;
- ``CurvesEditorTests`` / ``CurvesToolTests`` / ``CurvesPanelTests`` —
  the GTK editor: dragging moves points and emits ``changed`` (skipped
  without a display, like the other GUI wiring tests).

Issue: https://github.com/NRC2021/densilume/issues/78

Run from the repo root:

    python3 -m unittest tests.test_curves -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.render as render_module  # noqa: E402
from studio.ops import curves, levels, neutral  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: A gentle S-curve (the plan's example master curve).
LIGHT_S = [[0, 0], [64, 58], [192, 200], [255, 255]]

#: A pronounced S-curve.
STRONG_S = [[0, 0], [64, 44], [192, 212], [255, 255]]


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
    from studio.ui.adjust_panel import AdjustmentPanel  # noqa: E402
    from studio.ui.tools import curves_panel  # noqa: E402
    from studio.ui.tools.curves_panel import (  # noqa: E402
        CURVES_HEIGHT,
        CURVES_WIDTH,
        PRESETS,
        CurvesTool,
        CurvesWidget,
    )


def ramp_rgb():
    """A 256x1 RGB image containing every input value in every channel."""
    ramp = Image.new("L", (256, 1))
    ramp.putdata(list(range(256)))
    return Image.merge("RGB", (ramp, ramp, ramp))


def scene_rgb(size=(48, 32)):
    """Gradient plus deterministic offsets, values in 16..239."""
    w, h = size
    image = Image.new("RGB", size)
    pixels = []
    for y in range(h):
        for x in range(w):
            base = 40 + (x * 150) // max(1, w - 1)
            pixels.append(
                tuple(
                    min(239, max(16, base + offset))
                    for offset in (10, 0, -15 + (y * 30) // max(1, h - 1))
                )
            )
    image.putdata(pixels)
    return image


def params(op):
    return {key: value for key, value in op.items() if key not in ("op", "v")}


def sample_float(lut, value):
    """Independent float-table interpolation oracle (test_render pattern)."""
    value = min(255.0, max(0.0, value))
    lower = int(value)
    if lower == 255:
        return float(lut[255])
    fraction = value - lower
    return lut[lower] + (lut[lower + 1] - lut[lower]) * fraction


def sequential_float(luts, value):
    current = float(value)
    for lut in luts:
        current = sample_float(lut, current)
    return current


class CurvesValidateTests(unittest.TestCase):
    def test_defaults_are_valid_and_identity(self):
        p = curves.validate({})
        self.assertEqual(list(p), ["master", "r", "g", "b"])
        for name in ("master", "r", "g", "b"):
            self.assertEqual(p[name], [[0.0, 0.0], [255.0, 255.0]])
        self.assertTrue(curves.is_identity({}))
        self.assertTrue(curves.is_identity(p))

    def test_points_normalise_to_float_pairs(self):
        p = curves.validate({"master": [[0, 0], (128, 128), [255, 255]]})
        self.assertEqual(p["master"], [[0.0, 0.0], [128.0, 128.0], [255.0, 255.0]])
        for entry in p["master"]:
            self.assertIsInstance(entry, list)
            for value in entry:
                self.assertIsInstance(value, float)

    def test_endpoints_must_be_pinned(self):
        bad = [
            {"master": [[1, 0], [255, 255]]},
            {"master": [[0, 0], [254, 255]]},
            {"r": [[0, 1], [255, 255]]},
            {"b": [[0, 0], [255, 254]]},
            {"g": [[0, 0], [128, 128], [255, 200]]},
        ]
        for case in bad:
            with self.subTest(case=case), self.assertRaises(ValueError):
                curves.validate(case)

    def test_in_values_must_be_strictly_increasing(self):
        bad = [
            {"master": [[0, 0], [128, 100], [128, 200], [255, 255]]},
            {"master": [[0, 0], [200, 100], [100, 200], [255, 255]]},
            {"r": [[0, 0], [0, 10], [255, 255]]},
        ]
        for case in bad:
            with self.subTest(case=case), self.assertRaises(ValueError):
                curves.validate(case)

    def test_out_values_must_be_non_decreasing(self):
        bad = [
            {"master": [[0, 0], [128, 200], [192, 100], [255, 255]]},
            {"g": [[0, 10], [255, 255]]},
        ]
        for case in bad:
            with self.subTest(case=case), self.assertRaises(ValueError):
                curves.validate(case)

    def test_pairs_and_counts_are_enforced(self):
        bad = [
            {"master": [[0, 0], [128]]},            # not a pair
            {"master": [[0, 0, 0], [255, 255]]},    # triple
            {"master": [[0, 0]]},                   # one point (< 2)
            {"master": []},                         # no points
            {"master": [[0, 0], "x"]},              # not a list
            {"master": "nope"},                     # not a list
        ]
        for case in bad:
            with self.subTest(case=case), self.assertRaises(ValueError):
                curves.validate(case)

    def test_every_entry_point_raises_on_bad_params(self):
        image = scene_rgb()
        bad = [
            {},
            {"bogus": 1},
            {"master": [[0, 1], [255, 255]]},
            {"r": [[0, 0], [100, 50], [255, 255], [1, 1]]},
        ]
        # {} is valid — only the invalid ones go through every entry point.
        for case in bad[1:]:
            for fn in (curves.validate, curves.is_identity, curves.lut):
                with self.subTest(case=case, fn=fn.__name__):
                    with self.assertRaises(ValueError):
                        fn(case)
            with self.subTest(case=case, fn="apply_pil"):
                with self.assertRaises(ValueError):
                    curves.apply_pil(image, case)

    def test_unknown_key_and_non_dict_raise(self):
        with self.assertRaises(ValueError):
            curves.validate({"master": [[0, 0], [255, 255]], "extra": 1})
        with self.assertRaises(ValueError):
            curves.validate([[0, 0], [255, 255]])

    def test_error_messages_name_the_parameter(self):
        with self.assertRaises(ValueError) as caught:
            curves.validate({"r": [[0, 0], [128, 100], [128, 200], [255, 255]]})
        self.assertIn("curves.r", str(caught.exception))

    def test_input_params_are_never_mutated(self):
        image = scene_rgb()
        p = {"master": [[0, 0], [64, 58], [255, 255]]}
        before = repr(p)
        curves.validate(p)
        curves.is_identity(p)
        curves.lut(p)
        curves.apply_pil(image, p)
        self.assertEqual(repr(p), before)


class CurvesIdentityTests(unittest.TestCase):
    def test_default_lut_is_the_identity_table(self):
        for table in curves.lut({}):
            self.assertEqual(table, [float(i) for i in range(256)])

    def test_default_apply_is_byte_identical_on_rgb_and_l(self):
        for image in (scene_rgb(), scene_rgb().convert("L")):
            with self.subTest(mode=image.mode):
                out = curves.apply_pil(image, {})
                self.assertIsNot(out, image)
                self.assertEqual(out.mode, image.mode)
                self.assertEqual(out.size, image.size)
                self.assertEqual(out.tobytes(), image.tobytes())

    def test_collinear_points_still_round_to_identity(self):
        p = {"master": [[0, 0], [64, 64], [255, 255]]}
        self.assertTrue(curves.is_identity(p))
        image = scene_rgb()
        out = curves.apply_pil(image, p)
        self.assertEqual(out.tobytes(), image.tobytes())

    def test_a_real_curve_is_not_identity(self):
        self.assertFalse(curves.is_identity({"master": LIGHT_S}))
        self.assertFalse(curves.is_identity({"b": STRONG_S}))
        self.assertFalse(curves.is_identity({} | {"r": [[0, 0], [128, 64], [255, 255]]}))


class CurvesMonotoneTests(unittest.TestCase):
    POINT_SETS = [
        [[0, 0], [255, 255]],
        LIGHT_S,
        STRONG_S,
        [[0, 0], [64, 44], [128, 128], [192, 212], [255, 255]],
        [[0, 0], [10, 0], [12, 255], [255, 255]],      # steep step
        [[0, 0], [128, 0], [255, 255]],                 # flat then rise
        [[0, 0], [32, 10], [64, 10], [96, 200], [255, 255]],  # plateau
        [[0, 0], [1, 255], [255, 255]],                 # immediate jump
    ]

    def test_samples_are_monotone_bounded_and_pinned(self):
        for points in self.POINT_SETS:
            with self.subTest(points=points):
                samples = curves.sample_curve(points)
                self.assertEqual(len(samples), 256)
                self.assertEqual(samples[0], 0.0)
                self.assertEqual(samples[255], 255.0)
                for a, b in zip(samples, samples[1:]):
                    self.assertLessEqual(a, b + 1e-9)
                for value in samples:
                    self.assertGreaterEqual(value, 0.0)
                    self.assertLessEqual(value, 255.0)

    def test_no_overshoot_inside_any_segment(self):
        for points in self.POINT_SETS:
            # Evaluate the monotone cubic itself between the control
            # points, through the op's own tangent and evaluation
            # helpers (a 256-entry table is sampled only at integers).
            knots = [list(point) for point in points]
            tangents = curves._tangents(knots)
            evaluate = lambda x: curves._value_at(knots, tangents, x)
            for (x0, y0), (x1, _y1) in zip(points, points[1:]):
                low = min(y0, _y1)
                high = max(y0, _y1)
                for step in range(11):
                    x = x0 + (x1 - x0) * step / 10.0
                    value = evaluate(x)
                    self.assertGreaterEqual(value, low - 1e-9)
                    self.assertLessEqual(value, high + 1e-9)

    def test_flat_plateau_stays_flat(self):
        plateau = [[0, 0], [64, 100], [128, 100], [192, 100], [255, 255]]
        samples = curves.sample_curve(plateau)
        for value in samples[64:193]:
            self.assertAlmostEqual(value, 100.0, places=6)

    def test_composed_tables_stay_monotone(self):
        p = curves.validate(
            {"master": STRONG_S, "r": LIGHT_S, "g": LIGHT_S, "b": STRONG_S}
        )
        for table in curves.lut(p):
            self.assertEqual(table[0], 0.0)
            self.assertEqual(table[255], 255.0)
            for a, b in zip(table, table[1:]):
                self.assertLessEqual(a, b + 1e-9)

    def test_control_points_are_hit_exactly(self):
        samples = curves.sample_curve(LIGHT_S)
        self.assertAlmostEqual(samples[64], 58.0, places=9)
        self.assertAlmostEqual(samples[192], 200.0, places=9)
        strong = curves.sample_curve(STRONG_S)
        self.assertAlmostEqual(strong[64], 44.0, places=9)
        self.assertAlmostEqual(strong[192], 212.0, places=9)


class CurvesLutFusionTests(unittest.TestCase):
    def fusion_ops(self):
        # A Recipe must follow the canonical op order, so levels comes
        # before curves; the float oracle below is composed in this
        # same order.
        return [
            {"op": "neutral", "v": 1, "gains": [1.15, 0.95, 0.9]},
            {"op": "levels", "v": 1, "black": 10, "mid": 1.4, "white": 240},
            {"op": "curves", "v": 1, "master": STRONG_S, "r": LIGHT_S},
        ]

    def fusion_luts(self, ops):
        modules = {"neutral": neutral, "curves": curves, "levels": levels}
        return [modules[op["op"]].lut(params(op)) for op in ops]

    def test_lut_declares_three_256_float_tables_in_range(self):
        p = curves.validate({"master": STRONG_S, "r": LIGHT_S})
        luts = curves.lut(p)
        self.assertEqual(len(luts), 3)
        for channel in luts:
            self.assertEqual(len(channel), 256)
            for value in channel:
                self.assertIsInstance(value, float)
                self.assertTrue(0.0 <= value <= 255.0, value)

    def test_fused_lut_matches_sequential_float_on_all_256_inputs(self):
        ops = self.fusion_ops()
        luts = self.fusion_luts(ops)

        fused = render_module._compose_luts(luts)

        for channel in range(3):
            for value in range(256):
                with self.subTest(channel=channel, input=value):
                    expected = sequential_float(
                        [op_luts[channel] for op_luts in luts], value
                    )
                    self.assertLessEqual(abs(fused[channel][value] - expected), 0.5)

    def test_render_equals_sequential_application_within_half_lsb(self):
        image = ramp_rgb()
        before = image.tobytes()
        ops = self.fusion_ops()
        luts = self.fusion_luts(ops)

        rendered, steps = render_module.render(image, Recipe(ops=ops))

        self.assertEqual(steps, ["white balance", "levels", "curves"])
        for value in range(256):
            for channel in range(3):
                expected = sequential_float(
                    [op_luts[channel] for op_luts in luts], value
                )
                actual = rendered.getpixel((value, 0))[channel]
                self.assertLessEqual(abs(actual - expected), 0.5)
                self.assertEqual(actual, int(round(expected)))
        self.assertEqual(image.tobytes(), before)

    def test_a_single_curves_op_renders_exactly_like_apply_pil(self):
        image = ramp_rgb()
        op = {"op": "curves", "v": 1, "master": LIGHT_S}

        rendered, steps = render_module.render(image, Recipe(ops=[op]))

        self.assertEqual(steps, ["curves"])
        expected = curves.apply_pil(image, params(op))
        self.assertEqual(rendered.tobytes(), expected.tobytes())
        self.assertEqual(image.tobytes(), ramp_rgb().tobytes())


class CurvesApplyTests(unittest.TestCase):
    def test_apply_pil_matches_the_rounded_lut_on_a_ramp(self):
        p = curves.validate({"master": STRONG_S, "r": LIGHT_S})
        table = [
            int(round(value)) for channel in curves.lut(p) for value in channel
        ]
        ramp = ramp_rgb()
        self.assertEqual(
            ramp.point(table).tobytes(), curves.apply_pil(ramp, p).tobytes()
        )

    def test_l_mode_applies_the_shared_channel_table(self):
        p = curves.validate({"master": STRONG_S})
        tables = curves.lut(p)
        self.assertEqual(tables[0], tables[1])
        self.assertEqual(tables[1], tables[2])
        ramp_l = Image.new("L", (256, 1))
        ramp_l.putdata(list(range(256)))
        out = curves.apply_pil(ramp_l, p)
        self.assertEqual(out.mode, "L")
        expected = ramp_l.point([int(round(v)) for v in tables[0]])
        self.assertEqual(out.tobytes(), expected.tobytes())

    def test_l_mode_with_channel_curves_raises(self):
        ramp_l = Image.new("L", (4, 4), (10, 20, 30, 40)[0])
        with self.assertRaises(ValueError):
            curves.apply_pil(ramp_l, {"r": LIGHT_S})
        # ... while identical channel curves are fine (the engine's rule).
        shared = curves.apply_pil(ramp_l, {"r": LIGHT_S, "g": LIGHT_S, "b": LIGHT_S})
        self.assertEqual(shared.mode, "L")

    def test_inputs_and_files_stay_untouched(self):
        image = scene_rgb()
        before = image.tobytes()
        p = curves.validate({"master": LIGHT_S})
        curves.apply_pil(image, p)
        self.assertEqual(image.tobytes(), before)

        scratch = Path(
            tempfile.mkdtemp(prefix="pn-curves-tests-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, scratch, True)
        source = scratch / "original.tiff"
        scene_rgb().save(source, format="TIFF")
        file_before = source.read_bytes()
        with Image.open(source) as opened:
            curves.apply_pil(opened, p)
        self.assertEqual(source.read_bytes(), file_before)

    def test_render_file_keeps_the_source_byte_identical(self):
        scratch = Path(
            tempfile.mkdtemp(prefix="pn-curves-render-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, scratch, True)
        source = scratch / "capture.tiff"
        ramp_rgb().save(source, format="TIFF")
        before = source.read_bytes()
        recipe = Recipe(
            ops=[{"op": "curves", "v": 1, "master": STRONG_S}],
            app="Densilume Studio test",
        )

        result = render_module.render_file(
            source, recipe, scratch / "out" / "rendered.tiff"
        )

        self.assertTrue(result["success"], result)
        self.assertEqual(result["steps"], ["curves"])
        self.assertTrue(result["input_unchanged"])
        self.assertEqual(source.read_bytes(), before)


# PRESETS lives in the GTK panel module, so these need GTK too: without
# this guard the GTK-free venv run failed with a NameError (issue #156).
@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CurvesPresetTests(unittest.TestCase):
    def test_presets_are_valid_and_monotone(self):
        for name, points in PRESETS:
            with self.subTest(preset=name):
                p = curves.validate({"master": points})
                samples = curves.sample_curve(p["master"])
                self.assertEqual(samples[0], 0.0)
                self.assertEqual(samples[255], 255.0)
                for a, b in zip(samples, samples[1:]):
                    self.assertLessEqual(a, b + 1e-9)

    def test_the_linear_preset_is_identity(self):
        # PRESETS entries are (label, points): the label is a dropdown
        # string, never a parameter name.
        label, linear = PRESETS[0]
        self.assertEqual(label, "Linear")
        self.assertEqual(linear, curves.DEFAULT_POINTS)
        self.assertTrue(curves.is_identity({"master": linear}))

    def test_s_presets_pull_shadows_down_and_highlights_up(self):
        by_name = dict(PRESETS)
        light = curves.sample_curve(by_name["Light S"])
        self.assertLess(light[64], 64)
        self.assertGreater(light[192], 192)
        strong = curves.sample_curve(by_name["Strong S"])
        self.assertLess(strong[64], 64)
        self.assertGreater(strong[192], 192)
        # The strong preset pulls harder than the light one.
        self.assertLess(strong[64], light[64])
        self.assertGreater(strong[192], light[192])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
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
class CurvesWidgetTests(_DisplayTestCase):
    def make_widget(self, allocate=True):
        from gi.repository import Gdk

        widget = CurvesWidget()
        if allocate:
            rect = Gdk.Rectangle()
            rect.x, rect.y = 0, 0
            rect.width, rect.height = CURVES_WIDTH, CURVES_HEIGHT
            widget.size_allocate(rect, -1)
        return widget

    def test_state_defaults(self):
        widget = self.make_widget()
        self.assertEqual(
            widget.get_points()["master"], [[0.0, 0.0], [255.0, 255.0]]
        )
        self.assertEqual(widget.get_channel(), "master")
        self.assertIsNone(widget.get_counts())
        self.assertIsNone(widget.get_selected())

    def test_set_source_computes_the_histogram(self):
        widget = self.make_widget()
        widget.set_source(Image.new("RGB", (40, 30), (200, 10, 30)))
        counts = widget.get_counts()
        self.assertIsNotNone(counts)
        self.assertEqual(len(counts["red"]), 256)
        self.assertEqual(counts["red"][200], 40 * 30)
        widget.set_source(None)
        self.assertIsNone(widget.get_counts())

    def test_dragging_a_point_moves_it_and_fires_changed(self):
        widget = self.make_widget()
        widget.set_points({"master": [[0, 0], [64, 58], [255, 255]]})
        fired = []
        widget.on_changed = lambda: fired.append(1)
        px, py = widget._point_px(1)
        widget._on_drag_begin(None, px, py)
        widget._on_drag_update(None, 20.0, -10.0)
        self.assertEqual(len(fired), 1)
        moved = widget.get_points()["master"][1]
        self.assertGreater(moved[0], 64.0)
        self.assertGreater(moved[1], 58.0)   # -10 px is UP: out-value rises
        widget._on_drag_end(None, 20.0, -10.0)
        self.assertEqual(len(fired), 1)      # dragging never adds

    def test_drag_clamps_inside_the_neighbours(self):
        widget = self.make_widget()
        widget.set_points(
            {"master": [[0, 0], [10, 100], [12, 101], [255, 255]]}
        )
        fired = []
        widget.on_changed = lambda: fired.append(1)
        px, py = widget._point_px(1)
        widget._on_drag_begin(None, px, py)
        widget._on_drag_update(None, 5000.0, -5000.0)  # far up-right
        points = widget.get_points()["master"]
        # in stays strictly between 0 and 12; out clamps to <= 101.
        self.assertGreater(points[1][0], 0.0)
        self.assertLess(points[1][0], 12.0)
        self.assertLessEqual(points[1][1], 101.0)
        self.assertGreaterEqual(points[1][1], 100.0)
        self.assertTrue(fired)

    def test_moved_points_keep_whole_number_in_values(self):
        """Review fix: no 63.999999 in-values, one step from each neighbour."""
        widget = self.make_widget()
        widget.set_points({"master": [[0, 0], [10, 100], [12, 101], [255, 255]]})
        self.assertTrue(widget.move_point(1, 11.6, 100.5))
        self.assertEqual(widget.get_points()["master"][1], [11.0, 100.5])
        widget.move_point(1, 400.0, 100.0)   # pushed past the next point
        self.assertEqual(widget.get_points()["master"][1][0], 11.0)
        for x, _y in widget.get_points()["master"]:
            self.assertEqual(x, int(x))

    def test_a_point_with_no_room_moves_only_vertically(self):
        widget = self.make_widget()
        widget.set_points({"master": [[0, 0], [10, 100], [11, 101], [255, 255]]})
        self.assertTrue(widget.move_point(1, 50.0, 100.5))
        self.assertEqual(widget.get_points()["master"][1], [10.0, 100.5])

    def test_endpoints_are_pinned_against_dragging(self):
        widget = self.make_widget()
        fired = []
        widget.on_changed = lambda: fired.append(1)
        for index in (0, 1):   # first: only interior points are grabbable
            px, py = widget._point_px(index)
            widget._on_drag_begin(None, px, py)
            widget._on_drag_update(None, 40.0, 40.0)
        self.assertEqual(fired, [])
        self.assertEqual(
            widget.get_points()["master"], [[0.0, 0.0], [255.0, 255.0]]
        )

    def test_tap_on_the_curve_adds_a_point_and_fires(self):
        widget = self.make_widget()
        fired = []
        widget.on_changed = lambda: fired.append(1)
        # A tap at the middle of the identity curve (on the line).
        px = CURVES_WIDTH / 2.0
        py = CURVES_HEIGHT / 2.0
        widget._drag_origin = (px, py)
        widget._drag_index = None
        widget._on_drag_end(None, 0.0, 0.0)
        points = widget.get_points()["master"]
        self.assertEqual(len(points), 3)
        self.assertEqual(fired, [1])
        # The added point sits strictly inside with a monotone out-value.
        self.assertGreater(points[1][0], 0.0)
        self.assertLess(points[1][0], 255.0)
        self.assertGreaterEqual(points[1][1], 0.0)
        self.assertLessEqual(points[1][1], 255.0)

    def test_tap_off_the_curve_does_not_add(self):
        widget = self.make_widget()
        fired = []
        widget.on_changed = lambda: fired.append(1)
        widget._drag_origin = (10.0, 10.0)   # top-left, far from the line
        widget._drag_index = None
        widget._on_drag_end(None, 0.0, 0.0)
        self.assertEqual(len(widget.get_points()["master"]), 2)
        self.assertEqual(fired, [])

    def test_right_click_deletes_an_interior_point_but_never_an_end(self):
        widget = self.make_widget()
        widget.set_points({"master": [[0, 0], [64, 58], [255, 255]]})
        fired = []
        widget.on_changed = lambda: fired.append(1)
        px, py = widget._point_px(1)
        widget._on_secondary_released(None, 1, px, py)
        self.assertEqual(
            widget.get_points()["master"], [[0.0, 0.0], [255.0, 255.0]]
        )
        self.assertEqual(fired, [1])
        # End points refuse deletion.
        px, py = widget._point_px(0)
        widget._on_secondary_released(None, 1, px, py)
        self.assertEqual(len(widget.get_points()["master"]), 2)
        self.assertEqual(fired, [1])
        # Empty space does nothing.
        widget._on_secondary_released(None, 1, 5.0, CURVES_HEIGHT - 5.0)
        self.assertEqual(fired, [1])

    def test_set_channel_keeps_points_per_slot(self):
        widget = self.make_widget()
        widget.set_points({"r": LIGHT_S})
        widget.set_channel("r")
        self.assertEqual(widget.get_channel(), "r")
        self.assertEqual(len(widget.get_points()["r"]), 4)
        self.assertEqual(len(widget.get_points()["master"]), 2)
        # An unknown slot is refused, and the edited slot stays as it was.
        with self.assertRaises(ValueError):
            widget.set_channel("nope")
        self.assertEqual(widget.get_channel(), "r")

    def test_do_snapshot_renders_without_cairo(self):
        from gi.repository import Gtk

        widget = self.make_widget()
        snapshot = Gtk.Snapshot.new()
        widget.do_snapshot(snapshot)   # must not raise (never cairo)
        widget.set_source(Image.new("RGB", (40, 30), (200, 10, 30)))
        widget.set_points({"master": LIGHT_S, "r": STRONG_S})
        widget.set_selected(1)
        snapshot = Gtk.Snapshot.new()
        widget.do_snapshot(snapshot)
        widget.set_source(None)
        snapshot = Gtk.Snapshot.new()
        widget.do_snapshot(snapshot)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CurvesToolTests(_DisplayTestCase):
    def setUp(self):
        self.changes = []
        self.tool = CurvesTool(lambda: self.changes.append(1))

    def test_identity_gives_no_op(self):
        self.assertIsNone(self.tool.get_op())
        self.tool.set_params(None)
        self.assertIsNone(self.tool.get_op())
        # A preset back to Linear is off again.
        self.tool.set_params({"master": LIGHT_S})
        self.assertIsNotNone(self.tool.get_op())
        self.tool.preset_dropdown.set_selected(1)   # Linear
        self.assertIsNone(self.tool.get_op())

    def test_single_band_locks_the_channel_to_master_without_emitting(self):
        """Review fix: a grey file can only render the shared curve."""
        self.tool.channel_dropdown.set_selected(1)   # Red
        self.assertEqual(self.tool.widget.get_channel(), "r")
        self.tool.set_single_band(True)
        self.assertEqual(self.tool.widget.get_channel(), "master")
        self.assertEqual(self.tool.channel_dropdown.get_selected(), 0)
        self.assertFalse(self.tool.channel_dropdown.get_sensitive())
        self.assertEqual(
            self.tool.channel_dropdown.get_tooltip_text(),
            curves_panel.CHANNEL_SINGLE_BAND_TOOLTIP,
        )
        self.tool.set_single_band(False)
        self.assertTrue(self.tool.channel_dropdown.get_sensitive())
        self.assertEqual(
            self.tool.channel_dropdown.get_tooltip_text(),
            curves_panel.CHANNEL_TOOLTIP,
        )
        self.assertEqual(self.changes, [])

    def test_set_params_round_trips_without_emitting(self):
        p = curves.validate({"master": LIGHT_S, "b": STRONG_S})
        self.tool.set_params(p)
        self.assertEqual(self.changes, [])
        self.assertEqual(
            self.tool.get_op(),
            {"op": "curves", "v": 1, **p},
        )

    def test_widget_drag_emits_changed_through_the_tool(self):
        widget = self.tool.widget
        widget.set_points({"master": [[0, 0], [64, 58], [255, 255]]})
        px, py = widget._point_px(1)
        widget._on_drag_begin(None, px, py)
        widget._on_drag_update(None, 15.0, -5.0)
        self.assertEqual(len(self.changes), 1)
        op = self.tool.get_op()
        self.assertEqual(op["op"], "curves")
        self.assertGreater(op["master"][1][0], 64.0)

    def test_in_out_entry_moves_the_selected_point(self):
        widget = self.tool.widget
        widget.set_points({"master": [[0, 0], [64, 58], [192, 200], [255, 255]]})
        widget.set_selected(1)
        self.tool._sync_spins()
        self.assertTrue(self.tool.in_spin.get_sensitive())
        self.tool.in_spin.set_value(80)
        self.assertEqual(len(self.changes), 1)
        points = widget.get_points()["master"]
        self.assertEqual(points[1][0], 80.0)
        # Clamping comes back into the entry.
        self.tool.out_spin.set_value(400)
        self.assertEqual(len(self.changes), 2)
        self.assertEqual(widget.get_points()["master"][1][1], 200.0)
        self.assertEqual(self.tool.out_spin.get_value(), 200)

    def test_out_entry_respects_the_monotone_contract(self):
        widget = self.tool.widget
        widget.set_points({"master": [[0, 0], [64, 58], [255, 255]]})
        widget.set_selected(1)
        self.tool._sync_spins()
        self.tool.out_spin.set_value(0)   # cannot drop below the [0,0] end
        points = widget.get_points()["master"]
        self.assertEqual(points[1][1], 0.0)

    def test_spins_are_insensitive_without_an_interior_point(self):
        self.assertIsNone(self.tool.in_spin.get_sensitive() and None or None)
        self.assertFalse(self.tool.in_spin.get_sensitive())
        self.assertFalse(self.tool.out_spin.get_sensitive())
        self.tool.set_params({"master": [[0, 0], [64, 58], [255, 255]]})
        self.assertTrue(self.tool.in_spin.get_sensitive())

    def test_channel_switch_does_not_emit(self):
        self.tool.set_params({"r": LIGHT_S})
        self.changes.clear()
        self.tool.channel_dropdown.set_selected(1)   # Red
        self.assertEqual(self.tool.widget.get_channel(), "r")
        self.assertEqual(self.changes, [])

    def test_presets_apply_to_the_active_channel_and_emit(self):
        self.tool.channel_dropdown.set_selected(2)   # Green
        self.tool.preset_dropdown.set_selected(3)    # Strong S
        points = self.tool.widget.get_points()["g"]
        self.assertEqual(
            points, [[float(x), float(y)] for x, y in dict(PRESETS)["Strong S"]]
        )
        self.assertEqual(len(self.changes), 1)
        # The dropdown returns to its placeholder so it can fire again.
        self.assertEqual(self.tool.preset_dropdown.get_selected(), 0)
        self.tool.preset_dropdown.set_selected(2)    # Light S
        self.assertEqual(
            self.tool.widget.get_points()["g"],
            [[float(x), float(y)] for x, y in dict(PRESETS)["Light S"]],
        )
        self.assertEqual(len(self.changes), 2)

    def test_set_source_image_never_emits(self):
        self.tool.set_source_image(Image.new("RGB", (8, 8), (120, 130, 140)))
        self.assertIsNotNone(self.tool.widget.get_counts())
        self.tool.set_source_image(None)
        self.assertIsNone(self.tool.widget.get_counts())
        self.assertEqual(self.changes, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CurvesPanelTests(_DisplayTestCase):
    def setUp(self):
        self.panel = AdjustmentPanel()
        self.changes = []
        self.panel.connect("changed", lambda panel: self.changes.append(1))

    def test_the_panel_has_the_curves_tool(self):
        self.assertTrue(self.panel.has_tool("curves"))
        self.assertTrue(self.panel.focus_tool("curves"))

    def test_set_single_band_reaches_the_curves_tool(self):
        self.panel.set_single_band(True)
        self.assertFalse(
            self.panel.tools["curves"].channel_dropdown.get_sensitive()
        )
        self.panel.set_single_band(False)
        self.assertTrue(self.panel.tools["curves"].channel_dropdown.get_sensitive())
        self.assertEqual(self.changes, [])

    def test_set_source_image_feeds_the_curve_histogram_without_emitting(self):
        self.panel.set_source_image(Image.new("RGB", (8, 8), (120, 130, 140)))
        self.assertIsNotNone(self.panel.tools["curves"].widget.get_counts())
        self.assertEqual(self.changes, [])
        self.panel.set_source_image(None)
        self.assertIsNone(self.panel.tools["curves"].widget.get_counts())
        self.assertEqual(self.changes, [])

    def test_drag_emits_panel_changed_and_lands_in_canonical_order(self):
        self.panel.set_recipe(
            Recipe(
                ops=[
                    {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240},
                    {"op": "grain", "v": 1, "strength": 3},
                ]
            )
        )
        self.assertEqual(self.changes, [])
        widget = self.panel.tools["curves"].widget
        widget.set_points({"master": [[0, 0], [64, 58], [255, 255]]})
        px, py = widget._point_px(1)
        widget._on_drag_begin(None, px, py)
        widget._on_drag_update(None, 10.0, 5.0)
        self.assertEqual(len(self.changes), 1)
        op_ids = [op["op"] for op in self.panel.get_recipe().ops]
        self.assertEqual(op_ids, ["levels", "curves", "grain"])

    def test_set_recipe_round_trips_a_curves_op(self):
        recipe = Recipe(
            ops=[{"op": "curves", "v": 1, "master": STRONG_S, "r": LIGHT_S}]
        )
        self.panel.set_recipe(recipe)
        self.assertEqual(self.changes, [])
        self.assertEqual(
            self.panel.get_recipe().to_dict()["ops"], recipe.to_dict()["ops"]
        )

    def test_identity_controls_leave_no_curves_op(self):
        self.assertEqual(self.panel.get_recipe().ops, [])
        widget = self.panel.tools["curves"].widget
        widget.set_points({"master": [[0, 0], [64, 58], [255, 255]]})
        widget.set_selected(1)
        widget.move_point(1, 64.0, 58.0)   # already there: no change
        widget.delete_point(1)
        widget._fire()
        self.assertEqual(self.panel.get_recipe().ops, [])


if __name__ == "__main__":
    unittest.main()
