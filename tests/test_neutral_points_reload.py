"""Issue #318: neutral-point markers come back on the right spot on a reload.

River's rule (2026-12-21, the same as a box drag under #80): a neutral
point stays on the spot of film it was picked from. Loading an
exposure's OWN saved settings (``Load Settings from Capture…``) after
its box was moved or resized puts every marker back on the same mm of
the scanner bed; a marker the current box no longer covers is dropped,
exactly as a box drag drops it, and the white-balance gains always
equal the saved ones. Another capture's settings still bring gains
only (#80), and settings saved before the fix (no recorded box) load
exactly as before.

Layers (the scanner and installed tools are never involved):

1. ``PointsBoxParamTests`` (headless) — the ``neutral`` op's optional
   ``points_box_mm`` param: ``VERSION`` stays 1, an absent box stays
   absent, a present one is validated and needs ``points``, and it never
   changes pixels; ``exposure_to_recipe`` records the exposure's ``mm``
   box with its points (and only then); a copied white balance travels
   without it; ``pipettes.remap_points`` returns equal-box points as they
   are.

2. ``NeutralToolBoxTests`` (display canary) — the White balance tool
   carries a loaded box through, so a file re-saved from the ``Edit``
   pane keeps it.

3. ``PreviewWindowReloadTests`` (display canary) — an exposure scanned
   with neutral points (its sidecar written by the scan path's own
   writer, ``jobs.write_adjusted_outputs``, on a stub capture), whose box
   is then moved or resized, reloads its own settings with every marker
   on the same mm; a marker outside the moved box is dropped and the
   gains equal the saved ones; an old sidecar without a box loads as
   before; another capture's settings bring gains only.

Issue: https://github.com/NRC2021/densilume/issues/318

Run from the repo root:

    python3 -m unittest tests.test_neutral_points_reload -v
"""

import shutil
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import pipettes  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402
from studio.jobs import apply_exposure_adjustments, write_adjusted_outputs  # noqa: E402
from studio.ops import neutral as neutral_op  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from studio.recipe_edit import pick_ops  # noqa: E402
from studio.render import render  # noqa: E402
from tests.test_neutral_points import (  # noqa: E402
    GTK_AVAILABLE,
    _DisplayTestCase,
    cast_patches,
    gtk_click,
    make_scratch_dir,
)

POINT = {"x": 0.25, "y": 0.5, "rgb": [120.0, 100.0, 75.0]}
BOX = [12.5, 30.0, 50.0, 20.0]


# --- 1. the op param and the recipe mapping (headless) ---------------------


class PointsBoxParamTests(unittest.TestCase):
    def test_version_stays_one_and_an_absent_box_stays_absent(self):
        self.assertEqual(neutral_op.VERSION, 1)
        checked = neutral_op.validate({"gains": [1.1, 1.0, 0.9], "points": [POINT]})
        self.assertNotIn("points_box_mm", checked)
        self.assertNotIn("points_box_mm", [param.name for param in neutral_op.PARAMS])

    def test_a_box_is_normalised_to_four_floats(self):
        checked = neutral_op.validate(
            {"gains": [1.1, 1.0, 0.9], "points": [POINT], "points_box_mm": (1, 2, 3, 4)}
        )
        self.assertEqual(checked["points_box_mm"], [1.0, 2.0, 3.0, 4.0])

    def test_bad_boxes_raise_naming_the_param(self):
        base = {"gains": [1.0, 1.0, 1.0], "points": [POINT]}
        for bad in (
            None,
            "box",
            [1, 2, 3],
            [1, 2, 3, 4, 5],
            [0, 0, 0, 5],
            [0, 0, 5, -1],
            [0, 0, float("nan"), 5],
            [0, float("inf"), 5, 5],
            [True, 0, 5, 5],
        ):
            with self.subTest(bad=bad):
                with self.assertRaisesRegex(ValueError, "neutral.points_box_mm"):
                    neutral_op.validate({**base, "points_box_mm": bad})

    def test_a_box_needs_points(self):
        with self.assertRaisesRegex(ValueError, "neutral.points_box_mm"):
            neutral_op.validate({"gains": [1.0, 1.0, 1.0], "points_box_mm": BOX})

    def test_a_box_never_changes_pixels(self):
        image = cast_patches()
        gains = [1.2, 1.0, 0.8]
        plain = Recipe(ops=[{"op": "neutral", "v": 1, "gains": gains}])
        boxed = Recipe(
            ops=[
                {
                    "op": "neutral",
                    "v": 1,
                    "gains": gains,
                    "points": [POINT],
                    "points_box_mm": BOX,
                }
            ]
        )
        self.assertEqual(render(image, plain)[0].tobytes(), render(image, boxed)[0].tobytes())

    def test_exposure_to_recipe_records_the_box_with_the_points(self):
        exposure = {"wb_gains": (1.2, 1.0, 0.8), "mm": tuple(BOX)}
        with_points = recipe_module.exposure_to_recipe({**exposure, "wb_points": [POINT]})
        self.assertEqual(with_points.ops[0]["points_box_mm"], BOX)
        no_points = recipe_module.exposure_to_recipe(exposure)
        self.assertEqual(no_points.ops[0], {"op": "neutral", "v": 1, "gains": [1.2, 1.0, 0.8]})
        no_box = recipe_module.exposure_to_recipe(
            {"wb_gains": (1.2, 1.0, 0.8), "wb_points": [POINT]}
        )
        self.assertNotIn("points_box_mm", no_box.ops[0])
        flat_box = recipe_module.exposure_to_recipe(
            {**exposure, "wb_points": [POINT], "mm": (1.0, 2.0, 0.0, 4.0)}
        )
        self.assertNotIn("points_box_mm", flat_box.ops[0])  # never a box with no area

    def test_the_box_round_trips_through_a_sidecar(self):
        tmp = make_scratch_dir()
        try:
            capture = tmp / "frame01.tiff"
            cast_patches().save(capture)
            rec = recipe_module.exposure_to_recipe(
                {"wb_gains": (1.2, 1.0, 0.8), "wb_points": [POINT], "mm": tuple(BOX)},
                source=recipe_module.source_from_file(capture),
            )
            recipe_module.save_sidecar(rec, capture)
            loaded = recipe_module.load_sidecar(str(capture))
            self.assertEqual(loaded["status"], "loaded")
            self.assertEqual(loaded["recipe"].ops[0]["points_box_mm"], BOX)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_copied_white_balance_travels_without_its_box(self):
        rec = Recipe(
            ops=[
                {
                    "op": "neutral",
                    "v": 1,
                    "gains": [1.2, 1.0, 0.8],
                    "points": [POINT],
                    "points_box_mm": BOX,
                }
            ]
        )
        self.assertEqual(pick_ops(rec), [{"op": "neutral", "v": 1, "gains": [1.2, 1.0, 0.8]}])

    def test_remap_points_keeps_points_as_they_are_in_an_equal_box(self):
        points = [{"x": 1.0, "y": 0.1, "rgb": [1, 2, 3]}, {"x": 1 / 3, "y": 0.7, "rgb": [9, 9, 9]}]
        kept = pipettes.remap_points(points, BOX, tuple(BOX))
        self.assertEqual(kept, [{**p, "rgb": [float(v) for v in p["rgb"]]} for p in points])
        self.assertIsNot(kept[0], points[0])


# --- 2. the White balance tool (display canary) ----------------------------


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NeutralToolBoxTests(_DisplayTestCase):
    def setUp(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        self.panel = AdjustmentPanel()
        self.tool = self.panel.tools["neutral"]

    def test_the_panel_recipe_keeps_a_loaded_box(self):
        """An Edit-pane save writes the panel's recipe: the box must survive it."""
        loaded = Recipe(
            ops=[
                {
                    "op": "neutral",
                    "v": 1,
                    "gains": [1.2, 1.0, 0.8],
                    "points": [POINT],
                    "points_box_mm": BOX,
                }
            ]
        )
        self.panel.set_recipe(loaded)
        self.assertEqual(self.panel.get_recipe().ops, loaded.ops)

    def test_a_loaded_box_is_carried_through_with_the_points(self):
        tool = self.tool
        tool.set_params({"gains": [1.2, 1.0, 0.8], "points": [POINT], "points_box_mm": BOX})
        self.assertEqual(tool.get_op()["points_box_mm"], BOX)
        tool.add_point({"x": 0.75, "y": 0.5, "rgb": [200.0, 160.0, 120.0]})
        self.assertEqual(tool.get_op()["points_box_mm"], BOX)  # same image, same box
        tool.remove_point(1)
        tool.remove_point(0)
        self.assertIsNone(tool.get_op())  # no points, no white balance, no box

    def test_plain_gains_and_a_file_without_a_box_carry_none(self):
        tool = self.tool
        tool.set_params({"gains": [1.2, 1.0, 0.8], "points": [POINT], "points_box_mm": BOX})
        tool.set_params({"gains": [1.2, 1.0, 0.8], "points": [POINT]})  # another file
        self.assertNotIn("points_box_mm", tool.get_op())
        tool.set_params({"gains": [1.2, 1.0, 0.8]})
        self.assertNotIn("points_box_mm", tool.get_op())


# --- 3. the Preview window (display canary) --------------------------------


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowReloadTests(_DisplayTestCase):
    """Load Settings from Capture… after the exposure's box moved.

    Before the fix the saved points came back as the same fractions of
    the NEW box, so the markers sat on other spots of the film. The dpi
    differs per axis so the mm check is not the px one.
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
            gtk_click(self.canvas, x, y)
        self.assertEqual(len(self.exposure()["wb_points"]), 2)
        self.gains = list(self.exposure()["wb_gains"])
        self.assertNotEqual(self.gains, [1.0, 1.0, 1.0])  # a real cast
        self.spots = self.marker_mm()
        self.points = [dict(p) for p in self.exposure()["wb_points"]]
        self.capture = self.scan(self.exposure(), "frame01.tiff")

    def tearDown(self):
        self.window._live.cancel()  # never let a timer outlive the test
        self.window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def scan(self, exposure, name):
        """Write ``exposure``'s sidecar the way a scan does, on a stub capture.

        The stub TIFF stands in for the scanner's file; the sidecar comes
        from the scan path's own writer, so it records whatever a real
        scan records. The exposure then knows its capture.
        """
        capture = self.tmp / name
        image = cast_patches()
        image.save(capture)
        adjusted, steps = apply_exposure_adjustments(image, exposure)
        self.assertTrue(steps)
        sidecar, error = write_adjusted_outputs(
            exposure, str(capture), adjusted, str(self.tmp / f"{capture.stem}_adjusted.tiff"), steps
        )
        self.assertIsNone(error)
        self.assertIsNotNone(sidecar)
        exposure["capture_path"] = str(capture)
        return capture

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

    def pin_mm(self):
        """Each drawn pin's spot on the scanner bed, in mm."""
        mm_x, mm_y = 25.4 / self.DPI[0], 25.4 / self.DPI[1]
        return [(pin["x"] * mm_x, pin["y"] * mm_y) for pin in self.canvas.get_pins()]

    def assert_spots(self, actual, expected):
        self.assertEqual(len(actual), len(expected), actual)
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

    def reload_own(self):
        self.window.apply_saved_settings(str(self.capture))

    def test_a_moved_box_reloads_every_marker_on_the_same_mm(self):
        before = self.capture.read_bytes()
        self.drag((70, 30), (5, 2), (10, 5))
        self.assertEqual(self.exposure()["px"], (30.0, 25.0, 130.0, 75.0))
        self.reload_own()
        self.assert_spots(self.marker_mm(), self.spots)
        self.assert_spots(self.pin_mm(), self.spots)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)
        tool = self.window._adjust_panel.tools["neutral"]
        self.assertEqual(tool.points(), self.exposure()["wb_points"])
        self.assertEqual(tool.get_op()["gains"], self.gains)
        self.assertEqual(self.capture.read_bytes(), before)  # only ever read

    def test_a_resized_box_reloads_every_marker_on_the_same_mm(self):
        self.drag((20, 20), (5, 5), (10, 10))  # the nw corner handle
        self.assertEqual(self.exposure()["px"], (30.0, 30.0, 120.0, 70.0))
        self.reload_own()
        self.assert_spots(self.marker_mm(), self.spots)
        self.assert_spots(self.pin_mm(), self.spots)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)

    def test_a_marker_outside_the_moved_box_is_dropped_and_gains_stay(self):
        self.drag((70, 30), (25, 0))  # left edge 45 px: point 1 (x 40) is out
        self.assertEqual(self.exposure()["px"], (45.0, 20.0, 145.0, 70.0))
        self.exposure()["wb_points"] = None  # whatever the window holds now
        self.reload_own()
        exposure = self.exposure()
        self.assertEqual(len(exposure["wb_points"]), 1)
        self.assert_spots(self.marker_mm(), self.spots[1:])
        self.assert_spots(self.pin_mm(), self.spots[1:])
        self.assertEqual(list(exposure["wb_gains"]), self.gains)  # the saved gains, no re-fit
        tool = self.window._adjust_panel.tools["neutral"]
        self.assertEqual(len(tool.points()), 1)
        self.assertEqual(tool.get_op()["gains"], self.gains)
        self.assertIn("Removed 1 neutral point(s)", self.window._status_label.get_text())

    def test_every_marker_outside_the_box_keeps_the_saved_gains(self):
        self.drag((20, 20), (85, 42))  # nw corner to (105, 62): both points out
        self.reload_own()
        exposure = self.exposure()
        self.assertIsNone(exposure["wb_points"])
        self.assertEqual(list(exposure["wb_gains"]), self.gains)
        self.assertEqual(self.canvas.get_pins(), [])
        self.assertIn("Removed 2 neutral point(s)", self.window._status_label.get_text())

    def test_an_unmoved_box_reloads_the_points_exactly(self):
        self.reload_own()
        self.assertEqual(self.exposure()["wb_points"], self.points)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)

    def test_a_sidecar_saved_before_the_fix_loads_as_before(self):
        """No recorded box: the points load as the saved fractions, as today."""
        old = recipe_module.load_sidecar(str(self.capture))["recipe"]
        ops = [
            {key: value for key, value in op.items() if key != "points_box_mm"}
            for op in old.ops
        ]
        recipe_module.save_sidecar(Recipe(ops=ops, source=old.source), self.capture)
        self.assertNotIn("points_box_mm", recipe_module.load_sidecar(str(self.capture))["recipe"].ops[0])
        self.drag((70, 30), (5, 2), (10, 5))
        self.reload_own()
        self.assertEqual(self.exposure()["wb_points"], self.points)
        self.assertEqual(list(self.exposure()["wb_gains"]), self.gains)

    def test_another_captures_settings_bring_gains_only(self):
        other = {
            "px": (0.0, 0.0, 10.0, 10.0),
            "mm": (0.0, 0.0, 5.0, 4.0),
            "wb_gains": (1.3, 1.0, 0.7),
            "wb_points": [{"x": 0.5, "y": 0.5, "rgb": [200.0, 150.0, 100.0]}],
        }
        capture = self.scan(other, "frame02.tiff")
        self.assertIn("points_box_mm", recipe_module.load_sidecar(str(capture))["recipe"].ops[0])
        self.drag((70, 30), (5, 2), (10, 5))
        self.window.apply_saved_settings(str(capture))
        self.assertIsNone(self.exposure().get("wb_points"))
        self.assertEqual(list(self.exposure()["wb_gains"]), [1.3, 1.0, 0.7])
        self.assertEqual(self.canvas.get_pins(), [])


if __name__ == "__main__":
    unittest.main()
