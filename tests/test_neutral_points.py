"""Issue #80 (PAR-13): multiple neutral points and black/white-point pipettes.

Layers (the scanner and installed tools are never involved):

1. ``NeutralPointGainsTests`` (headless) — ``adjust.neutral_point_gains``:
   one point is exactly ``adjust.white_balance_gains``; 2–4 grey patches
   under a pure per-channel cast all render neutral within 1 level; the
   gains stay in the op's 0..255 bounds; the ValueError contract.

2. ``NeutralOpPointsTests`` (headless) — the additive ``points`` param
   of the ``neutral`` op: ``VERSION`` stays 1, validation and
   normalisation, ValueError naming ``neutral.points``, points never
   change pixels, recipes without points normalise (and render) exactly
   as before, the exposure-dict ``wb_points`` mapping, and a copied
   white balance travelling without its markers.

3. ``SamplingTests`` (headless) — ``studio.pipettes``: a neutral point is
   sampled from the image AFTER the ops before ``neutral`` (a retouch
   clone stroke is seen, a later ``levels`` op is not), a black/white
   point after the ops before ``levels`` (the white balance is seen),
   the 4-patch fixture end to end, black/white picks rendering to 0/255
   per channel, and the original file's bytes unchanged.
   ``RemapPointsTests`` (headless) — ``pipettes.remap_points``: a moved
   or resized box keeps each point on its spot, a point the new box no
   longer covers is dropped (edges stay), samples are kept, inputs never
   change, and the ValueError contract.

4. ``PinCanvasTests`` / ``NeutralToolTests`` / ``EditPanePipetteTests`` /
   ``PreviewWindowPipetteTests`` (display canary) — canvas pins add,
   move (one ``on_pin_moved`` per drag) and clear, and a wobble within
   ``PIN_DRAG_THRESHOLD_PX`` is a click, not a move; the White balance
   tool emits "changed" ONCE per add/move/remove; the Edit pane's
   pipettes make one undo step per pick; the Preview window's
   ``Use as white balance`` keeps its one-point result, its markers
   follow the selected exposure, and choosing another canvas tool or
   emptying the selection cancels a waiting pipette. Clicks sent in the
   order GTK delivers them (``gtk_click``: drag-end before ``released``)
   reach ``Add Point``, the black/white pipettes and the Preview
   window's ``Pick Color`` tool (River, 2026-12-21: before the fix no
   such click ever reached them in the running app).
   ``PreviewWindowBoxEditTests`` (display canary) — River's decision of
   2026-12-21: moving or resizing an exposure box (by drag or in one
   call) keeps each marker on the same mm of the scanner bed, drops the
   markers the box no longer covers, never changes the gains, and
   remaps once per drag from the drag-start box; a small wobble on a
   marker does not move it.

The v1 golden itself is pinned by ``tests/test_exposure_golden.py``,
which this issue leaves unchanged.

Issue: https://github.com/NRC2021/densilume/issues/80

Run from the repo root:

    python3 -m unittest tests.test_neutral_points -v
"""

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

from PIL import Image  # noqa: E402

from studio import adjust, pipettes  # noqa: E402
from studio import ops as oplib  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402
from studio.jobs import apply_exposure_adjustments  # noqa: E402
from studio.ops import neutral as neutral_op  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from studio.recipe_edit import RecipeClipboard, pick_ops  # noqa: E402
from studio.render import render  # noqa: E402


def _gtk_available():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401
    except Exception:
        return False
    return True


GTK_AVAILABLE = _gtk_available()

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: A pure per-channel gain cast and four grey levels (issue #80 fixture).
CAST = (1.2, 1.0, 0.75)
GREYS = (50, 100, 150, 200)
PATCH = 20


def make_scratch_dir():
    return Path(tempfile.mkdtemp(prefix="pn-neutral-points-", dir=_SCRATCH_BASE)).resolve()


def cast_patches(count=4):
    """``count`` 20x20 grey patches side by side, each under :data:`CAST`."""
    image = Image.new("RGB", (PATCH * count, PATCH))
    for index, grey in enumerate(GREYS[:count]):
        colour = tuple(int(round(k * grey)) for k in CAST)
        image.paste(colour, (index * PATCH, 0, (index + 1) * PATCH, PATCH))
    return image


def patch_centre(index, count=4):
    """Normalised centre of patch ``index``."""
    return ((index * PATCH + PATCH / 2) / (PATCH * count), 0.5)


def assert_neutral(case, pixel, tolerance=1):
    case.assertLessEqual(max(pixel[:3]) - min(pixel[:3]), tolerance, pixel)


def neutral_recipe(points, extra_ops=()):
    gains = pipettes.points_gains(points)
    ops_list = [{"op": "neutral", "v": 1, "gains": gains, "points": points}]
    ops_list.extend(extra_ops)
    return Recipe(ops=ops_list)


# --- 1. gains -------------------------------------------------------------


class NeutralPointGainsTests(unittest.TestCase):
    def test_one_point_is_exactly_white_balance_gains(self):
        for sample in ((200, 100, 50), (12.5, 240.0, 99.9), (0, 30, 255), (1, 1, 1)):
            with self.subTest(sample=sample):
                self.assertEqual(
                    adjust.neutral_point_gains([sample]),
                    adjust.white_balance_gains(sample),
                )

    def test_two_to_four_cast_patches_all_render_neutral(self):
        for count in (2, 3, 4):
            with self.subTest(count=count):
                image = cast_patches(count)
                samples = [
                    pipettes.sample_mean(image, *patch_centre(i, count))
                    for i in range(count)
                ]
                gains = adjust.neutral_point_gains(samples)
                out = adjust.apply_white_balance(image, gains)
                for i in range(count):
                    x, y = pipettes.pixel_at(out.size, *patch_centre(i, count))
                    assert_neutral(self, out.getpixel((x, y)))

    def test_least_squares_matches_the_closed_form(self):
        samples = [(200, 100, 50), (90, 120, 160), (30, 30, 60)]
        gains = adjust.neutral_point_gains(samples)
        for channel in range(3):
            num = sum(
                s[channel] * (0.299 * s[0] + 0.587 * s[1] + 0.114 * s[2]) for s in samples
            )
            den = sum(s[channel] ** 2 for s in samples)
            self.assertAlmostEqual(gains[channel], num / den, places=12)

    def test_gains_stay_in_the_op_bounds(self):
        extreme = [(255, 1, 1), (1, 255, 1), (1, 1, 255), (0, 0, 255)]
        gains = adjust.neutral_point_gains(extreme)
        for gain in gains:
            self.assertTrue(0.0 <= gain <= 255.0, gain)
        neutral_op.validate({"gains": list(gains)})

    def test_value_error_contract(self):
        for bad in (
            [],
            [(1, 2, 3)] * 5,
            [(0, 0, 0)],
            [(1, 2)],
            [(1, 2, -3)],
            [("a", 2, 3)],
            [(1, 2, float("nan"))],
            None,
            42,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                adjust.neutral_point_gains(bad)


# --- 2. the op's additive points param --------------------------------------


POINT = {"x": 0.25, "y": 0.5, "rgb": [240, 100, 38]}


class NeutralOpPointsTests(unittest.TestCase):
    def test_version_stays_one(self):
        self.assertEqual(neutral_op.VERSION, 1)
        self.assertNotIn("points", [param.name for param in neutral_op.PARAMS])

    def test_absent_points_stay_absent(self):
        self.assertEqual(neutral_op.validate({"gains": [1, 2, 0.5]}), {"gains": [1.0, 2.0, 0.5]})
        self.assertEqual(neutral_op.validate({}), {"gains": [1.0, 1.0, 1.0]})

    def test_points_are_normalised(self):
        params = neutral_op.validate(
            {"gains": [1, 1, 1], "points": ({"x": 1, "y": 0, "rgb": (1, 2, 3)},)}
        )
        self.assertEqual(params["points"], [{"x": 1.0, "y": 0.0, "rgb": [1.0, 2.0, 3.0]}])
        checked = oplib.validate_op({"op": "neutral", "v": 1, "gains": [1, 1, 1], "points": [POINT]})
        self.assertEqual(checked["points"][0]["rgb"], [240.0, 100.0, 38.0])

    def test_bad_points_raise_naming_neutral_points(self):
        bad_cases = {
            "none": None,
            "not a list": "points",
            "empty": [],
            "five": [POINT] * 5,
            "not a dict": [[0.1, 0.2, 1, 2, 3]],
            "unknown key": [{**POINT, "r": 2}],
            "missing rgb": [{"x": 0.1, "y": 0.2}],
            "x above 1": [{**POINT, "x": 1.5}],
            "y below 0": [{**POINT, "y": -0.1}],
            "bool x": [{**POINT, "x": True}],
            "rgb short": [{**POINT, "rgb": [1, 2]}],
            "rgb above 255": [{**POINT, "rgb": [1, 2, 256]}],
            "rgb nan": [{**POINT, "rgb": [1, 2, float("nan")]}],
            "rgb black": [{**POINT, "rgb": [0, 0, 0]}],
        }
        for label, points in bad_cases.items():
            params = {"gains": [1, 1, 1], "points": points}
            with self.subTest(case=label):
                with self.assertRaisesRegex(ValueError, r"neutral\.points"):
                    neutral_op.validate(params)
                with self.assertRaises(ValueError):
                    neutral_op.apply_pil(Image.new("RGB", (2, 2)), params)
                with self.assertRaises(ValueError):
                    neutral_op.is_identity(params)

    def test_points_never_change_pixels(self):
        image = cast_patches()
        gains = [1.1, 0.95, 1.3]
        plain = neutral_op.apply_pil(image, {"gains": gains})
        with_points = neutral_op.apply_pil(image, {"gains": gains, "points": [POINT]})
        self.assertEqual(plain.tobytes(), with_points.tobytes())
        self.assertEqual(neutral_op.lut({"gains": gains}), neutral_op.lut({"gains": gains, "points": [POINT]}))
        fused_plain = render(image, Recipe(ops=[
            {"op": "neutral", "v": 1, "gains": gains},
            {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240},
        ]))[0]
        fused_points = render(image, Recipe(ops=[
            {"op": "neutral", "v": 1, "gains": gains, "points": [POINT]},
            {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240},
        ]))[0]
        self.assertEqual(fused_plain.tobytes(), fused_points.tobytes())

    def test_recipes_without_points_render_as_before(self):
        image = cast_patches()
        gains = (1.15, 0.95, 0.9)
        rec = Recipe(ops=[{"op": "neutral", "v": 1, "gains": list(gains)}])
        self.assertNotIn("points", rec.to_dict()["ops"][0])
        self.assertEqual(
            render(image, rec)[0].tobytes(),
            adjust.apply_white_balance(image, gains).tobytes(),
        )

    def test_exposure_dict_carries_points_without_changing_output(self):
        exposure = {"wb_gains": (1.15, 0.95, 0.9), "levels": (5, 1.2, 250)}
        plain = recipe_module.exposure_to_recipe(exposure)
        self.assertNotIn("points", plain.ops[0])
        with_points = recipe_module.exposure_to_recipe({**exposure, "wb_points": [POINT]})
        self.assertEqual(with_points.ops[0]["points"][0]["x"], 0.25)
        settings = recipe_module.exposure_settings_from_recipe(with_points)
        self.assertEqual(settings["wb_points"], with_points.ops[0]["points"])
        self.assertEqual(recipe_module.recipe_to_exposure(with_points)["wb_points"], settings["wb_points"])
        self.assertIsNone(recipe_module.exposure_settings_from_recipe(plain)["wb_points"])
        image = cast_patches()
        a, steps_a = apply_exposure_adjustments(image, exposure)
        b, steps_b = apply_exposure_adjustments(image, {**exposure, "wb_points": [POINT]})
        self.assertEqual(a.tobytes(), b.tobytes())
        self.assertEqual(steps_a, steps_b)

    def test_copied_white_balance_travels_without_its_markers(self):
        rec = Recipe(ops=[{"op": "neutral", "v": 1, "gains": [1.1, 1.0, 0.9], "points": [POINT]}])
        self.assertEqual(pick_ops(rec), [{"op": "neutral", "v": 1, "gains": [1.1, 1.0, 0.9]}])
        self.assertIn("points", rec.ops[0])  # the source recipe is untouched
        clipboard = RecipeClipboard()
        clipboard.copy(rec)
        pasted = clipboard.paste_onto(Recipe())
        self.assertNotIn("points", pasted.ops[0])


# --- 3. sampling where the op acts --------------------------------------------


class SamplingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_no_ops_before_means_the_source_itself(self):
        image = cast_patches()
        rec = Recipe(ops=[{"op": "levels", "v": 1, "black": 40, "mid": 1.0, "white": 200}])
        self.assertIs(pipettes.op_input(image, rec, "neutral"), image)
        # The later levels op is NOT in the neutral sample.
        self.assertEqual(
            pipettes.sample_for(image, rec, "neutral", *patch_centre(0)),
            [float(round(k * GREYS[0])) for k in CAST],
        )

    def test_neutral_samples_after_the_ops_before_it(self):
        left, right = (200, 100, 50), (60, 120, 180)
        image = Image.new("RGB", (40, 20), left)
        image.paste(right, (20, 0, 40, 20))
        stroke = {
            "mode": "clone",
            "points": [[0.25, 0.5]],
            "radius": 0.15,
            "hardness": 1.0,
            "offset": [0.5, 0.0],
        }
        rec = Recipe(ops=[{"op": "retouch", "v": 1, "strokes": [stroke]}])
        self.assertEqual(pipettes.ops_before(rec, "neutral"), 1)
        raw = pipettes.sample_mean(image, 0.25, 0.5, radius=1)
        seen = pipettes.sample_for(image, rec, "neutral", 0.25, 0.5, radius=1)
        self.assertEqual(raw, [float(v) for v in left])
        for got, want in zip(seen, right):
            self.assertAlmostEqual(got, want, delta=1.0)

    def test_levels_pipettes_sample_after_white_balance(self):
        image = Image.new("RGB", (10, 10), (20, 30, 40))
        rec = Recipe(ops=[{"op": "neutral", "v": 1, "gains": [1.5, 1.0, 0.5]}])
        self.assertEqual(pipettes.sample_for(image, rec, "black", 0.5, 0.5), [30.0, 30.0, 20.0])

    def test_four_point_fixture_end_to_end(self):
        image = cast_patches(4)
        before = image.tobytes()
        points = [
            pipettes.neutral_point(fx, fy, pipettes.sample_for(image, Recipe(), "neutral", fx, fy))
            for fx, fy in (patch_centre(i) for i in range(4))
        ]
        rec = neutral_recipe(points)
        out = render(image, rec)[0]
        for fx, fy in (patch_centre(i) for i in range(4)):
            assert_neutral(self, out.getpixel(pipettes.pixel_at(out.size, fx, fy)))
        self.assertEqual(image.tobytes(), before)

    def test_black_and_white_picks_render_to_zero_and_full(self):
        dark, mid, bright = (20, 30, 40), (90, 110, 130), (160, 220, 240)
        image = Image.new("RGB", (30, 10))
        for index, colour in enumerate((dark, mid, bright)):
            image.paste(colour, (index * 10, 0, (index + 1) * 10, 10))
        wb = {"op": "neutral", "v": 1, "gains": [1.5, 1.0, 0.5]}
        rec = Recipe(ops=[wb])
        black_rgb = pipettes.sample_for(image, rec, "black", 1 / 6, 0.5)
        white_rgb = pipettes.sample_for(image, rec, "white", 5 / 6, 0.5)
        params = pipettes.levels_with_pick(None, "black", black_rgb)
        params = pipettes.levels_with_pick(params, "white", white_rgb)
        self.assertEqual(params["r"], [30, 1.0, 240])
        self.assertEqual(params["g"], [30, 1.0, 220])
        self.assertEqual(params["b"], [20, 1.0, 120])
        out = render(image, Recipe(ops=[wb, {"op": "levels", "v": 1, **params}]))[0]
        self.assertEqual(out.getpixel((5, 5)), (0, 0, 0))
        self.assertEqual(out.getpixel((25, 5)), (255, 255, 255))

    def test_levels_pick_keeps_black_below_white(self):
        params = pipettes.levels_with_pick(
            {"black": 0, "mid": 1.0, "white": 100}, "black", (150, 99, 10)
        )
        self.assertEqual(params["r"], [99, 1.0, 100])
        self.assertEqual(params["g"], [99, 1.0, 100])
        self.assertEqual(params["b"], [10, 1.0, 100])
        params = pipettes.levels_with_pick(params, "white", (0, 50, 5))
        self.assertEqual(params["r"][2], 100)  # black 99 -> white at least 100
        self.assertEqual(params["b"][2], 11)
        for bad in (("grey", (1, 2, 3)), ("black", (1, 2)), ("white", (1, 2, 300))):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pipettes.levels_with_pick(None, *bad)

    def test_a_grey_file_pick_sets_the_master_levels(self):
        """One grey channel: the pick moves the master point, no override.

        Per-channel overrides on a grey file hide the master values, and
        the Levels card locks them away there, so a pick that wrote
        overrides would be invisible and would leave the master rows
        doing nothing.
        """
        params = pipettes.levels_with_pick(None, "black", (30, 30, 30), single_band=True)
        self.assertEqual(params, {"black": 30, "mid": 1.0, "white": 255})
        params = pipettes.levels_with_pick(params, "white", (200, 200, 200), single_band=True)
        self.assertEqual(params, {"black": 30, "mid": 1.0, "white": 200})
        # Equal overrides (all a grey file can render) fold into the master.
        folded = pipettes.levels_with_pick(
            {"black": 0, "mid": 1.0, "white": 255,
             "r": [10, 1.5, 250], "g": [10, 1.5, 250], "b": [10, 1.5, 250]},
            "white", (120, 120, 120), single_band=True,
        )
        self.assertEqual(folded, {"black": 10, "mid": 1.5, "white": 120})
        # Black stays below white on the master triple too.
        self.assertEqual(
            pipettes.levels_with_pick(
                {"black": 0, "mid": 1.0, "white": 100}, "black", (150, 150, 150),
                single_band=True,
            ),
            {"black": 99, "mid": 1.0, "white": 100},
        )
        grey = Image.new("L", (4, 1), 30)
        grey.putpixel((3, 0), 200)
        params = pipettes.levels_with_pick(None, "black", (30, 30, 30), single_band=True)
        params = pipettes.levels_with_pick(params, "white", (200, 200, 200), single_band=True)
        out = render(grey, Recipe(ops=[{"op": "levels", "v": 1, **params}]))[0]
        self.assertEqual(out.mode, "L")
        self.assertEqual((out.getpixel((0, 0)), out.getpixel((3, 0))), (0, 255))

    def test_pipette_value_errors(self):
        image = cast_patches()
        with self.assertRaises(ValueError):
            pipettes.sample_mean(image, 1.5, 0.5)
        with self.assertRaises(ValueError):
            pipettes.sample_mean("not an image", 0.5, 0.5)
        with self.assertRaises(ValueError):
            pipettes.sample_for(image, Recipe(), "grey", 0.5, 0.5)
        with self.assertRaises(ValueError):
            pipettes.ops_before(Recipe(), "nope")
        with self.assertRaises(ValueError):
            pipettes.neutral_point(0.5, 0.5, (0, 0, 0))

    def test_original_file_bytes_are_unchanged(self):
        path = self.tmp / "cast.tiff"
        cast_patches().save(path)
        before = hashlib.sha256(path.read_bytes()).hexdigest()
        with Image.open(path) as image:
            points = [
                pipettes.neutral_point(fx, fy, pipettes.sample_for(image, Recipe(), "neutral", fx, fy))
                for fx, fy in (patch_centre(i) for i in range(2))
            ]
            render(image, neutral_recipe(points))
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), before)


class RemapPointsTests(unittest.TestCase):
    """``pipettes.remap_points``: markers keep their spot when the box changes.

    River's decision of 2026-12-21: a point keeps the spot it was
    picked from, a point the new box no longer covers is dropped, and
    nothing is re-sampled.
    """

    OLD = (10.0, 20.0, 40.0, 30.0)  # left, top, width, height (mm)
    POINTS = [
        {"x": 0.25, "y": 0.5, "rgb": [120.0, 100.0, 80.0]},
        {"x": 0.75, "y": 0.1, "rgb": [60.0, 50.0, 40.0]},
    ]

    @staticmethod
    def spots(points, box):
        left, top, width, height = box
        return [(left + p["x"] * width, top + p["y"] * height) for p in points]

    def assert_same_spots(self, points, new_box):
        for (ax, ay), (bx, by) in zip(
            self.spots(points, new_box), self.spots(self.POINTS, self.OLD)
        ):
            self.assertAlmostEqual(ax, bx, places=9)
            self.assertAlmostEqual(ay, by, places=9)

    def test_a_moved_box_keeps_each_point_on_the_same_spot(self):
        new = (14.0, 18.0, 40.0, 30.0)
        moved = pipettes.remap_points(self.POINTS, self.OLD, new)
        self.assertEqual(len(moved), 2)
        self.assert_same_spots(moved, new)
        self.assertAlmostEqual(moved[0]["x"], (20.0 - 14.0) / 40.0)

    def test_a_resized_box_keeps_each_point_on_the_same_spot(self):
        new = (12.0, 21.0, 60.0, 20.0)
        resized = pipettes.remap_points(self.POINTS, self.OLD, new)
        self.assertEqual(len(resized), 2)
        self.assert_same_spots(resized, new)

    def test_points_outside_the_new_box_are_dropped_and_edges_stay(self):
        # Point 1 sits at x = 20 mm, point 2 at x = 40 mm. A box whose
        # left edge is exactly at 20 mm keeps point 1 on its edge; one
        # starting at 21 mm drops it.
        on_edge = pipettes.remap_points(self.POINTS, self.OLD, (20.0, 20.0, 30.0, 30.0))
        self.assertEqual(len(on_edge), 2)
        self.assertEqual(on_edge[0]["x"], 0.0)
        dropped = pipettes.remap_points(self.POINTS, self.OLD, (21.0, 20.0, 30.0, 30.0))
        self.assertEqual(len(dropped), 1)
        self.assertEqual(dropped[0]["rgb"], self.POINTS[1]["rgb"])
        self.assertEqual(
            pipettes.remap_points(self.POINTS, self.OLD, (100.0, 100.0, 5.0, 5.0)), []
        )

    def test_samples_are_kept_and_the_inputs_never_change(self):
        before = [dict(p, rgb=list(p["rgb"])) for p in self.POINTS]
        moved = pipettes.remap_points(self.POINTS, self.OLD, (11.0, 19.0, 45.0, 33.0))
        self.assertEqual([p["rgb"] for p in moved], [p["rgb"] for p in self.POINTS])
        self.assertEqual(self.POINTS, before)
        self.assertEqual(pipettes.remap_points([], self.OLD, self.OLD), [])
        self.assertEqual(pipettes.remap_points(None, self.OLD, self.OLD), [])

    def test_value_error_contract(self):
        for bad in ((0, 0, 0, 10), (0, 0, 10, -1), (0, 0, 10), "box", (0, 0, True, 10)):
            with self.subTest(box=bad):
                with self.assertRaises(ValueError):
                    pipettes.remap_points(self.POINTS, bad, self.OLD)
                with self.assertRaises(ValueError):
                    pipettes.remap_points(self.POINTS, self.OLD, bad)
        with self.assertRaises(ValueError):
            pipettes.remap_points([{"x": 2.0, "y": 0.5, "rgb": [1, 1, 1]}], self.OLD, self.OLD)


# --- 4. GUI -------------------------------------------------------------------


class _DisplayTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not GTK_AVAILABLE:
            raise unittest.SkipTest("PyGObject/GTK4 unavailable")
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")


def gtk_click(canvas, x, y):
    """A primary click at preview px ``(x, y)``, in the order GTK delivers it.

    GTK emits drag-end for a click too, and before ``released``: the
    canvas adds its click gesture first and GTK runs a widget's
    controllers newest first. Calling ``canvas.on_pick`` directly skips
    this path, which is how pipette clicks that never reached
    ``on_pick`` in the running app went unnoticed (River, 2026-12-21).
    """
    from studio.ui.preview_canvas import preview_to_widget

    wx, wy = preview_to_widget((x, y), canvas._zoom, canvas._pan)
    canvas._on_pressed(None, 1, wx, wy)
    canvas._on_drag_end(None, 0.0, 0.0)
    canvas._on_released(None, 1, wx, wy)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PinCanvasTests(_DisplayTestCase):
    def make_canvas(self):
        from studio.ui.preview_canvas import PreviewCanvas

        canvas = PreviewCanvas()
        canvas.set_preview(None, (200, 100), (200.0, 200.0))
        return canvas

    def widget(self, canvas, x, y):
        from studio.ui.preview_canvas import preview_to_widget

        return preview_to_widget((x, y), canvas._zoom, canvas._pan)

    def test_set_get_clear_pins(self):
        canvas = self.make_canvas()
        canvas.set_pins([{"x": 10, "y": 20, "label": "1"}, {"x": 50, "y": 60}])
        self.assertEqual(
            canvas.get_pins(),
            [{"x": 10.0, "y": 20.0, "label": "1"}, {"x": 50.0, "y": 60.0, "label": ""}],
        )
        canvas.set_marks([{"x": 5, "y": 5, "r": 3, "kind": "brush"}])
        self.assertEqual(len(canvas.get_pins()), 2)  # marks never replace pins
        canvas.clear_pins()
        self.assertEqual(canvas.get_pins(), [])
        with self.assertRaises(ValueError):
            canvas.set_pins([{"x": 1}])

    def test_snapshot_draws_pins(self):
        from gi.repository import Gtk

        canvas = self.make_canvas()
        canvas.set_pins([{"x": 10, "y": 20, "label": "1"}])
        canvas.do_snapshot(Gtk.Snapshot.new())  # no exception, never cairo

    def test_drag_moves_a_pin_and_reports_once(self):
        canvas = self.make_canvas()
        canvas.set_tool("draw")
        canvas.set_pins([{"x": 40, "y": 40, "label": "1"}])
        moves, picks = [], []
        canvas.on_pin_moved = lambda i, x, y: moves.append((i, x, y))
        canvas.on_pick = lambda x, y: picks.append((x, y))
        wx, wy = self.widget(canvas, 40, 40)
        canvas._on_pressed(None, 1, wx, wy)
        canvas._on_drag_update(None, 10 * canvas._zoom, 5 * canvas._zoom)
        canvas._on_drag_update(None, 20 * canvas._zoom, 10 * canvas._zoom)
        canvas._on_drag_end(None, 20 * canvas._zoom, 10 * canvas._zoom)
        canvas._on_released(None, 1, wx, wy)
        self.assertEqual(len(moves), 1)
        index, x, y = moves[0]
        self.assertEqual(index, 0)
        self.assertAlmostEqual(x, 60.0)
        self.assertAlmostEqual(y, 50.0)
        self.assertEqual(canvas.exposures, [])  # no box was drawn
        self.assertEqual(picks, [])

    def test_click_on_a_pin_in_the_pick_tool_still_picks(self):
        canvas = self.make_canvas()
        canvas.set_tool("pick")
        canvas.set_pins([{"x": 40, "y": 40}])
        moves, picks = [], []
        canvas.on_pin_moved = lambda i, x, y: moves.append(i)
        canvas.on_pick = lambda x, y: picks.append((x, y))
        wx, wy = self.widget(canvas, 40, 40)
        canvas._on_pressed(None, 1, wx, wy)
        canvas._on_released(None, 1, wx, wy)
        self.assertEqual(moves, [])
        self.assertEqual(len(picks), 1)

    def test_a_small_wobble_on_a_pin_is_a_click_not_a_move(self):
        """Luz's #163 review: a press near a marker with a tiny wobble picks.

        Before the fix any 1 px movement counted as a drag, so a pick
        next to a marker moved (and re-sampled) the marker instead.
        """
        from studio.ui.preview_canvas import PIN_DRAG_THRESHOLD_PX

        canvas = self.make_canvas()
        canvas.set_tool("pick")
        canvas.set_pins([{"x": 40, "y": 40, "label": "1"}])
        moves, picks = [], []
        canvas.on_pin_moved = lambda i, x, y: moves.append((i, x, y))
        canvas.on_pick = lambda x, y: picks.append((x, y))
        wx, wy = self.widget(canvas, 40, 40)
        wobble = (3.0, -2.0)  # widget px, inside the threshold
        self.assertLess((wobble[0] ** 2 + wobble[1] ** 2) ** 0.5, PIN_DRAG_THRESHOLD_PX)
        canvas._on_pressed(None, 1, wx, wy)
        canvas._on_drag_update(None, 1.0, 1.0)
        canvas._on_drag_update(None, *wobble)
        self.assertEqual((canvas.get_pins()[0]["x"], canvas.get_pins()[0]["y"]), (40.0, 40.0))
        canvas._on_drag_end(None, *wobble)
        canvas._on_released(None, 1, wx + wobble[0], wy + wobble[1])
        self.assertEqual(moves, [])
        self.assertEqual((canvas.get_pins()[0]["x"], canvas.get_pins()[0]["y"]), (40.0, 40.0))
        self.assertEqual(len(picks), 1)
        self.assertAlmostEqual(picks[0][0], 40.0)  # picked where it was pressed
        self.assertAlmostEqual(picks[0][1], 40.0)

        # Past the threshold it is a move, once, even if the pointer
        # comes back within the threshold before the release.
        canvas._on_pressed(None, 1, wx, wy)
        canvas._on_drag_update(None, 12.0, 0.0)
        canvas._on_drag_update(None, 2.0, 0.0)
        canvas._on_drag_end(None, 2.0, 0.0)
        canvas._on_released(None, 1, wx + 2.0, wy)
        self.assertEqual(len(moves), 1)
        self.assertAlmostEqual(moves[0][1], 40.0 + 2.0 / canvas._zoom)
        self.assertEqual(len(picks), 1)

    def test_custom_tool_ignores_pins(self):
        canvas = self.make_canvas()
        canvas.set_tool("custom")
        presses = []

        class Handler:
            def press(self, x, y, state):
                presses.append((x, y))

        canvas.set_custom_handler(Handler())
        canvas.set_pins([{"x": 40, "y": 40}])
        wx, wy = self.widget(canvas, 40, 40)
        canvas._on_pressed(None, 1, wx, wy)
        self.assertEqual(len(presses), 1)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NeutralToolTests(_DisplayTestCase):
    def setUp(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        self.panel = AdjustmentPanel()
        self.changes = []
        self.panel.connect("changed", lambda _p: self.changes.append(1))
        self.tool = self.panel.tools["neutral"]
        image = cast_patches()
        self.points = [
            pipettes.neutral_point(fx, fy, pipettes.sample_mean(image, fx, fy))
            for fx, fy in (patch_centre(i) for i in range(4))
        ]

    def neutral_op(self):
        return next((op for op in self.panel.get_recipe().ops if op["op"] == "neutral"), None)

    def test_add_move_remove_emit_once_each(self):
        self.assertTrue(self.tool.add_point(self.points[0]))
        self.assertEqual(len(self.changes), 1)
        op = self.neutral_op()
        self.assertEqual(op["gains"], list(adjust.white_balance_gains(self.points[0]["rgb"])))
        self.assertEqual(op["points"], [self.points[0]])
        self.assertTrue(self.point_rows_visible(1))

        self.tool.add_point(self.points[1])
        self.assertEqual(len(self.changes), 2)
        self.assertEqual(
            self.neutral_op()["gains"],
            pipettes.points_gains(self.points[:2]),
        )
        self.tool.move_point(0, self.points[2])
        self.assertEqual(len(self.changes), 3)
        self.assertEqual(self.neutral_op()["points"], [self.points[2], self.points[1]])

        self.tool.remove_buttons[0].emit("clicked")
        self.assertEqual(len(self.changes), 4)
        self.assertEqual(self.neutral_op()["points"], [self.points[1]])
        self.tool.remove_buttons[0].emit("clicked")
        self.assertEqual(len(self.changes), 5)
        self.assertIsNone(self.neutral_op())  # last point removes the white balance

    def point_rows_visible(self, count):
        return [row.get_visible() for row in self.tool.point_rows] == [
            index < count for index in range(neutral_op.MAX_POINTS)
        ]

    def test_four_points_is_the_most(self):
        for point in self.points:
            self.assertTrue(self.tool.add_point(point))
        self.assertFalse(self.tool.add_point(self.points[0]))
        self.assertEqual(len(self.changes), 4)
        self.assertFalse(self.tool.add_point_button.get_sensitive())
        self.assertTrue(self.point_rows_visible(4))

    def test_set_params_never_emits_and_shows_points(self):
        seen = []
        self.tool.on_points_changed = lambda: seen.append(len(self.tool.points()))
        self.panel.set_recipe(Recipe(ops=[{
            "op": "neutral", "v": 1,
            "gains": pipettes.points_gains(self.points[:3]),
            "points": self.points[:3],
        }]))
        self.assertEqual(self.changes, [])
        self.assertEqual(seen, [3])
        self.assertTrue(self.point_rows_visible(3))

    def test_plain_gains_carry_no_points(self):
        self.tool.add_point(self.points[0])
        self.tool.set_gains([1.1, 1.0, 0.9])
        self.assertEqual(self.neutral_op(), {"op": "neutral", "v": 1, "gains": [1.1, 1.0, 0.9]})


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class EditPanePipetteTests(_DisplayTestCase):
    def setUp(self):
        from studio.ui.edit_page import EditPage

        self.tmp = make_scratch_dir()
        self.src = self.tmp / "cast.tiff"
        image = cast_patches()
        image.paste((20, 30, 40), (0, 0, 4, 4))  # a dark corner for the black pipette
        image.save(self.src)
        self.before = self.src.read_bytes()
        self.patch = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        self.patch.start()
        self.threads_before = gui_harness.running_threads()
        self.page = EditPage(presets_dir=self.tmp / "presets")
        self.page.open_files([str(self.src)])
        with Image.open(self.src) as handle:
            base = handle.convert("RGB")
        self.page._on_load_done(
            self.page._load_generation, str(self.src), base, (300.0, 300.0), None, False
        )
        self.panel = self.page._panel
        self.canvas = self.page._canvas
        self.changes = []
        self.panel.connect("changed", lambda _p: self.changes.append(1))

    def tearDown(self):
        try:
            # Never let work outlive the test: the edit debounce, the live
            # render, the background load open_files started and the
            # histogram count all land here, while render_proxy is still
            # stubbed, never inside another test's mock (#403).
            gui_harness.finish_work(self, self.threads_before, debounce=True)
        finally:
            self.patch.stop()
        self.assertEqual(self.src.read_bytes(), self.before, "the original was modified")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def centre_px(self, index):
        return (index * PATCH + PATCH / 2, PATCH / 2)

    def neutral_op(self):
        return next((op for op in self.page.get_current_recipe().ops if op["op"] == "neutral"), None)

    def test_pick_adds_a_marker_and_one_undo_step(self):
        tool = self.panel.tools["neutral"]
        tool.add_point_button.set_active(True)
        self.assertEqual(self.page._pipettes.armed, "neutral")
        self.assertEqual(self.canvas.get_tool(), "pick")

        self.canvas.on_pick(*self.centre_px(1))
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.canvas.get_tool(), "pan")  # one-shot: tool restored
        self.assertFalse(tool.add_point_button.get_active())
        self.assertEqual(len(self.canvas.get_pins()), 1)
        op = self.neutral_op()
        expected = adjust.white_balance_gains([round(k * GREYS[1]) for k in CAST])
        for got, want in zip(op["gains"], expected):
            self.assertAlmostEqual(got, want, places=9)

        self.page._flush_pending_edit()
        self.assertTrue(self.page.undo())
        self.assertIsNone(self.neutral_op())
        self.assertEqual(self.canvas.get_pins(), [])
        self.assertTrue(self.page.redo())
        self.assertEqual(len(self.canvas.get_pins()), 1)

    def test_a_real_click_reaches_every_pipette(self):
        """Clicks in the order GTK delivers them (drag-end first) pick.

        Before the fix drag-end cleared the pick, so in the running app
        ``Add Point`` and the black/white pipettes waited forever.
        """
        # Black and white first: they sample after the white balance, so
        # a neutral point added before them would change what they read.
        levels = self.panel.tools["levels"]
        levels.black_pipette.set_active(True)
        gtk_click(self.canvas, 1.0, 1.0)
        levels.white_pipette.set_active(True)
        gtk_click(self.canvas, *self.centre_px(3))
        op = next(op for op in self.page.get_current_recipe().ops if op["op"] == "levels")
        white = [round(k * GREYS[3]) for k in CAST]
        self.assertEqual(op["r"][::2], [20, white[0]])  # the dark corner, patch 3
        self.panel.tools["neutral"].add_point_button.set_active(True)
        gtk_click(self.canvas, *self.centre_px(1))
        self.assertEqual(len(self.canvas.get_pins()), 1)
        self.assertEqual(len(self.changes), 3)  # one per pick
        self.assertIsNone(self.page._pipettes.armed)

    def test_outside_click_keeps_waiting(self):
        self.panel.tools["neutral"].add_point_button.set_active(True)
        self.canvas.on_pick(500.0, 500.0)
        self.assertEqual(self.changes, [])
        self.assertEqual(self.page._pipettes.armed, "neutral")
        self.panel.tools["neutral"].add_point_button.set_active(False)
        self.assertIsNone(self.page._pipettes.armed)
        self.assertEqual(self.canvas.get_tool(), "pan")

    def test_four_points_render_neutral_and_dragging_moves_one(self):
        tool = self.panel.tools["neutral"]
        for index in range(4):
            tool.add_point_button.set_active(True)
            self.canvas.on_pick(*self.centre_px(index))
        self.assertEqual(len(self.changes), 4)
        self.assertEqual(len(self.canvas.get_pins()), 4)
        out = render(self.page.get_current_base(), self.page.get_current_recipe())[0]
        for index in range(4):
            assert_neutral(self, out.getpixel(tuple(int(v) for v in self.centre_px(index))))

        # Drag pin 1 from patch 0 onto patch 2's other half: ONE change.
        from studio.ui.preview_canvas import preview_to_widget

        pin = self.canvas.get_pins()[0]
        wx, wy = preview_to_widget((pin["x"], pin["y"]), self.canvas._zoom, self.canvas._pan)
        self.canvas._on_pressed(None, 1, wx, wy)
        delta = 45 * self.canvas._zoom
        self.canvas._on_drag_update(None, delta, 0)
        self.canvas._on_drag_end(None, delta, 0)
        self.assertEqual(len(self.changes), 5)
        moved = self.neutral_op()["points"][0]
        self.assertAlmostEqual(moved["x"], 55 / 80)
        self.assertEqual(moved["rgb"], [float(round(k * GREYS[2])) for k in CAST])

    def test_black_and_white_pipettes_set_per_channel_levels(self):
        levels = self.panel.tools["levels"]
        levels.black_pipette.set_active(True)
        self.assertEqual(self.page._pipettes.armed, "black")
        self.canvas.on_pick(1.0, 1.0)
        levels.white_pipette.set_active(True)
        self.canvas.on_pick(*self.centre_px(3))
        self.assertEqual(len(self.changes), 2)
        op = next(op for op in self.page.get_current_recipe().ops if op["op"] == "levels")
        white = [round(k * GREYS[3]) for k in CAST]
        self.assertEqual(op["r"][::2], [20, white[0]])
        self.assertEqual(op["g"][::2], [30, white[1]])
        self.assertEqual(op["b"][::2], [40, white[2]])
        out = render(self.page.get_current_base(), self.page.get_current_recipe())[0]
        self.assertEqual(out.getpixel((1, 1)), (0, 0, 0))
        self.assertEqual(out.getpixel((70, 10)), (255, 255, 255))

    def _brush_toggle(self, label):
        from gi.repository import Gtk

        stack = [self.page._canvas_toolbar]
        while stack:
            widget = stack.pop()
            if isinstance(widget, Gtk.ToggleButton) and widget.get_label() == label:
                return widget
            child = widget.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
        self.fail(f"no {label!r} toggle on the canvas toolbar")

    def test_disarming_never_undoes_a_tool_chosen_while_armed(self):
        """Turning a pipette off keeps the canvas tool picked meanwhile.

        Before the fix, disarming always restored the tool from arming
        time: the Retouch brush showed Clone on a pan canvas (it could
        not paint), or showed Off on a "custom" canvas with no handler
        (the left button did nothing at all, not even pan).
        """
        add_point = self.panel.tools["neutral"].add_point_button
        # Armed, then the brush is turned on; turning the pipette off
        # leaves the brush working.
        add_point.set_active(True)
        self._brush_toggle("Clone").set_active(True)
        add_point.set_active(False)
        self.assertEqual(self.canvas.get_tool(), "custom")
        self.assertIsNotNone(self.canvas._custom_handler)
        # Armed over the brush, then the brush is turned off; turning
        # the pipette off leaves the plain pan canvas.
        add_point.set_active(True)
        self._brush_toggle("Off").set_active(True)
        add_point.set_active(False)
        self.assertEqual(self.canvas.get_tool(), "pan")
        self.assertIsNone(self.canvas._custom_handler)
        # A pick still hands the canvas back to the brush it interrupted.
        self._brush_toggle("Clone").set_active(True)
        add_point.set_active(True)
        self.assertEqual(self.canvas.get_tool(), "pick")
        self.canvas.on_pick(*self.centre_px(1))
        self.assertEqual(self.canvas.get_tool(), "custom")
        self._brush_toggle("Off").set_active(True)

    def test_on_a_grey_file_the_pipettes_set_the_master_levels(self):
        """A grey file shows only the master rows, so a pick must move them.

        Before the fix the pick wrote hidden R/G/B overrides: the master
        rows still read 0 / 255 and changing them did nothing.
        """
        grey_src = self.tmp / "grey.tiff"
        grey = Image.new("L", (80, 20), 120)
        grey.paste(30, (0, 0, 4, 4))
        grey.save(grey_src)
        grey_before = grey_src.read_bytes()
        self.page.open_files([str(grey_src)])
        with Image.open(grey_src) as handle:
            base = handle.convert("RGB")
        self.page._on_load_done(
            self.page._load_generation, str(grey_src), base, (300.0, 300.0), None, True
        )
        levels = self.panel.tools["levels"]
        levels.black_pipette.set_active(True)
        self.canvas.on_pick(1.0, 1.0)
        op = next(op for op in self.page.get_current_recipe().ops if op["op"] == "levels")
        self.assertEqual(
            {key: op.get(key) for key in ("black", "mid", "white", "r", "g", "b")},
            {"black": 30, "mid": 1.0, "white": 255, "r": None, "g": None, "b": None},
        )
        self.assertEqual(levels.black_row.get_value(), 30.0)
        # The master rows still drive the render after the pick.
        levels.white_row.set_value(150)
        op = next(op for op in self.page.get_current_recipe().ops if op["op"] == "levels")
        with Image.open(grey_src) as handle:
            out = render(handle.copy(), Recipe(ops=[op]))[0]
        self.assertEqual(out.getpixel((40, 10)), round(255 * (120 - 30) / (150 - 30)))
        self.page._flush_pending_edit()
        self.assertEqual(grey_src.read_bytes(), grey_before, "the original was modified")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowPipetteTests(_DisplayTestCase):
    def setUp(self):
        from studio.settings import Settings
        from studio.ui.preview_window import PreviewWindow

        self.tmp = make_scratch_dir()
        self.window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        image = Image.new("RGB", (120, 40), (90, 90, 90))
        image.paste(cast_patches(), (10, 10))
        self.window._preview_image = image
        self.window._canvas.set_preview(None, image.size, (25.4, 25.4))
        self.box = (10, 10, 90, 30)
        self.index = self.window._canvas.add_exposure_px(self.box)

    def tearDown(self):
        self.window._live.cancel()  # never let a timer outlive the test
        self.window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def exposure(self):
        return self.window._canvas.exposures[self.index]

    def test_use_as_white_balance_inside_is_one_marker_with_todays_gains(self):
        window = self.window
        window._on_pick(15.0, 15.0)  # patch 0, inside the box
        window._on_use_wb(None)
        sample = [round(k * GREYS[0]) for k in CAST]
        self.assertEqual(
            tuple(self.exposure()["wb_gains"]), adjust.white_balance_gains(sample)
        )
        self.assertEqual(len(self.exposure()["wb_points"]), 1)
        self.assertEqual(len(window._canvas.get_pins()), 1)

        # A second "Use as white balance" replaces every point.
        window._on_pick(75.0, 20.0)
        window._on_use_wb(None)
        self.assertEqual(len(self.exposure()["wb_points"]), 1)
        self.assertAlmostEqual(self.exposure()["wb_points"][0]["x"], 65 / 80)

    def test_use_as_white_balance_outside_the_box_is_plain_gains(self):
        window = self.window
        window._on_pick(5.0, 5.0)  # the grey border, outside the box
        window._on_use_wb(None)
        self.assertEqual(
            tuple(self.exposure()["wb_gains"]), adjust.white_balance_gains((90, 90, 90))
        )
        self.assertIsNone(self.exposure().get("wb_points"))
        self.assertEqual(window._canvas.get_pins(), [])

    def test_a_real_click_adds_a_point_and_reads_a_pick_color(self):
        """River's report (2026-12-21): ``Add Point`` switched to the
        picker but no click added a point, and a ``Pick Color`` click
        read nothing. With clicks in the order GTK delivers them
        (drag-end first) both now work.
        """
        window = self.window
        canvas = window._canvas
        window._adjust_panel.tools["neutral"].add_point_button.set_active(True)
        self.assertEqual(canvas.get_tool(), "pick")
        gtk_click(canvas, 15.0, 15.0)  # patch 0, inside the box
        self.assertEqual(len(self.exposure()["wb_points"]), 1)
        self.assertEqual(len(canvas.get_pins()), 1)
        self.assertTrue(
            window._status_label.get_text().startswith("Neutral point 1 added"),
            window._status_label.get_text(),
        )
        self.assertEqual(canvas.get_tool(), "draw")  # one-shot: tool restored

        canvas.set_tool("pick")  # the Pick Color tool, no pipette waiting
        gtk_click(canvas, 75.0, 20.0)
        sample = tuple(round(k * GREYS[3]) for k in CAST)
        self.assertEqual(window._picked, sample)
        self.assertTrue(window._use_wb_button.get_sensitive())
        self.assertTrue(window._status_label.get_text().startswith("Picked RGB("))

    def test_settings_loaded_from_another_capture_bring_gains_not_points(self):
        """Load Settings from Capture… onto another frame: gains only.

        Before the fix the other capture's neutral points landed on this
        exposure as markers on spots of a different photo, and the next
        point added here was fitted together with that foreign sample.
        The exposure's OWN capture still brings its markers back.
        """
        points = [{"x": 0.9, "y": 0.1, "rgb": [200.0, 150.0, 120.0]}]
        gains = pipettes.points_gains(points)
        captures = {}
        for name in ("frame05.tiff", "frame06.tiff"):
            path = self.tmp / name
            cast_patches().save(path)
            recipe_module.save_sidecar(
                Recipe(
                    ops=[{"op": "neutral", "v": 1, "gains": gains, "points": points}],
                    source=recipe_module.source_from_file(path),
                ),
                path,
            )
            captures[name] = path
        before = {path: path.read_bytes() for path in captures.values()}
        window = self.window
        self.exposure()["capture_path"] = str(captures["frame06.tiff"])

        window.apply_saved_settings(str(captures["frame05.tiff"]))
        self.assertEqual(list(self.exposure()["wb_gains"]), gains)
        self.assertIsNone(self.exposure().get("wb_points"))
        self.assertEqual(window._canvas.get_pins(), [])
        self.assertEqual(window._adjust_panel.tools["neutral"].points(), [])

        window.apply_saved_settings(str(captures["frame06.tiff"]))  # its own
        self.assertEqual(self.exposure()["wb_points"], points)
        self.assertEqual(len(window._canvas.get_pins()), 1)
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def test_add_point_pipette_markers_follow_the_selection(self):
        window = self.window
        tool = window._adjust_panel.tools["neutral"]
        changes = []
        window._adjust_panel.connect("changed", lambda _p: changes.append(1))
        for x in (20.0, 40.0):
            tool.add_point_button.set_active(True)
            self.assertEqual(window._canvas.get_tool(), "pick")
            self.assertTrue(window._tool_buttons["pick"].get_active())
            window._canvas.on_pick(x, 20.0)
            self.assertEqual(window._canvas.get_tool(), "draw")
            self.assertTrue(window._tool_buttons["draw"].get_active())
        self.assertEqual(len(changes), 2)
        self.assertEqual(len(self.exposure()["wb_points"]), 2)
        pins = window._canvas.get_pins()
        self.assertEqual([round(pin["x"]) for pin in pins], [20, 40])

        # Another exposure has no markers; coming back shows them again.
        other = window._canvas.add_exposure_px((95, 5, 115, 35))
        self.assertEqual(window._canvas.get_selected_index(), other)
        self.assertEqual(window._canvas.get_pins(), [])
        window._canvas.set_selected(self.index)
        self.assertEqual(len(window._canvas.get_pins()), 2)

        # Rendering the exposure the way a scan does neutralises both patches.
        crop = window._preview_image.crop(self.box)
        out, _steps = apply_exposure_adjustments(crop, self.exposure())
        for x in (10, 30):
            assert_neutral(self, out.getpixel((x, 10)))


    def test_choosing_another_tool_cancels_a_waiting_pipette(self):
        """An armed Add Point never takes a later Pick Color click.

        Before the fix the pipette stayed armed after the user chose
        Draw, so a later Pick Color click added a neutral point and
        replaced the exposure's white balance.
        """
        window = self.window
        tool = window._adjust_panel.tools["neutral"]
        tool.add_point_button.set_active(True)
        window._tool_buttons["draw"].set_active(True)
        self.assertIsNone(window._pipettes.armed)
        self.assertFalse(tool.add_point_button.get_active())

        window._tool_buttons["pick"].set_active(True)
        window._canvas.on_pick(15.0, 15.0)  # a plain Pick Color click
        self.assertIsNone(self.exposure().get("wb_gains"))
        self.assertIsNone(self.exposure().get("wb_points"))
        self.assertIsNotNone(window._picked)  # it read the pixel instead

    def test_deselecting_the_exposure_cancels_a_waiting_pipette(self):
        """With no exposure the panel is insensitive: the pipette disarms.

        Before the fix the toggle could not be turned off and every
        Pick Color click only said the pipette was still waiting.
        """
        window = self.window
        tool = window._adjust_panel.tools["neutral"]
        tool.add_point_button.set_active(True)
        window._canvas.set_selected(None)
        self.assertIsNone(window._pipettes.armed)
        self.assertFalse(tool.add_point_button.get_active())

        window._canvas.on_pick(5.0, 5.0)
        self.assertIsNotNone(window._picked)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowBoxEditTests(_DisplayTestCase):
    """Markers stay on the film when the exposure box moves or is resized.

    River's decision of 2026-12-21: each neutral point keeps the spot
    of film it was picked from; points the box no longer covers are
    dropped; the white balance is unchanged (no re-fit); the remap runs
    once, at the end of a drag. Before the fix the points stayed the
    same fractions of the box, so the markers rode along onto other
    content. The dpi differs per axis so the mm check is not the px one.
    """

    DPI = (50.8, 63.5)  # 0.5 mm per px across, 0.4 mm per px down
    BOX = (20, 20, 120, 70)
    PICKS = ((40.0, 45.0), (100.0, 45.0))  # patches 0 and 3

    def setUp(self):
        from studio.settings import Settings
        from studio.ui.preview_window import PreviewWindow

        self.tmp = make_scratch_dir()
        self.window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        image = Image.new("RGB", (200, 100), (90, 90, 90))
        image.paste(cast_patches(), (30, 35))
        self.window._preview_image = image
        self.canvas = self.window._canvas
        self.canvas.set_preview(None, image.size, self.DPI)
        self.index = self.canvas.add_exposure_px(self.BOX)
        tool = self.window._adjust_panel.tools["neutral"]
        for x, y in self.PICKS:
            tool.add_point_button.set_active(True)
            self.canvas.on_pick(x, y)
        self.assertEqual(len(self.exposure()["wb_points"]), 2)
        self.gains = list(self.exposure()["wb_gains"])
        self.assertNotEqual(self.gains, [1.0, 1.0, 1.0])  # a real cast
        self.spots = self.marker_mm()
        self.pins = self.pin_xy()

    def tearDown(self):
        self.window._live.cancel()  # never let a timer outlive the test
        self.window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def exposure(self):
        return self.canvas.exposures[self.index]

    def marker_mm(self):
        """Each stored point's spot on the scanner bed, in mm."""
        exposure = self.exposure()
        x0, y0, x1, y1 = (int(v) for v in exposure["px"])
        mm_x, mm_y = 25.4 / self.DPI[0], 25.4 / self.DPI[1]
        return [
            ((x0 + p["x"] * (x1 - x0)) * mm_x, (y0 + p["y"] * (y1 - y0)) * mm_y)
            for p in exposure["wb_points"] or []
        ]

    def pin_xy(self):
        return [(pin["x"], pin["y"]) for pin in self.canvas.get_pins()]

    def assert_spots(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for (ax, ay), (bx, by) in zip(actual, expected):
            self.assertAlmostEqual(ax, bx, places=6)
            self.assertAlmostEqual(ay, by, places=6)

    def drag(self, start, *offsets):
        """A primary-button drag from preview px ``start`` through cumulative offsets."""
        from studio.ui.preview_canvas import preview_to_widget

        canvas = self.canvas
        zoom = canvas._zoom
        wx, wy = preview_to_widget(start, zoom, canvas._pan)
        canvas._on_pressed(None, 1, wx, wy)
        for dx, dy in offsets:
            canvas._on_drag_update(None, dx * zoom, dy * zoom)
        dx, dy = offsets[-1]
        canvas._on_drag_end(None, dx * zoom, dy * zoom)
        canvas._on_released(None, 1, wx + dx * zoom, wy + dy * zoom)

    def test_a_moved_box_keeps_each_marker_on_the_same_mm(self):
        self.drag((70, 30), (5, 2), (10, 5))
        self.assertEqual(self.exposure()["px"], (30.0, 25.0, 130.0, 75.0))
        self.assert_spots(self.marker_mm(), self.spots)
        self.assert_spots(self.pin_xy(), self.pins)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)

    def test_a_resized_box_keeps_each_marker_on_the_same_mm(self):
        self.drag((20, 20), (5, 5), (10, 10))  # the nw corner handle
        self.assertEqual(self.exposure()["px"], (30.0, 30.0, 120.0, 70.0))
        self.assert_spots(self.marker_mm(), self.spots)
        self.assert_spots(self.pin_xy(), self.pins)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)
        tool = self.window._adjust_panel.tools["neutral"]
        self.assertEqual(tool.points(), self.exposure()["wb_points"])

    def test_a_marker_left_outside_the_box_is_dropped_and_gains_stay(self):
        self.drag((70, 30), (25, 0))  # left edge 45 px: point 1 (x 40) is out
        exposure = self.exposure()
        self.assertEqual(exposure["px"], (45.0, 20.0, 145.0, 70.0))
        self.assertEqual(len(exposure["wb_points"]), 1)
        self.assert_spots(self.marker_mm(), self.spots[1:])
        self.assert_spots(self.pin_xy(), self.pins[1:])
        self.assertEqual(list(exposure["wb_gains"]), self.gains)  # no re-fit
        tool = self.window._adjust_panel.tools["neutral"]
        self.assertEqual(len(tool.points()), 1)
        self.assertEqual(tool.get_op()["gains"], self.gains)
        self.assertIn("Removed 1 neutral point(s)", self.window._status_label.get_text())

    def test_every_marker_dropped_keeps_the_gains_without_points(self):
        self.drag((20, 20), (85, 42))  # nw corner to (105, 62): both points out
        exposure = self.exposure()
        self.assertEqual(exposure["px"], (105.0, 62.0, 120.0, 70.0))
        self.assertIsNone(exposure["wb_points"])
        self.assertEqual(list(exposure["wb_gains"]), self.gains)
        self.assertEqual(self.canvas.get_pins(), [])
        op = recipe_module.exposure_to_recipe(exposure).ops[0]
        self.assertEqual(op, {"op": "neutral", "v": 1, "gains": self.gains})
        tool = self.window._adjust_panel.tools["neutral"]
        self.assertEqual(tool.points(), [])
        self.assertEqual(tool.get_op()["gains"], self.gains)

    def test_one_remap_per_drag_from_the_drag_start_box(self):
        """Motion steps never rewrite the points; the end remaps once.

        The drag passes a spot where point 1 is outside the box, then
        comes back. A per-step remap would have dropped it there.
        """
        canvas = self.canvas
        original_points = [dict(p) for p in self.exposure()["wb_points"]]
        hook = getattr(canvas, "on_box_edited", None)
        edits = []

        def counting(*args):
            edits.append(args)
            if hook is not None:
                hook(*args)

        canvas.on_box_edited = counting
        from studio.ui.preview_canvas import preview_to_widget

        zoom = canvas._zoom
        wx, wy = preview_to_widget((70, 30), zoom, canvas._pan)
        canvas._on_pressed(None, 1, wx, wy)
        for dx in (10, 25, 15):
            canvas._on_drag_update(None, dx * zoom, 0)
            self.assertEqual(self.exposure()["wb_points"], original_points)
            self.assert_spots(self.pin_xy(), self.pins)  # markers stay on the film
        canvas._on_drag_update(None, 5 * zoom, 0)
        canvas._on_drag_end(None, 5 * zoom, 0)
        canvas._on_released(None, 1, wx + 5 * zoom, wy)
        self.assertEqual(edits, [(self.index, (20.0, 20.0, 120.0, 70.0), (25.0, 20.0, 125.0, 70.0))])
        self.assertEqual(len(self.exposure()["wb_points"]), 2)
        self.assert_spots(self.marker_mm(), self.spots)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)

    def test_a_one_shot_box_move_keeps_the_markers_too(self):
        self.canvas.move_exposure(self.index, 10, 5)
        self.assertEqual(self.exposure()["px"], (30.0, 25.0, 130.0, 75.0))
        self.assert_spots(self.marker_mm(), self.spots)
        self.assert_spots(self.pin_xy(), self.pins)

    def test_a_small_wobble_on_a_marker_does_not_move_it(self):
        """Luz's #163 review: a wobble under the drag threshold is a click.

        In the Draw tool it leaves the marker and the gains alone; with
        Add Point armed it adds a new point at the press, as a click
        on the marker always did.
        """
        from studio.ui.preview_canvas import preview_to_widget

        canvas = self.canvas
        tool = self.window._adjust_panel.tools["neutral"]
        original_points = [dict(p) for p in self.exposure()["wb_points"]]
        wx, wy = preview_to_widget(self.PICKS[0], canvas._zoom, canvas._pan)

        canvas._on_pressed(None, 1, wx, wy)
        canvas._on_drag_update(None, 2.0, 1.0)
        canvas._on_drag_end(None, 2.0, 1.0)
        canvas._on_released(None, 1, wx + 2.0, wy + 1.0)
        self.assertEqual(self.exposure()["wb_points"], original_points)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)
        self.assert_spots(self.pin_xy(), self.pins)

        tool.add_point_button.set_active(True)
        canvas._on_pressed(None, 1, wx, wy)
        canvas._on_drag_update(None, 3.0, 0.0)
        canvas._on_drag_end(None, 3.0, 0.0)
        canvas._on_released(None, 1, wx + 3.0, wy)
        points = self.exposure()["wb_points"]
        self.assertEqual(len(points), 3)
        self.assertEqual(points[:2], original_points)
        self.assertAlmostEqual(points[2]["x"], original_points[0]["x"])
        self.assertIsNone(self.window._pipettes.armed)


if __name__ == "__main__":
    unittest.main()
