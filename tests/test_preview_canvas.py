"""Issues #46/#55/#73 — the preview canvas, its geometry and live overlay.

Two layers, scanner never involved (a hard project constraint — no
test may ever touch the real V550):

1. ``PreviewPureFunctionTests`` — the headless module-level helpers of
   ``studio.ui.preview_canvas``: per-axis px<->mm conversion (the v1
   single-dpi bug dead), source-aware mm clamping, exposure/handle
   hit-testing, rubber-band normalization, zoom-at-cursor math, the
   widget<->preview transform helpers and label formatting. These
   need PyGObject (the module imports GTK) but no display.

2. ``PreviewCanvasTests`` — the canvas widget's exposure lifecycle
   through its pure geometry path (add/move/resize/remove/select,
   callbacks, zoom methods) plus gesture-level simulation of the
   rubber-band flow and the issue #55 tool modes (draw / pan / pick:
   one pick per click whichever of drag-end and ``released`` comes
   first, since GTK sends drag-end for a click too; a drag picks
   nothing), the MIN_ZOOM fit fix for a 3815-px-tall TPU preview, and the
   per-exposure settings dict defaults. No display beyond widget
   construction.

The preview-window flow (detection, per-exposure settings, Test Scan,
the per-exposure scan session) lives in tests/test_preview_window.py.

3. ``CompareLayoutTests`` / ``OverlayTests`` (issue #73) — the pure
   before/after/split overlay placement math and the canvas's overlay
   state (set/clear/get, compare mode validation, ``pil_to_texture``).

Issue: https://github.com/NRC2021/densilume/issues/46
Issue: https://github.com/NRC2021/densilume/issues/55
Issue: https://github.com/NRC2021/densilume/issues/73

Run from the repo root:

    python3 -m unittest tests.test_preview_canvas -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Graphene", "1.0")
        gi.require_version("Gsk", "4.0")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


#: The live asymmetric case (issue #46 evidence): a TPU fast preview
#: delivers 808x3052 px over 68.58x242.316 mm at effective dpi
#: (299.3, 319.9) — the two axes differ, one dpi fits neither.
LIVE_DPI_X, LIVE_DPI_Y = 299.3, 319.9
LIVE_PX = (808, 3052)
LIVE_MM = (68.58, 242.316)

#: The owner's live "free-floating preview" case (issue #55): a TPU
#: preview of 1072x3815 px that could not fit at the old MIN_ZOOM.
TALL_PX = (1072, 3815)


if GTK_AVAILABLE:
    from studio.ui.preview_canvas import (
        COMPARE_MODES,
        FALLBACK_HEIGHT,
        FALLBACK_WIDTH,
        MAX_ZOOM,
        MIN_EXPOSURE_PX,
        MIN_ZOOM,
        PICK_CLICK_SLOP_PX,
        PreviewCanvas,
        TOOL_MODES,
        compare_layout,
        format_exposure_label,
        hit_test_exposures,
        hit_test_handles,
        mm_to_scan_area_v2,
        pil_to_texture,
        preview_to_widget,
        px_to_mm_v2,
        rubber_band,
        widget_to_preview,
        zoom_at_cursor,
    )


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
class PreviewPureFunctionTests(unittest.TestCase):
    """Headless helpers: conversions, clamping, hits, zoom, labels."""

    def test_px_to_mm_v2_live_asymmetric_case(self):
        """808x3052 px over 68.58x242.316 mm at dpi (299.3, 319.9)."""
        left, top, width, height = px_to_mm_v2(
            (0, 0, LIVE_PX[0], LIVE_PX[1]), LIVE_DPI_X, LIVE_DPI_Y
        )
        self.assertAlmostEqual(left, 0.0)
        self.assertAlmostEqual(top, 0.0)
        self.assertAlmostEqual(width, LIVE_MM[0], delta=0.05)
        self.assertAlmostEqual(height, LIVE_MM[1], delta=0.05)

    def test_px_to_mm_v2_maps_each_axis_with_its_own_dpi(self):
        """Equal px extents map to unequal mm when the dpi differ.

        This is the v1 bug dead: one dpi value must never map both
        axes (epkowa delivers ~200x320 on the flatbed, ~300x320 on
        the TPU, while the TIFF tag claims 400x400).
        """
        _left, _top, width, height = px_to_mm_v2((0, 0, 300, 300), 200.0, 300.0)
        self.assertAlmostEqual(width, 38.1)   # 300 px at 200 dpi
        self.assertAlmostEqual(height, 25.4)  # 300 px at 300 dpi
        # A box aligned to the dpi values maps exactly to inches.
        mm = px_to_mm_v2((299.3, 319.9, 598.6, 639.8), 299.3, 319.9)
        for value in mm:
            self.assertAlmostEqual(value, 25.4, places=6)

    def test_px_to_mm_v2_accepts_framedetect_dict_boxes(self):
        tuple_mm = px_to_mm_v2((100, 200, 500, 400), 100.0, 200.0)
        dict_mm = px_to_mm_v2(
            {"x0": 100, "y0": 200, "x1": 500, "y1": 400}, 100.0, 200.0
        )
        self.assertEqual(tuple_mm, dict_mm)
        self.assertAlmostEqual(tuple_mm[0], 25.4)   # x at 100 dpi
        self.assertAlmostEqual(tuple_mm[1], 25.4)   # y at 200 dpi
        self.assertAlmostEqual(tuple_mm[2], 101.6)
        self.assertAlmostEqual(tuple_mm[3], 25.4)

    def test_px_to_mm_v2_rejects_non_positive_dpi(self):
        with self.assertRaises(ValueError):
            px_to_mm_v2((0, 0, 1, 1), 0.0, 100.0)
        with self.assertRaises(ValueError):
            px_to_mm_v2((0, 0, 1, 1), 100.0, -1.0)

    def test_mm_to_scan_area_v2_clamps_to_the_given_bounds(self):
        from studio.acquire import PLATEN_MAX_X_MM, PLATEN_MAX_Y_MM

        bounds = (PLATEN_MAX_X_MM, PLATEN_MAX_Y_MM)
        clamped = mm_to_scan_area_v2((-5.0, -10.0, 300.0, 400.0), bounds)
        self.assertEqual(clamped[0], 0.0)
        self.assertEqual(clamped[1], 0.0)
        self.assertAlmostEqual(clamped[2], PLATEN_MAX_X_MM)
        self.assertAlmostEqual(clamped[3], PLATEN_MAX_Y_MM)

        # In-bounds boxes pass through unchanged, as clean floats.
        passthrough = mm_to_scan_area_v2((10, 20, 30.5, 40.25), bounds)
        self.assertEqual(passthrough, (10.0, 20.0, 30.5, 40.25))
        for value in passthrough:
            self.assertIsInstance(value, float)

    def test_mm_to_scan_area_v2_clamps_to_the_tpu_bounds(self):
        from studio.acquire import TPU_MAX_X_MM, TPU_MAX_Y_MM

        bounds = (TPU_MAX_X_MM, TPU_MAX_Y_MM)
        clamped = mm_to_scan_area_v2((0.0, 0.0, 76.2, 25.4), bounds)
        self.assertAlmostEqual(clamped[2], TPU_MAX_X_MM)  # 76.2 -> 68.58
        self.assertAlmostEqual(clamped[3], 25.4)

    def test_hit_test_exposures_edges_and_misses(self):
        exposures = [
            {"px": (0, 0, 100, 50)},
            {"px": (100, 0, 200, 50)},
        ]
        self.assertEqual(hit_test_exposures(exposures, 50, 25), 0)
        self.assertEqual(hit_test_exposures(exposures, 0, 0), 0)     # corner hits
        self.assertEqual(hit_test_exposures(exposures, 99, 49), 0)
        self.assertEqual(hit_test_exposures(exposures, 150, 10), 1)
        self.assertIsNone(hit_test_exposures(exposures, 250, 25))
        self.assertIsNone(hit_test_exposures(exposures, 50, 60))
        self.assertIsNone(hit_test_exposures([], 50, 25))

    def test_hit_test_exposures_topmost_wins_on_overlap(self):
        """Overlapping boxes: the topmost (last in list order) wins."""
        exposures = [
            {"px": (0, 0, 120, 50)},
            {"px": (100, 0, 200, 50)},
        ]
        self.assertEqual(hit_test_exposures(exposures, 110, 25), 1)

    def test_hit_test_handles_radius_and_corners(self):
        exposure = {"px": (0, 0, 100, 100)}
        self.assertEqual(hit_test_handles(exposure, 0, 0, 8), "nw")
        self.assertEqual(hit_test_handles(exposure, 2, 2, 8), "nw")   # inside
        self.assertEqual(hit_test_handles(exposure, 100, 100, 8), "se")
        self.assertEqual(hit_test_handles(exposure, 95, 5, 8), "ne")
        self.assertEqual(hit_test_handles(exposure, 5, 95, 8), "sw")
        self.assertIsNone(hit_test_handles(exposure, 20, 20, 8))      # outside
        self.assertIsNone(hit_test_handles(exposure, 8, 8, 8))        # too far
        # A point near two corners resolves to the first (nw) checked.
        self.assertEqual(hit_test_handles(exposure, 4, 4, 6), "nw")

    def test_rubber_band_normalizes_negative_extents(self):
        self.assertEqual(rubber_band((10, 20), (5, 8)), (5.0, 8.0, 10.0, 20.0))
        self.assertEqual(rubber_band((5, 8), (10, 20)), (5.0, 8.0, 10.0, 20.0))
        self.assertEqual(rubber_band((7, 9), (7, 9)), (7.0, 9.0, 7.0, 9.0))

    def test_zoom_at_cursor_keeps_the_image_point_fixed(self):
        new_zoom, new_pan = zoom_at_cursor(1.0, (0.0, 0.0), (100.0, 50.0), 2.0)
        self.assertAlmostEqual(new_zoom, 2.0)
        # The image point under the cursor maps to the same spot.
        image = widget_to_preview((100.0, 50.0), 1.0, (0.0, 0.0))
        moved = preview_to_widget(image, new_zoom, new_pan)
        self.assertAlmostEqual(moved[0], 100.0)
        self.assertAlmostEqual(moved[1], 50.0)

    def test_zoom_at_cursor_clamps_to_the_allowed_range(self):
        new_zoom, _pan = zoom_at_cursor(1.0, (10.0, 10.0), (5.0, 5.0), 1000.0)
        self.assertAlmostEqual(new_zoom, MAX_ZOOM)
        new_zoom, _pan = zoom_at_cursor(1.0, (10.0, 10.0), (5.0, 5.0), 0.0001)
        self.assertAlmostEqual(new_zoom, MIN_ZOOM)

    def test_min_zoom_is_low_enough_for_the_live_tpu_preview(self):
        """MIN_ZOOM 0.02 (issue #55): the 3815-px case fits at fit zoom."""
        self.assertLessEqual(MIN_ZOOM, 0.02)
        fit_zoom = min(FALLBACK_WIDTH / TALL_PX[0], FALLBACK_HEIGHT / TALL_PX[1])
        self.assertLessEqual(fit_zoom, 0.2)
        self.assertGreaterEqual(fit_zoom, MIN_ZOOM)

    def test_zoom_at_cursor_rejects_non_positive_zoom(self):
        with self.assertRaises(ValueError):
            zoom_at_cursor(0.0, (0.0, 0.0), (0.0, 0.0), 2.0)

    def test_transform_helpers_round_trip(self):
        zoom, pan = 2.5, (-30.0, 12.0)
        for point in ((0.0, 0.0), (12.0, 34.0), (500.5, -12.25)):
            widget = preview_to_widget(point, zoom, pan)
            back = widget_to_preview(widget, zoom, pan)
            self.assertAlmostEqual(back[0], point[0])
            self.assertAlmostEqual(back[1], point[1])

    def test_format_exposure_label_uses_the_owner_vocabulary(self):
        self.assertEqual(
            format_exposure_label(1, (0.0, 0.0, 36.5, 24.0)),
            "Exposure 1 — 36.5 × 24.0 mm",
        )
        self.assertEqual(
            format_exposure_label(12, (10.0, 20.0, 36.51, 24.04)),
            "Exposure 12 — 36.5 × 24.0 mm",
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewCanvasTests(_DisplayTestCase):
    """Canvas construction + exposure lifecycle via the pure path."""

    def make_canvas(self, size=(600, 300), dpi=(200.0, 300.0)):
        canvas = PreviewCanvas()
        canvas.set_preview(None, size, dpi)
        return canvas

    def test_canvas_starts_empty(self):
        canvas = PreviewCanvas()
        self.assertEqual(canvas.exposures, [])
        self.assertIsNone(canvas.get_selected_index())
        self.assertIsNone(canvas.get_preview_px_size())
        self.assertEqual(canvas.get_tool(), "draw")

    def test_add_exposure_selects_clamps_and_computes_mm(self):
        canvas = self.make_canvas(size=(600, 300), dpi=(200.0, 300.0))
        index = canvas.add_exposure_px((10, 20, 110, 120))
        self.assertEqual(index, 0)
        exposure = canvas.exposures[0]
        self.assertEqual(exposure["px"], (10.0, 20.0, 110.0, 120.0))
        self.assertTrue(exposure["checked"])
        self.assertEqual(exposure["brightness"], 0)
        self.assertEqual(exposure["contrast"], 0)
        self.assertIsNone(exposure["multipass"])
        self.assertEqual(canvas.get_selected_index(), 0)
        # Per-axis mm: 100 px at 200 dpi x, 100 px at 300 dpi y.
        self.assertAlmostEqual(exposure["mm"][2], 12.7)
        self.assertAlmostEqual(exposure["mm"][3], 100 * 25.4 / 300.0)

    def test_make_exposure_has_the_issue55_settings_defaults(self):
        """New keys default exactly as the plan specifies."""
        canvas = self.make_canvas()
        index = canvas.add_exposure_px((0, 0, 100, 100))
        exposure = canvas.exposures[index]
        self.assertEqual(exposure["levels"], (0, 1.0, 255))
        self.assertIsNone(exposure["profile"])
        self.assertEqual(exposure["sharpen"], 0.0)
        self.assertEqual(exposure["grain"], 0)
        self.assertIs(exposure["heal"], False)
        self.assertEqual(exposure["heal_sensitivity"], 50)
        self.assertIsNone(exposure["wb_gains"])
        # The legacy keys are still there.
        self.assertEqual(exposure["brightness"], 0)
        self.assertEqual(exposure["contrast"], 0)
        self.assertIn("multipass", exposure)

    def test_default_wb_gains_seed_new_exposures(self):
        canvas = self.make_canvas()
        canvas.default_wb_gains = (1.1, 1.0, 0.9)
        index = canvas.add_exposure_px((0, 0, 50, 50))
        self.assertEqual(canvas.exposures[index]["wb_gains"], (1.1, 1.0, 0.9))

    def test_add_exposure_clamps_to_the_image_bounds(self):
        canvas = self.make_canvas(size=(600, 300))
        index = canvas.add_exposure_px((-50, -50, 700, 400))
        self.assertEqual(canvas.exposures[index]["px"], (0.0, 0.0, 600.0, 300.0))

    def test_move_exposure_slides_and_stays_inside(self):
        canvas = self.make_canvas(size=(600, 300))
        index = canvas.add_exposure_px((100, 100, 200, 200))
        canvas.move_exposure(index, 25, -10)
        self.assertEqual(canvas.exposures[index]["px"], (125.0, 90.0, 225.0, 190.0))
        # A huge move clamps at the edge and keeps the box size.
        canvas.move_exposure(index, 10_000, 10_000)
        self.assertEqual(canvas.exposures[index]["px"], (500.0, 200.0, 600.0, 300.0))
        canvas.move_exposure(index, -10_000, -10_000)
        self.assertEqual(canvas.exposures[index]["px"], (0.0, 0.0, 100.0, 100.0))

    def test_resize_exposure_from_corner_with_min_size(self):
        canvas = self.make_canvas(size=(600, 300))
        index = canvas.add_exposure_px((10, 20, 110, 220))
        canvas.resize_exposure(index, "se", (200, 250))
        self.assertEqual(canvas.exposures[index]["px"], (10.0, 20.0, 200.0, 250.0))
        canvas.resize_exposure(index, "nw", (50, 60))
        self.assertEqual(canvas.exposures[index]["px"], (50.0, 60.0, 200.0, 250.0))
        # Minimum size ~8 preview px on both axes.
        canvas.resize_exposure(index, "se", (51, 61))
        x0, y0, x1, y1 = canvas.exposures[index]["px"]
        self.assertGreaterEqual(x1 - x0, MIN_EXPOSURE_PX - 1e-6)
        self.assertGreaterEqual(y1 - y0, MIN_EXPOSURE_PX - 1e-6)

    def test_remove_exposure_clears_selection(self):
        canvas = self.make_canvas()
        canvas.add_exposure_px((0, 0, 50, 50))
        index = canvas.add_exposure_px((100, 0, 150, 50))
        canvas.remove_exposure(index)
        self.assertEqual(len(canvas.exposures), 1)
        self.assertIsNone(canvas.get_selected_index())

    def test_change_callbacks_fire(self):
        canvas = self.make_canvas()
        events = []
        canvas.on_exposures_changed = lambda: events.append("exposures")
        canvas.on_selection_changed = lambda: events.append("selection")

        canvas.add_exposure_px((0, 0, 50, 50))
        self.assertIn("exposures", events)
        self.assertIn("selection", events)

        events.clear()
        canvas.set_selected(None)
        self.assertEqual(events, ["selection"])

        events.clear()
        canvas.move_exposure(0, 5, 5)
        self.assertEqual(events, ["exposures"])

    def test_set_exposures_replaces_wholesale(self):
        canvas = self.make_canvas()
        canvas.add_exposure_px((0, 0, 50, 50))
        fresh = [
            canvas.make_exposure((10, 10, 60, 60)),
            canvas.make_exposure((70, 70, 120, 120)),
        ]
        canvas.set_exposures(fresh)
        self.assertEqual(len(canvas.exposures), 2)
        self.assertIsNone(canvas.get_selected_index())

    def test_zoom_methods(self):
        canvas = self.make_canvas(size=(600, 300))
        canvas.zoom_fit()
        # 240x400 fallback view over 600x300 px -> 0.4.
        self.assertAlmostEqual(canvas._zoom, 0.4)
        canvas.zoom_100()
        self.assertAlmostEqual(canvas._zoom, 1.0)
        canvas.zoom_in()
        self.assertAlmostEqual(canvas._zoom, 1.25)
        canvas.zoom_out()
        self.assertAlmostEqual(canvas._zoom, 1.0)

    def test_zoom_to_exposure_centers_the_box(self):
        canvas = self.make_canvas(size=(600, 300))
        index = canvas.add_exposure_px((10, 20, 110, 220))
        canvas.zoom_to_exposure(index)
        self.assertGreater(canvas._zoom, 1.0)
        center = preview_to_widget((60.0, 120.0), canvas._zoom, canvas._pan)
        self.assertAlmostEqual(center[0], 240 / 2.0, delta=1.0)
        self.assertAlmostEqual(center[1], 400 / 2.0, delta=1.0)

    def test_min_zoom_fit_shows_the_3815px_preview_entirely(self):
        """Issue #55 fit fix: zoom <= 0.2 and the drawn rect is inside."""
        from gi.repository import Gdk, GdkPixbuf, Gtk

        canvas = PreviewCanvas()
        rect = Gdk.Rectangle()
        rect.x, rect.y = 0, 0
        rect.width, rect.height = 500, 380
        canvas.size_allocate(rect, -1)

        # A real texture at the owner's live TPU preview size.
        buf = GdkPixbuf.Pixbuf.new(
            GdkPixbuf.Colorspace.RGB, False, 8, 2, 2
        )
        texture = Gdk.Texture.new_for_pixbuf(buf)
        canvas.set_preview(texture, TALL_PX, (299.3, 319.9))
        canvas.zoom_fit()

        self.assertLessEqual(canvas._zoom, 0.2)
        self.assertGreaterEqual(canvas._zoom, MIN_ZOOM)

        # The drawn rect (exactly what do_snapshot computes for the
        # texture) stays within the widget's bounds — the preview can
        # never free-float over other widgets.
        x0, y0 = preview_to_widget((0.0, 0.0), canvas._zoom, canvas._pan)
        x1, y1 = preview_to_widget(
            (float(TALL_PX[0]), float(TALL_PX[1])), canvas._zoom, canvas._pan
        )
        self.assertGreaterEqual(x0, -1e-6)
        self.assertGreaterEqual(y0, -1e-6)
        self.assertLessEqual(x1, canvas.get_width() + 1e-6)
        self.assertLessEqual(y1, canvas.get_height() + 1e-6)

        # And the snapshot rendering itself is clipped and cairo-free.
        snapshot = Gtk.Snapshot.new()
        canvas.do_snapshot(snapshot)

    def test_view_center_preview_tracks_the_view(self):
        canvas = self.make_canvas(size=(600, 300))
        canvas.zoom_fit()
        center = canvas.view_center_preview()
        widget_center = preview_to_widget(center, canvas._zoom, canvas._pan)
        self.assertAlmostEqual(widget_center[0], 240 / 2.0, delta=1.0)
        self.assertAlmostEqual(widget_center[1], 400 / 2.0, delta=1.0)

    # -- tool modes (issue #55) ------------------------------------------

    def test_set_tool_validates_and_switches(self):
        canvas = self.make_canvas()
        self.assertEqual(canvas.get_tool(), "draw")
        for tool in TOOL_MODES:
            canvas.set_tool(tool)
            self.assertEqual(canvas.get_tool(), tool)
        with self.assertRaises(ValueError):
            canvas.set_tool("magic")

    def test_pick_tool_click_fires_on_pick_with_preview_px(self):
        canvas = self.make_canvas(size=(600, 300), dpi=(200.0, 300.0))
        canvas.add_exposure_px((0, 0, 50, 50))
        canvas.set_selected(None)
        picks = []
        canvas.on_pick = lambda x, y: picks.append((x, y))
        canvas.set_tool("pick")

        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_released(None, 1, 10, 10)

        self.assertEqual(len(picks), 1)
        expected = widget_to_preview((10, 10), canvas._zoom, canvas._pan)
        self.assertAlmostEqual(picks[0][0], expected[0])
        self.assertAlmostEqual(picks[0][1], expected[1])
        # No box drawing and no selection changes in pick mode.
        self.assertEqual(len(canvas.exposures), 1)
        self.assertIsNone(canvas.get_selected_index())

    def test_pick_tool_drag_does_not_fire_on_pick(self):
        canvas = self.make_canvas()
        picks = []
        canvas.on_pick = lambda x, y: picks.append((x, y))
        canvas.set_tool("pick")
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 40, 40)
        canvas._on_drag_end(None, 40, 40)
        canvas._on_released(None, 1, 50, 50)
        self.assertEqual(picks, [])
        self.assertEqual(canvas.exposures, [])

    def test_pick_tool_click_fires_once_whichever_end_signal_comes_first(self):
        """A click delivers ONE pick in either signal order (issue #80).

        In the running app GTK emits drag-end for a click too, and
        before ``released``: the canvas adds its click gesture first and
        GTK runs a widget's controllers newest first. drag-end used to
        clear the pick, so no Pick Color, ``Add Point`` or black/white
        pipette click ever reached ``on_pick`` (River, 2026-12-21).
        """
        orders = {
            "drag-end first, as GTK delivers it": ("drag-end", "released"),
            "released first": ("released", "drag-end"),
        }
        for label, order in orders.items():
            with self.subTest(label):
                canvas = self.make_canvas()
                picks = []
                canvas.on_pick = lambda x, y: picks.append((x, y))
                canvas.set_tool("pick")
                canvas._on_pressed(None, 1, 10, 10)
                for signal in order:
                    if signal == "drag-end":
                        canvas._on_drag_end(None, 0.0, 0.0)
                    else:
                        canvas._on_released(None, 1, 10, 10)
                self.assertEqual(len(picks), 1)
                expected = widget_to_preview((10, 10), canvas._zoom, canvas._pan)
                self.assertAlmostEqual(picks[0][0], expected[0])
                self.assertAlmostEqual(picks[0][1], expected[1])

    def test_pick_tool_wobble_picks_the_pressed_spot_and_a_drag_picks_nothing(self):
        """Within ``PICK_CLICK_SLOP_PX`` a press is a click; beyond, a drag."""
        for move, count in ((PICK_CLICK_SLOP_PX - 1.0, 1), (PICK_CLICK_SLOP_PX + 1.0, 0)):
            with self.subTest(move=move):
                canvas = self.make_canvas()
                picks = []
                canvas.on_pick = lambda x, y: picks.append((x, y))
                canvas.set_tool("pick")
                canvas._on_pressed(None, 1, 10, 10)
                canvas._on_drag_update(None, move, 0.0)
                canvas._on_drag_end(None, move, 0.0)
                canvas._on_released(None, 1, 10 + move, 10)
                self.assertEqual(len(picks), count)
                if count:
                    expected = widget_to_preview((10, 10), canvas._zoom, canvas._pan)
                    self.assertAlmostEqual(picks[0][0], expected[0])
                    self.assertAlmostEqual(picks[0][1], expected[1])

    def test_pan_tool_left_drag_pans_without_exposures(self):
        canvas = self.make_canvas(size=(600, 300))
        canvas.set_tool("pan")
        start_pan = canvas._pan
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 25, 15)
        self.assertEqual(canvas._pan, (start_pan[0] + 25, start_pan[1] + 15))
        canvas._on_drag_end(None, 25, 15)
        canvas._on_released(None, 1, 35, 25)
        # Pan never draws boxes or changes the selection.
        self.assertEqual(canvas.exposures, [])
        self.assertIsNone(canvas.get_selected_index())

    def test_double_click_zooms_to_exposure_only_in_draw_mode(self):
        canvas = self.make_canvas(size=(600, 300))
        canvas.add_exposure_px((10, 20, 110, 220))
        canvas.zoom_fit()
        zoom_before = canvas._zoom
        # The exposure center in widget px after the fit.
        cx, cy = preview_to_widget((60.0, 120.0), canvas._zoom, canvas._pan)

        canvas.set_tool("draw")
        canvas._on_pressed(None, 2, cx, cy)   # inside the exposure
        self.assertGreater(canvas._zoom, zoom_before)

        canvas.set_tool("pick")
        zoom_before = canvas._zoom
        canvas._on_pressed(None, 2, cx, cy)
        self.assertEqual(canvas._zoom, zoom_before)

    # -- rubber band (draw mode, unchanged behavior) ----------------------

    def test_rubber_band_gesture_creates_an_exposure(self):
        """Drag on empty space -> a new, clamped, selected Exposure."""
        canvas = self.make_canvas(size=(600, 300))
        canvas._on_pressed(None, 1, 10, 10)     # empty area -> band
        canvas._on_drag_update(None, 100, 80)   # drag
        canvas._on_drag_end(None, 100, 80)
        self.assertEqual(len(canvas.exposures), 1)
        self.assertEqual(canvas.exposures[0]["px"], (10.0, 10.0, 110.0, 90.0))
        self.assertEqual(canvas.get_selected_index(), 0)

    def test_rubber_band_below_threshold_is_just_a_click(self):
        canvas = self.make_canvas(size=(600, 300))
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 1, 1)
        canvas._on_drag_end(None, 1, 1)
        self.assertEqual(canvas.exposures, [])
        self.assertIsNone(canvas.get_selected_index())

    def test_escape_cancels_the_rubber_band(self):
        from gi.repository import Gdk

        canvas = self.make_canvas(size=(600, 300))
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 50, 50)
        self.assertIsNotNone(canvas._band)
        handled = canvas._on_key_pressed(None, Gdk.KEY_Escape, 0, 0)
        self.assertTrue(handled)
        self.assertIsNone(canvas._band)
        # The half-drawn box is not committed.
        canvas._on_drag_end(None, 50, 50)
        self.assertEqual(canvas.exposures, [])

    def test_delete_key_removes_the_selected_exposure(self):
        from gi.repository import Gdk

        canvas = self.make_canvas()
        canvas.add_exposure_px((0, 0, 50, 50))
        handled = canvas._on_key_pressed(None, Gdk.KEY_Delete, 0, 0)
        self.assertTrue(handled)
        self.assertEqual(canvas.exposures, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CompareLayoutTests(unittest.TestCase):
    """Pure before/after/split overlay placement (issue #73, plan §2.7)."""

    BOX = (100.0, 50.0, 300.0, 200.0)
    ZOOM = 2.0
    PAN = (10.0, 20.0)

    def widget_box(self):
        x, y = preview_to_widget((self.BOX[0], self.BOX[1]), self.ZOOM, self.PAN)
        x1, y1 = preview_to_widget((self.BOX[2], self.BOX[3]), self.ZOOM, self.PAN)
        return (x, y, x1 - x, y1 - y)

    def test_before_draws_nothing(self):
        self.assertIsNone(compare_layout(self.BOX, self.ZOOM, self.PAN, "before"))

    def test_after_is_the_whole_box_in_widget_space(self):
        layout = compare_layout(self.BOX, self.ZOOM, self.PAN, "after")
        expected = self.widget_box()
        self.assertEqual(layout["image"], expected)
        self.assertEqual(layout["clip"], expected)
        self.assertIsNone(layout["divider"])

    def test_split_clips_the_right_half_with_a_centre_divider(self):
        layout = compare_layout(self.BOX, self.ZOOM, self.PAN, "split")
        x, y, w, h = self.widget_box()
        self.assertEqual(layout["image"], (x, y, w, h))
        # Right half only: clip starts at the box's vertical centre.
        divider = x + w / 2.0
        self.assertAlmostEqual(layout["divider"], divider)
        self.assertAlmostEqual(layout["clip"][0], divider)
        self.assertAlmostEqual(layout["clip"][2], w / 2.0)
        self.assertEqual(layout["clip"][1], y)
        self.assertEqual(layout["clip"][3], h)

    def test_unknown_mode_raises_value_error(self):
        with self.assertRaises(ValueError):
            compare_layout(self.BOX, self.ZOOM, self.PAN, "bogus")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class OverlayTests(_DisplayTestCase):
    """Canvas overlay state and PIL texture conversion (issue #73)."""

    BOX = (100.0, 50.0, 300.0, 200.0)

    def make_canvas(self):
        canvas = PreviewCanvas()
        canvas.set_preview(None, (600, 300), (200.0, 300.0))
        return canvas

    def test_default_compare_mode_is_after(self):
        self.assertEqual(PreviewCanvas().get_compare_mode(), "after")
        self.assertEqual(self.make_canvas().get_compare_mode(), "after")

    def test_set_compare_mode_validates(self):
        canvas = self.make_canvas()
        with self.assertRaises(ValueError):
            canvas.set_compare_mode("bogus")
        canvas.set_compare_mode("split")
        self.assertEqual(canvas.get_compare_mode(), "split")
        self.assertIn(canvas.get_compare_mode(), COMPARE_MODES)

    def test_overlay_round_trips_through_get_overlay(self):
        from PIL import Image

        canvas = self.make_canvas()
        texture = pil_to_texture(Image.new("RGB", (4, 4)))
        canvas.set_overlay(texture, self.BOX)
        stored_texture, stored_box = canvas.get_overlay()
        self.assertIs(stored_texture, texture)
        self.assertEqual(stored_box, self.BOX)
        canvas.clear_overlay()
        self.assertIsNone(canvas.get_overlay())

    def test_set_overlay_with_none_clears(self):
        from PIL import Image

        canvas = self.make_canvas()
        canvas.set_overlay(pil_to_texture(Image.new("RGB", (2, 2))), self.BOX)
        canvas.set_overlay(None, self.BOX)
        self.assertIsNone(canvas.get_overlay())

    def test_set_preview_clears_the_overlay(self):
        from PIL import Image

        canvas = self.make_canvas()
        canvas.set_overlay(pil_to_texture(Image.new("RGB", (2, 2))), self.BOX)
        canvas.set_preview(None, (600, 300), (200.0, 300.0))
        self.assertIsNone(canvas.get_overlay())

    def test_pil_to_texture_rgb_size(self):
        from PIL import Image

        texture = pil_to_texture(Image.new("RGB", (7, 5)))
        self.assertEqual(texture.get_width(), 7)
        self.assertEqual(texture.get_height(), 5)

    def test_pil_to_texture_converts_mode_l_without_error(self):
        from PIL import Image

        texture = pil_to_texture(Image.new("L", (3, 2)))
        self.assertEqual(texture.get_width(), 3)
        self.assertEqual(texture.get_height(), 2)


if __name__ == "__main__":
    unittest.main()
