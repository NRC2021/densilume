"""Issue #46 — embedded preview canvas on the Scan page.

Replacement for tests/test_preview_dialog.py (the separate preview
window is gone — the preview now lives INLINE on the Scan page).
Four layers, all with the scanner stubbed (a hard project constraint —
no test may ever touch the real V550):

1. ``PreviewPureFunctionTests`` — the headless module-level helpers of
   ``studio.ui.preview_canvas``: per-axis px<->mm conversion (the v1
   single-dpi bug dead), source-aware mm clamping, exposure/handle
   hit-testing, rubber-band normalization, zoom-at-cursor math, the
   widget<->preview transform helpers and label formatting. These
   need PyGObject (the module imports GTK) but no display.

2. ``PreviewCanvasTests`` — the canvas widget's exposure lifecycle
   through its pure geometry path (add/move/resize/remove/select,
   callbacks, zoom methods) plus gesture-level simulation of the
   rubber-band flow (no display beyond widget construction).

3. ``PreviewFlowTests`` — the Scan page's preview flow against a
   PIL-drawn synthetic 3-frame strip (mirroring
   tests/test_framedetect.py's synthesis): detection populates
   editable exposures, the checklist stays in sync with the canvas,
   per-exposure settings update the exposure dicts (runtime state),
   busy sensitivity and honest failure. ``acquire.preview_scan`` is
   always stubbed.

4. ``ScanExposureFlowTests`` — "Scan Selected Exposures…" with an
   ``acquire.scan_frame`` stub (records path, area_mm, brightness,
   contrast; writes a real small TIFF): per-exposure settings reach
   the stub, ``_exposureNN`` naming, multi-pass ``_pN`` paths +
   ``hdr.merge_passes``, the ``_capture8`` depth convention,
   failure isolation, stop-between-items, and the one-output →
   Convert / several → Queue routing.

Issue: https://github.com/NRC2021/pickle-negatives/issues/46

Run from the repo root:

    python3 -m unittest tests.test_preview_canvas -v
"""

import os
import random
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-preview-canvas-tests-", dir=_SCRATCH_BASE)
    ).resolve()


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


# --- synthetic strip geometry (original-scale pixels) ---------------------

STRIP_LONG = 600           # axis carrying the frames
STRIP_SHORT = 300          # cross axis
FRAME_COUNT = 3
FRAME_SPAN = 150           # frame window along the strip axis
GAP_SPAN = 50              # uniform grey gap between frames
MARGIN = 25                # grey end margin on each side
GAP_COLOUR = (128, 128, 128)
PREVIEW_DPI = 150.0

#: The live asymmetric case (issue #46 evidence): a TPU fast preview
#: delivers 808x3052 px over 68.58x242.316 mm at effective dpi
#: (299.3, 319.9) — the two axes differ, one dpi fits neither.
LIVE_DPI_X, LIVE_DPI_Y = 299.3, 319.9
LIVE_PX = (808, 3052)
LIVE_MM = (68.58, 242.316)

HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041",
    model="Epson Perfection V550 Photo",
)


def build_strip(path) -> Path:
    """Write a deterministic synthetic 3-frame strip preview scan.

    Same construction as tests/test_framedetect.py's strip (shared
    ``random.Random(42)`` noise, per-frame base colour), sized so
    framedetect finds exactly three frames.
    """
    size = (STRIP_LONG, STRIP_SHORT)
    im = Image.new("RGB", size, GAP_COLOUR)
    rng = random.Random(42)
    for index in range(FRAME_COUNT):
        start = MARGIN + index * (FRAME_SPAN + GAP_SPAN)
        base = (30 + 30 * index, 60 + 20 * index, 90 + 10 * index)
        pixels = [
            tuple(
                max(0, min(255, base[channel] + rng.randrange(64) - 32))
                for channel in range(3)
            )
            for _ in range(FRAME_SPAN * STRIP_SHORT)
        ]
        frame = Image.new("RGB", (FRAME_SPAN, STRIP_SHORT))
        frame.putdata(pixels)
        im.paste(frame, (start, 0))
    im.save(path, format="TIFF")
    return Path(path)


def write_frame_tiff(path) -> Path:
    """A tiny real TIFF (>= 1000 bytes) standing in for one scan."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 30), (100, 120, 140)).save(path, format="TIFF")
    return path


def wait_until(predicate, timeout=10.0):
    """Pump the main loop (non-blocking iterations) until predicate().

    Worker threads report through GLib.idle_add, so GUI assertions
    must wait for the queued callbacks to dispatch — same technique
    as tests/test_framedetect.py's batch test.
    """
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


if GTK_AVAILABLE:
    import studio.acquire as acquire_module
    import studio.depth as depth_module
    import studio.hdr as hdr_module
    import studio.ui.scan_page as scan_module
    from studio.acquire import AcquisitionError, ScannerNotReady
    from studio.settings import Settings
    from studio.ui.preview_canvas import (
        MAX_ZOOM,
        MIN_EXPOSURE_PX,
        MIN_ZOOM,
        PreviewCanvas,
        format_exposure_label,
        hit_test_exposures,
        hit_test_handles,
        mm_to_scan_area_v2,
        preview_to_widget,
        px_to_mm_v2,
        rubber_band,
        widget_to_preview,
        zoom_at_cursor,
    )
    from studio.ui.scan_page import ScanPage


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
class PreviewFlowTests(_DisplayTestCase):
    """Scan page preview flow: detection, checklist sync, busy state."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.strip = build_strip(self.tmp / "strip.tiff")

        # The scanner is ALWAYS stubbed; these tests also pump the
        # main loop, which dispatches leftover idle device probes
        # from OTHER tests' ScanPages — they must hit a stub, never
        # the real `scanimage -L` (house rule).
        for name, stub in (
            ("list_scanners", lambda timeout=30: [HEALTHY_SCANNER]),
            ("is_scanner_healthy", lambda timeout=30: True),
        ):
            probe = mock.patch.object(scan_module, name, stub)
            probe.start()
            self.addCleanup(probe.stop)

        # Never touch the real ~/.cache preview slot from tests.
        preview_file = mock.patch.object(
            scan_module, "PREVIEW_FILE", self.tmp / "preview.tiff"
        )
        preview_file.start()
        self.addCleanup(preview_file.stop)

        self.preview_calls = []

    def tearDown(self):
        # Dispatch still-queued idle callbacks (e.g. a page's initial
        # scanner probe) while the stubs are still active so they can
        # never leak into a later test's main-loop pump.
        wait_until(lambda: False, timeout=0.1)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- stub installation ------------------------------------------------

    def install_preview_stub(self, image=None, error=None, gate=None):
        """Fake acquire.preview_scan: copies the strip, v2 result shape."""
        image = image or self.strip

        def fake_preview_scan(
            output_path,
            device=None,
            source="Flatbed",
            film_type=None,
            quality="detailed",
            timeout=300,
        ):
            self.preview_calls.append(
                {
                    "output_path": str(output_path),
                    "source": source,
                    "film_type": film_type,
                    "quality": quality,
                }
            )
            if gate is not None:
                gate.wait(timeout=5)
            if error is not None:
                raise error
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(image, path)
            with Image.open(image) as im:
                width, height = im.size
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(path),
                "command": "stubbed preview",
                "stdout": "",
                "stderr": "",
                "file_size": path.stat().st_size,
                "dpi": (PREVIEW_DPI, PREVIEW_DPI),
                "dpi_tag": (400.0, 400.0),
                "requested_mm": (0.0, 0.0, 215.9, 297.18),
                "width": width,
                "height": height,
            }

        patcher = mock.patch.object(
            acquire_module, "preview_scan", fake_preview_scan
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers -----------------------------------------------------------

    def make_page(self, settings=None):
        settings = settings if settings is not None else Settings(
            path=self.tmp / "settings.json"
        )
        page = ScanPage(settings=settings)
        page._check_scanner()  # the queued probe may not have run yet
        return page

    def run_preview(self, page):
        """Click Preview and pump until the preview lands."""
        page._preview_button.emit("clicked")
        self.assertTrue(page._preview_running)
        ok = wait_until(lambda: not page._preview_running, timeout=10.0)
        self.assertTrue(ok, "the stubbed preview never completed")

    # -- the tests ---------------------------------------------------------

    def test_preview_populates_exposures_from_detection(self):
        self.install_preview_stub()
        page = self.make_page()
        self.run_preview(page)

        exposures = page._canvas.exposures
        self.assertEqual(len(exposures), 3)
        self.assertTrue(all(e["checked"] for e in exposures))
        self.assertEqual(len(page._exposure_rows), 3)  # plus All/None rows
        self.assertIsNotNone(page._all_row)
        self.assertIsNotNone(page._none_row)
        self.assertIn("3 exposures detected", page._status_label.get_text())

        # The canvas carries the computed per-axis dpi and px size.
        self.assertEqual(page._canvas.get_dpi(), (PREVIEW_DPI, PREVIEW_DPI))
        self.assertEqual(
            page._canvas.get_preview_px_size(), (STRIP_LONG, STRIP_SHORT)
        )
        # The preview geometry is stored for reference.
        self.assertEqual(page._preview_requested_mm, (0.0, 0.0, 215.9, 297.18))
        # The inline section is revealed — no separate window exists.
        self.assertTrue(page._preview_revealer.get_reveal_child())
        # Both scan controls are re-enabled after the preview lands.
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())

    def test_no_exposures_message_suggests_adjusting_placement(self):
        flat = self.tmp / "flat.tiff"
        Image.new("RGB", (STRIP_LONG, STRIP_SHORT), (100, 100, 100)).save(
            flat, format="TIFF"
        )
        self.install_preview_stub(image=flat)
        page = self.make_page()
        self.run_preview(page)

        self.assertEqual(page._canvas.exposures, [])
        status = page._status_label.get_text()
        self.assertIn("no inter-frame gaps", status)
        self.assertIn(
            "adjust the strip placement so gaps between frames are visible "
            "— or draw boxes by hand",
            status,
        )

    def test_preview_failure_is_honest_and_buttons_recover(self):
        self.install_preview_stub(error=ScannerNotReady("no V550 (stubbed)"))
        page = self.make_page()
        self.run_preview(page)

        status = page._status_label.get_text()
        self.assertIn("Preview scan failed", status)
        self.assertIn("no V550 (stubbed)", status)
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())
        self.assertEqual(page._canvas.exposures, [])

    def test_preview_busy_locks_both_buttons_until_done(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.install_preview_stub(gate=gate)
        page = self.make_page()

        page._preview_button.emit("clicked")
        # Busy: both scan controls are insensitive.
        self.assertTrue(page._preview_running)
        self.assertFalse(page._scan_button.get_sensitive())
        self.assertFalse(page._preview_button.get_sensitive())

        gate.set()
        ok = wait_until(lambda: not page._preview_running, timeout=10.0)
        self.assertTrue(ok)
        self.assertTrue(page._scan_button.get_sensitive())
        self.assertTrue(page._preview_button.get_sensitive())

    def test_second_preview_click_while_running_is_ignored(self):
        self.install_preview_stub()
        page = self.make_page()
        page._preview_running = True
        page._on_preview(None)
        self.assertEqual(self.preview_calls, [])
        page._preview_running = False

    def test_preview_passes_source_film_type_and_quality(self):
        self.install_preview_stub()
        page = self.make_page()
        page._source_row.set_selected(1)   # Transparency Unit
        page._film_row.set_selected(0)     # Negative Film
        page._quality_row.set_selected(1)  # Fast
        self.run_preview(page)

        call = self.preview_calls[0]
        self.assertEqual(call["source"], "Transparency Unit")
        self.assertEqual(call["film_type"], "Negative Film")
        self.assertEqual(call["quality"], "fast")

    def test_checklist_check_toggles_sync_exposure_state(self):
        self.install_preview_stub()
        page = self.make_page()
        self.run_preview(page)

        page._exposure_rows[1]["check"].set_active(False)
        self.assertFalse(page._canvas.exposures[1]["checked"])
        page._exposure_rows[1]["check"].set_active(True)
        self.assertTrue(page._canvas.exposures[1]["checked"])

    def test_all_and_none_rows(self):
        self.install_preview_stub()
        page = self.make_page()
        self.run_preview(page)

        page._none_row.activate()
        self.assertTrue(all(not e["checked"] for e in page._canvas.exposures))
        page._all_row.activate()
        self.assertTrue(all(e["checked"] for e in page._canvas.exposures))

    def test_selection_syncs_between_rows_and_canvas(self):
        self.install_preview_stub()
        page = self.make_page()
        self.run_preview(page)

        # Row click -> canvas selection -> highlighted row + settings.
        page._exposure_rows[2]["row"].activate()
        self.assertEqual(page._canvas.get_selected_index(), 2)
        self.assertTrue(page._exposure_rows[2]["row"].has_css_class("selected"))
        self.assertFalse(page._exposure_rows[0]["row"].has_css_class("selected"))
        self.assertEqual(
            page._exposure_settings_group.get_title(), "Exposure 3"
        )
        self.assertTrue(page._exposure_settings_group.get_visible())

        # Canvas click -> rows follow.
        page._canvas.set_selected(0)
        self.assertTrue(page._exposure_rows[0]["row"].has_css_class("selected"))
        self.assertFalse(page._exposure_rows[2]["row"].has_css_class("selected"))

        # Deselect hides the per-exposure settings group.
        page._canvas.set_selected(None)
        self.assertFalse(page._exposure_settings_group.get_visible())

    def test_remove_buttons_remove_exposures(self):
        self.install_preview_stub()
        page = self.make_page()
        self.run_preview(page)

        page._exposure_rows[1]["remove"].emit("clicked")
        self.assertEqual(len(page._canvas.exposures), 2)
        self.assertEqual(len(page._exposure_rows), 2)

        page._canvas.set_selected(0)
        page._exp_remove_button.emit("clicked")
        self.assertEqual(len(page._canvas.exposures), 1)

    def test_per_exposure_settings_update_the_dict_immediately(self):
        self.install_preview_stub()
        page = self.make_page()
        self.run_preview(page)
        page._canvas.set_selected(0)
        exposure = page._canvas.exposures[0]

        page._brightness_row.set_value(5)
        self.assertEqual(exposure["brightness"], 5)
        page._contrast_row.set_value(-10)
        self.assertEqual(exposure["contrast"], -10)

        # Multi-pass switch stores the offset; toggling off clears it.
        page._multi_switch.set_active(True)
        self.assertIsNotNone(exposure["multipass"])
        page._offset_row.set_value(-55)
        self.assertEqual(exposure["multipass"], -55)
        page._multi_switch.set_active(False)
        self.assertIsNone(exposure["multipass"])

        # Per-exposure values are runtime state: nothing persisted.
        disk = self.tmp / "settings.json"
        if disk.exists():
            text = disk.read_text()
            self.assertNotIn('"brightness"', text)
            self.assertNotIn('"contrast"', text)
            self.assertNotIn('"multipass"', text)

    def test_exposure_defaults_come_from_the_multiexposure_settings(self):
        settings = Settings(path=self.tmp / "settings.json")
        settings.set("multiexposure_enabled", True)
        settings.set("multiexposure_offset", -55)
        self.install_preview_stub()
        page = self.make_page(settings=settings)
        self.run_preview(page)

        for exposure in page._canvas.exposures:
            self.assertEqual(exposure["multipass"], -55)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanExposureFlowTests(_DisplayTestCase):
    """Scan Selected Exposures: scan_frame stub, naming, routing."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.merge_calls = []
        self.convert_calls = []

        # House rule: these tests pump the main loop; every leftover
        # idle device probe must hit a stub, never the real scanner.
        for name, stub in (
            ("list_scanners", lambda timeout=30: [HEALTHY_SCANNER]),
            ("is_scanner_healthy", lambda timeout=30: True),
        ):
            probe = mock.patch.object(scan_module, name, stub)
            probe.start()
            self.addCleanup(probe.stop)

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- stub installation ------------------------------------------------

    def install_scan_stub(self, page=None, stop_after_call=None, fail_on_call=None):
        """Fake acquire.scan_frame recording calls, writing real TIFFs."""

        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append(
                {
                    "path": str(output_path),
                    "area_mm": tuple(area_mm),
                    "brightness": brightness,
                    "contrast": contrast,
                    "resolution": resolution,
                    "source": source,
                    "film_type": film_type,
                }
            )
            if fail_on_call is not None and len(self.scan_calls) == fail_on_call:
                raise AcquisitionError("scan exploded (stubbed)")
            write_frame_tiff(output_path)
            if (
                stop_after_call is not None
                and len(self.scan_calls) == stop_after_call
                and page is not None
            ):
                page._stop_requested = True  # the user pressed Stop
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "clamped": False,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_merge_stub(self):
        def fake_merge_passes(input_paths, output_path):
            self.merge_calls.append((list(input_paths), str(output_path)))
            shutil.copyfile(input_paths[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "report": {"rms_between_passes": 0.0},
            }

        patcher = mock.patch.object(hdr_module, "merge_passes", fake_merge_passes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_convert_stub(self):
        def fake_convert_depth(input_path, output_path, depth_id):
            self.convert_calls.append((str(input_path), str(output_path), depth_id))
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth_id,
                "backend": "stub",
                "bits_per_sample": 16,
                "output_path": str(output_path),
                "input_unchanged": True,
            }

        patcher = mock.patch.object(
            depth_module, "convert_depth", fake_convert_depth
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers -----------------------------------------------------------

    def make_page(self, output_name="roll.tiff", dpi=(200.0, 300.0)):
        settings = Settings(path=self.tmp / "settings.json")
        page = ScanPage(settings=settings)
        page._check_scanner()
        page._output_path = str(self.tmp / output_name)
        page._canvas.set_preview(None, (600, 300), dpi)
        return page

    def add_exposure(self, page, px, **values):
        index = page._canvas.add_exposure_px(px)
        page._canvas.exposures[index].update(values)
        return index

    def run_session(self, page):
        page._scan_exposures_button.emit("clicked")
        self.assertTrue(page._exposure_session_running)
        ok = wait_until(lambda: not page._exposure_session_running, timeout=10.0)
        self.assertTrue(ok, "the stubbed exposure session never completed")

    def fake_root(self):
        return SimpleNamespace(
            on_scan_complete=mock.Mock(),
            handle_opened_files=mock.Mock(),
        )

    def attach_root(self, page, root):
        page.get_ancestor = lambda *args: root

    # -- the tests ---------------------------------------------------------

    def test_two_exposures_scan_with_their_own_settings_and_paths(self):
        self.install_scan_stub()
        self.install_merge_stub()
        self.install_convert_stub()
        page = self.make_page()
        self.add_exposure(page, (0, 0, 100, 100), brightness=5, contrast=10)
        self.add_exposure(page, (0, 150, 100, 250), brightness=-20, contrast=0)

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        # One scan_frame call per exposure, each with its own values.
        self.assertEqual(len(self.scan_calls), 2)
        first, second = self.scan_calls
        self.assertEqual(first["brightness"], 5)
        self.assertEqual(first["contrast"], 10)
        self.assertEqual(second["brightness"], -20)
        self.assertEqual(second["contrast"], 0)

        # Output naming: NN is the 1-based order among SELECTED.
        out = self.tmp
        self.assertEqual(first["path"], str(out / "roll_exposure01.tiff"))
        self.assertEqual(second["path"], str(out / "roll_exposure02.tiff"))
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertTrue((out / "roll_exposure02.tiff").is_file())

        # Per-axis mm reached the stub: 100 px at 200x300 dpi.
        self.assertAlmostEqual(first["area_mm"][2], 12.7)
        self.assertAlmostEqual(first["area_mm"][3], 100 * 25.4 / 300.0)

        # Depth 8, single pass: no merge, no conversion.
        self.assertEqual(self.merge_calls, [])
        self.assertEqual(self.convert_calls, [])

        # Several outputs -> Queue routing.
        root.handle_opened_files.assert_called_once_with(
            [str(out / "roll_exposure01.tiff"), str(out / "roll_exposure02.tiff")]
        )
        root.on_scan_complete.assert_not_called()

        status = page._status_label.get_text()
        self.assertIn("2 exposures scanned to", status)
        self.assertIn("brightness +5, contrast +10", status)
        self.assertIn("brightness -20, contrast +0", status)

    def test_single_output_routes_to_convert(self):
        self.install_scan_stub()
        page = self.make_page()
        self.add_exposure(page, (0, 0, 100, 100))
        self.add_exposure(page, (0, 150, 100, 250))
        page._canvas.exposures[0]["checked"] = False  # only exposure 2 scans

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        # One selected exposure -> NN renumbers to 01.
        self.assertEqual(len(self.scan_calls), 1)
        self.assertEqual(
            self.scan_calls[0]["path"], str(self.tmp / "roll_exposure01.tiff")
        )
        root.on_scan_complete.assert_called_once_with(
            str(self.tmp / "roll_exposure01.tiff")
        )
        root.handle_opened_files.assert_not_called()

    def test_multipass_scans_two_passes_and_merges(self):
        self.install_scan_stub()
        self.install_merge_stub()
        page = self.make_page()
        self.add_exposure(page, (0, 0, 100, 100), brightness=5, contrast=10)
        self.add_exposure(page, (0, 150, 100, 250))
        page._canvas.exposures[0]["multipass"] = -40
        page._canvas.exposures[1]["checked"] = False

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        # Two passes: the second shifted by the multipass offset.
        self.assertEqual(len(self.scan_calls), 2)
        first, second = self.scan_calls
        self.assertEqual(first["brightness"], 5)
        self.assertEqual(second["brightness"], -35)  # 5 + (-40)
        self.assertEqual(first["path"], str(self.tmp / "roll_exposure01_p1.tiff"))
        self.assertEqual(second["path"], str(self.tmp / "roll_exposure01_p2.tiff"))

        # Merged into ONE file; pass files are kept (never deleted).
        stem = self.tmp / "roll_exposure01"
        self.assertEqual(
            self.merge_calls,
            [
                (
                    [f"{stem}_p1.tiff", f"{stem}_p2.tiff"],
                    f"{stem}.tiff",
                )
            ],
        )
        for path in (f"{stem}_p1.tiff", f"{stem}_p2.tiff", f"{stem}.tiff"):
            self.assertTrue(Path(path).is_file(), f"{path} must stay on disk")
        self.assertEqual(self.convert_calls, [])  # depth 8
        self.assertIn("auto-aligned and merged", page._status_label.get_text())

    def test_multipass_plus_depth_uses_capture8_convention(self):
        self.install_scan_stub()
        self.install_merge_stub()
        self.install_convert_stub()
        page = self.make_page()
        page._depth_row.set_selected(1)  # 16-gray
        self.add_exposure(page, (0, 0, 100, 100))
        page._canvas.exposures[0]["multipass"] = -40

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        stem = self.tmp / "roll_exposure01"
        # The 8-bit MERGED file carries the _capture8 name...
        self.assertEqual(
            self.merge_calls,
            [([f"{stem}_p1.tiff", f"{stem}_p2.tiff"], f"{stem}_capture8.tiff")],
        )
        # ...and the deep file takes the exposure's final name.
        self.assertEqual(
            self.convert_calls,
            [(f"{stem}_capture8.tiff", f"{stem}.tiff", "16-gray")],
        )
        for suffix in ("_p1.tiff", "_p2.tiff", "_capture8.tiff", ".tiff"):
            self.assertTrue(Path(f"{stem}{suffix}").is_file())
        self.assertIn("capture8", page._status_label.get_text())

    def test_depth_without_multipass_scans_to_capture8_then_converts(self):
        self.install_scan_stub()
        self.install_convert_stub()
        page = self.make_page()
        page._depth_row.set_selected(1)  # 16-gray
        self.add_exposure(page, (0, 0, 100, 100))

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        stem = self.tmp / "roll_exposure01"
        # The single scan writes the 8-bit capture to _capture8.
        self.assertEqual(self.scan_calls[0]["path"], f"{stem}_capture8.tiff")
        self.assertEqual(
            self.convert_calls, [(f"{stem}_capture8.tiff", f"{stem}.tiff", "16-gray")]
        )
        self.assertTrue(Path(f"{stem}.tiff").is_file())
        root.on_scan_complete.assert_called_once_with(f"{stem}.tiff")

    def test_scan_settings_reach_the_stub_and_mm_clamps_by_source(self):
        self.install_scan_stub()
        page = self.make_page(dpi=(200.0, 300.0))
        page._res_row.set_selected(1)   # 800 dpi
        page._source_row.set_selected(1)  # Transparency Unit
        page._film_row.set_selected(0)  # Negative Film
        # The whole 600px-wide preview maps to 76.2 mm — wider than
        # the TPU's 68.58 mm, so the scan area must clamp.
        self.add_exposure(page, (0, 0, 600, 300))

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        call = self.scan_calls[0]
        self.assertEqual(call["resolution"], 800)
        self.assertEqual(call["source"], "Transparency Unit")
        self.assertEqual(call["film_type"], "Negative Film")
        self.assertAlmostEqual(call["area_mm"][2], 68.58)  # TPU_MAX_X_MM

    def test_failure_is_isolated_and_later_exposures_continue(self):
        self.install_scan_stub(fail_on_call=2)
        page = self.make_page()
        for top in (0, 100, 200):
            self.add_exposure(page, (0, top, 100, top + 80))

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        self.assertEqual(len(self.scan_calls), 3)
        out = self.tmp
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertFalse((out / "roll_exposure02.tiff").exists())
        self.assertTrue((out / "roll_exposure03.tiff").is_file())

        root.handle_opened_files.assert_called_once_with(
            [str(out / "roll_exposure01.tiff"), str(out / "roll_exposure03.tiff")]
        )
        status = page._status_label.get_text()
        self.assertIn("1 of 3 exposure(s) failed", status)
        self.assertIn("exposure 2", status)
        self.assertIn("scan exploded (stubbed)", status)

    def test_stop_flag_prevents_later_exposures(self):
        page = self.make_page()
        self.install_scan_stub(page=page, stop_after_call=1)
        for top in (0, 100, 200):
            self.add_exposure(page, (0, top, 100, top + 80))

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        # Exposure 1 finished; 2 and 3 never scanned.
        self.assertEqual(len(self.scan_calls), 1)
        out = self.tmp
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertFalse((out / "roll_exposure02.tiff").exists())
        self.assertFalse((out / "roll_exposure03.tiff").exists())

        root.on_scan_complete.assert_called_once_with(
            str(out / "roll_exposure01.tiff")
        )
        status = page._status_label.get_text()
        self.assertIn("stopped early", status)
        self.assertFalse(page._stop_button.get_sensitive())
        self.assertTrue(page._scan_exposures_button.get_sensitive())

    def test_stop_flag_between_passes_skips_the_merge(self):
        page = self.make_page()
        self.install_scan_stub(page=page, stop_after_call=1)
        self.install_merge_stub()
        self.add_exposure(page, (0, 0, 100, 100))
        page._canvas.exposures[0]["multipass"] = -40

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        # The stop landed before pass 2: no second scan, no merge.
        self.assertEqual(len(self.scan_calls), 1)
        self.assertEqual(self.merge_calls, [])
        self.assertIn("stopped early", page._status_label.get_text())

    def test_scan_with_no_selection_is_an_honest_noop(self):
        self.install_scan_stub()
        page = self.make_page()
        self.add_exposure(page, (0, 0, 100, 100))
        page._canvas.exposures[0]["checked"] = False

        page._scan_exposures_button.emit("clicked")

        self.assertEqual(self.scan_calls, [])
        self.assertFalse(page._exposure_session_running)
        self.assertIn("No exposures selected", page._status_label.get_text())

    def test_stop_button_and_escape_request_stop(self):
        page = self.make_page()
        page._exposure_session_running = True
        page.request_stop()
        self.assertTrue(page._stop_requested)
        self.assertIn("Stopping", page._status_label.get_text())

        # Escape only requests a stop while a session runs.
        from gi.repository import Gdk

        page._stop_requested = False
        page._exposure_session_running = False
        self.assertFalse(page._on_key_pressed(None, Gdk.KEY_Escape, 0, 0))
        self.assertFalse(page._stop_requested)

        page._exposure_session_running = True
        self.assertTrue(page._on_key_pressed(None, Gdk.KEY_Escape, 0, 0))
        self.assertTrue(page._stop_requested)

    def test_progress_narration_names_each_exposure(self):
        """"Scanning exposure 2 of 2…" reaches the status label."""
        observed = []
        page_holder = {}

        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append({"path": str(output_path)})
            page = page_holder["page"]
            expected = f"Scanning exposure {len(self.scan_calls)} of 2…"
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                text = page._status_label.get_text()
                if expected in text:
                    break
                time.sleep(0.005)
            observed.append(page._status_label.get_text())
            write_frame_tiff(output_path)
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "file_size": Path(output_path).stat().st_size,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        page = self.make_page()
        page_holder["page"] = page
        self.add_exposure(page, (0, 0, 100, 100))
        self.add_exposure(page, (0, 150, 100, 250))

        root = self.fake_root()
        self.attach_root(page, root)
        self.run_session(page)

        self.assertEqual(len(self.scan_calls), 2)
        for text in observed:
            self.assertIn("Scanning exposure", text)

    def test_routing_helper_covers_both_branches(self):
        page = self.make_page()
        root = self.fake_root()
        self.attach_root(page, root)

        page._route_outputs(["/somewhere/roll_exposure01.tiff"])
        root.on_scan_complete.assert_called_once_with(
            "/somewhere/roll_exposure01.tiff"
        )
        root.handle_opened_files.assert_not_called()

        root.on_scan_complete.reset_mock()
        page._route_outputs(
            ["/somewhere/roll_exposure01.tiff", "/somewhere/roll_exposure02.tiff"]
        )
        root.handle_opened_files.assert_called_once_with(
            ["/somewhere/roll_exposure01.tiff", "/somewhere/roll_exposure02.tiff"]
        )
        root.on_scan_complete.assert_not_called()

        # A page with no window ancestor routes nowhere safely.
        bare = self.make_page()
        bare.get_ancestor = lambda *args: None
        bare._route_outputs(["/x/roll_exposure01.tiff"])  # must not raise


if __name__ == "__main__":
    unittest.main()
