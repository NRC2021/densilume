"""Issue #55 — histogram + levels widget for the preview window.

Two layers:

1. ``HistogramPureTests`` — the module-level pure helpers of
   ``studio.ui.histogram_widget``: ``histogram_to_points`` (bucket
   counts -> widget-px points) and ``clamp_levels`` (levels clamped to
   the ``studio/adjust.levels`` input contract). No display needed.

2. ``HistogramWidgetTests`` — the widget's state methods and marker
   dragging (constructed headless like the other GUI wiring tests;
   the scanner is never involved anywhere in this module), plus the
   issue #77 seams: the channel view (``set_channel``), the stacked
   layout (``set_stacked``), the per-channel levels
   (``set_channel_levels``), the active-levels rule and channel
   marker drags.

Rendering is GTK4 snapshot (never cairo — see the module docstring);
the tests exercise ``do_snapshot`` with a real ``Gtk.Snapshot`` when
the display allows.

Issue: https://github.com/NRC2021/densilume/issues/55
Issue: https://github.com/NRC2021/densilume/issues/77

Run from the repo root:

    python3 -m unittest tests.test_histogram_widget -v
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
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


if GTK_AVAILABLE:
    from studio.ui.histogram_widget import (
        CHANNEL_VIEWS,
        HISTOGRAM_HEIGHT,
        HISTOGRAM_WIDTH,
        MID_MAX,
        MID_MIN,
        HistogramWidget,
        clamp_levels,
        histogram_to_points,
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
class HistogramPureTests(unittest.TestCase):
    """Headless helpers: point scaling and levels clamping."""

    def test_histogram_to_points_scales_buckets_to_the_plot(self):
        """256 buckets -> 256 points, x spans the width, y the height."""
        counts = [0] * 256
        counts[0] = 10      # peak: bar reaches y=0
        counts[255] = 5     # half the peak: y = height / 2
        points = histogram_to_points(counts, 255.0, 100.0)
        self.assertEqual(len(points), 256)
        self.assertEqual(points[0], (0.0, 0.0))
        self.assertAlmostEqual(points[255][0], 255.0)
        self.assertAlmostEqual(points[255][1], 50.0)
        self.assertEqual(points[1], (1.0, 100.0))  # empty bucket: y=height

    def test_histogram_to_points_x_is_monotonic(self):
        counts = list(range(256))
        points = histogram_to_points(counts, 512.0, 64.0)
        xs = [x for x, _y in points]
        self.assertEqual(xs, sorted(xs))
        self.assertAlmostEqual(xs[0], 0.0)
        self.assertAlmostEqual(xs[-1], 512.0)
        # The tallest bucket sits at y=0.
        self.assertEqual(points[-1][1], 0.0)

    def test_histogram_to_points_all_zero_stays_at_the_floor(self):
        points = histogram_to_points([0] * 256, 100.0, 50.0)
        self.assertTrue(all(y == 50.0 for _x, y in points))

    def test_histogram_to_points_rejects_bad_input(self):
        with self.assertRaises(ValueError):
            histogram_to_points([], 100.0, 50.0)
        with self.assertRaises(ValueError):
            histogram_to_points([1, -1], 100.0, 50.0)
        with self.assertRaises(ValueError):
            histogram_to_points([1, float("nan")], 100.0, 50.0)
        with self.assertRaises(ValueError):
            histogram_to_points([1, 2], -1.0, 50.0)
        with self.assertRaises(ValueError):
            histogram_to_points("not counts", 100.0, 50.0)

    def test_clamp_levels_keeps_the_adjust_levels_contract(self):
        """black/white ints with black < white; mid gamma 0.1..10."""
        self.assertEqual(clamp_levels(0, 1.0, 255), (0, 1.0, 255))
        self.assertEqual(clamp_levels(-20, 2.5, 300), (0, 2.5, 255))
        black, mid, white = clamp_levels(10, 0.01, 20)
        self.assertEqual((black, white), (10, 20))
        self.assertEqual(mid, MID_MIN)
        self.assertEqual(clamp_levels(0, 50.0, 255)[1], MID_MAX)

    def test_clamp_levels_pulls_white_above_black(self):
        """black >= white resolves to white = black + 1."""
        self.assertEqual(clamp_levels(200, 1.0, 100), (200, 1.0, 201))
        self.assertEqual(clamp_levels(200, 1.0, 200), (200, 1.0, 201))
        # Edge: black clamps to 254 max so white can always sit above.
        self.assertEqual(clamp_levels(900, 1.0, -5), (254, 1.0, 255))

    def test_clamp_levels_rounds_and_rejects_non_numeric(self):
        self.assertEqual(clamp_levels(10.4, 1.0, 20.6), (10, 1.0, 21))
        with self.assertRaises(ValueError):
            clamp_levels("a", 1.0, 20)
        with self.assertRaises(ValueError):
            clamp_levels(0, float("nan"), 255)
        with self.assertRaises(ValueError):
            clamp_levels(0, 1.0, float("inf"))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class HistogramWidgetTests(_DisplayTestCase):
    """Widget state + marker dragging; constructed headless."""

    def make_widget(self, allocate=True):
        from gi.repository import Gdk

        widget = HistogramWidget()
        if allocate:
            rect = Gdk.Rectangle()
            rect.x, rect.y = 0, 0
            rect.width = HISTOGRAM_WIDTH
            rect.height = HISTOGRAM_HEIGHT
            widget.size_allocate(rect, -1)
        return widget

    def test_state_defaults(self):
        widget = self.make_widget()
        self.assertEqual(widget.get_levels(), (0, 1.0, 255))

    def test_set_source_accepts_a_pil_image_and_none(self):
        from PIL import Image

        widget = self.make_widget()
        widget.set_source(Image.new("RGB", (40, 30), (200, 10, 30)))
        self.assertIsNotNone(widget._counts)
        self.assertEqual(len(widget._counts), 3)  # red, green, blue
        self.assertEqual(len(widget._counts[0]), 256)
        widget.set_source(None)
        self.assertIsNone(widget._counts)

    def test_set_levels_clamps_and_does_not_fire_the_hook(self):
        widget = self.make_widget()
        fired = []
        widget.on_levels_changed = lambda *a: fired.append(a)
        widget.set_levels(300, 55.0, -4)
        self.assertEqual(widget.get_levels(), (254, 10.0, 255))
        self.assertEqual(fired, [])  # programmatic set: no callback

    def test_dragging_the_white_marker_fires_on_levels_changed(self):
        widget = self.make_widget()
        fired = []
        widget.on_levels_changed = lambda *a: fired.append(a)
        white_x = widget._marker_xs()["white"]
        widget._on_drag_begin(None, white_x, 10)
        widget._on_drag_update(None, -25.5, 0)  # drag left of the white point
        self.assertEqual(len(fired), 1)
        black, mid, white = fired[0]
        self.assertEqual((black, white), (0, 230))
        self.assertEqual(mid, 1.0)
        self.assertEqual(widget.get_levels(), fired[0])

    def test_dragging_the_black_marker_keeps_black_below_white(self):
        widget = self.make_widget()
        widget.set_levels(0, 1.0, 100)
        fired = []
        widget.on_levels_changed = lambda *a: fired.append(a)
        black_x = widget._marker_xs()["black"]
        widget._on_drag_begin(None, black_x, 10)
        widget._on_drag_update(None, HISTOGRAM_WIDTH, 0)  # far past white
        black, _mid, white = widget.get_levels()
        self.assertLess(black, white)
        self.assertEqual(white, 100)

    def test_dragging_the_mid_marker_maps_the_gamma(self):
        widget = self.make_widget()
        fired = []
        widget.on_levels_changed = lambda *a: fired.append(a)
        mid_x = widget._marker_xs()["mid"]  # gamma 1.0 sits at the center
        self.assertAlmostEqual(mid_x, HISTOGRAM_WIDTH / 2.0)
        widget._on_drag_begin(None, mid_x, 10)
        widget._on_drag_update(None, -HISTOGRAM_WIDTH / 2.0, 0)  # to x=0
        self.assertEqual(fired[-1][1], MID_MAX)  # left edge = brightest gamma
        widget._on_drag_update(None, HISTOGRAM_WIDTH, 0)  # to x=width
        self.assertEqual(fired[-1][1], MID_MIN)

    def test_drag_outside_a_marker_does_nothing(self):
        widget = self.make_widget()
        fired = []
        widget.on_levels_changed = lambda *a: fired.append(a)
        widget._on_drag_begin(None, HISTOGRAM_WIDTH / 2.0 + 60, 10)
        widget._on_drag_update(None, 20, 0)
        self.assertEqual(fired, [])
        self.assertEqual(widget.get_levels(), (0, 1.0, 255))

    def test_do_snapshot_renders_without_cairo(self):
        from gi.repository import Gtk
        from PIL import Image

        widget = self.make_widget()
        widget.set_source(Image.new("RGB", (40, 30), (200, 10, 30)))
        snapshot = Gtk.Snapshot.new()
        widget.do_snapshot(snapshot)  # must not raise (never cairo)
        widget.set_source(None)
        snapshot = Gtk.Snapshot.new()
        widget.do_snapshot(snapshot)

    # --- issue #77: channel view, stacked layout, channel levels ----------

    def test_set_channel_selects_a_view_and_validates(self):
        from PIL import Image

        widget = self.make_widget()
        self.assertEqual(widget.get_channel(), "rgb")  # the v1 overlay
        self.assertEqual(
            CHANNEL_VIEWS, ("rgb", "red", "green", "blue", "luma")
        )
        for view in CHANNEL_VIEWS:
            widget.set_channel(view)
            self.assertEqual(widget.get_channel(), view)
        for bad in ("nope", "RGB", "", None, 3, ["red"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                widget.set_channel(bad)
        # The view never changes the stored levels or counts.
        widget.set_levels(10, 1.4, 240)
        widget.set_source(Image.new("RGB", (8, 8), (5, 6, 7)))
        widget.set_channel("luma")
        self.assertEqual(widget.get_levels(), (10, 1.4, 240))

    def test_set_stacked_requires_a_bool(self):
        widget = self.make_widget()
        self.assertFalse(widget.get_stacked())  # the overlay default
        widget.set_stacked(True)
        self.assertTrue(widget.get_stacked())
        widget.set_stacked(False)
        self.assertFalse(widget.get_stacked())
        for bad in (1, 0, "yes", None, []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                widget.set_stacked(bad)

    def test_set_channel_levels_roundtrips_and_validates(self):
        widget = self.make_widget()
        self.assertEqual(
            widget.get_channel_levels(),
            {"red": None, "green": None, "blue": None},
        )
        widget.set_channel_levels(
            {"red": (10, 1.4, 240), "green": (0, 0.5, 255)}
        )
        levels = widget.get_channel_levels()
        self.assertEqual(levels["red"], (10, 1.4, 240))
        self.assertEqual(levels["green"], (0, 0.5, 255))
        self.assertIsNone(levels["blue"])  # a missing key clears that channel
        # The getter is a copy: mutating it never touches the widget.
        levels["red"] = (99, 9.0, 100)
        self.assertEqual(widget.get_channel_levels()["red"], (10, 1.4, 240))
        # Clamping follows set_levels' contract.
        widget.set_channel_levels({"blue": (500, 0.0, -10)})
        black, mid, white = widget.get_channel_levels()["blue"]
        self.assertEqual((black, white), (254, 255))
        self.assertEqual(mid, MID_MIN)
        # None clears every channel again.
        widget.set_channel_levels(None)
        self.assertEqual(
            widget.get_channel_levels(),
            {"red": None, "green": None, "blue": None},
        )
        # Malformed input raises ValueError.
        for bad in (
            "red",
            5,
            {"purple": (0, 1.0, 255)},
            {"red": (0, 1.0)},
            {"red": [0, 1.0, 255, 1]},
            {"red": "0..255"},
            {"red": object()},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                widget.set_channel_levels(bad)

    def test_active_levels_follow_the_selected_channel(self):
        widget = self.make_widget()
        widget.set_levels(10, 1.4, 240)
        # rgb and luma always show the master values.
        self.assertEqual(widget.get_active_levels(), (10, 1.4, 240))
        widget.set_channel("luma")
        self.assertEqual(widget.get_active_levels(), (10, 1.4, 240))
        # A channel with its own triple shows those...
        widget.set_channel_levels({"red": (40, 1.0, 210)})
        widget.set_channel("red")
        self.assertEqual(widget.get_active_levels(), (40, 1.0, 210))
        # ... and a channel without one follows the master.
        widget.set_channel("green")
        self.assertEqual(widget.get_active_levels(), (10, 1.4, 240))
        widget.set_channel("rgb")
        self.assertEqual(widget.get_active_levels(), (10, 1.4, 240))

    def test_drag_with_a_channel_selected_edits_that_channel(self):
        widget = self.make_widget()
        widget.set_levels(0, 1.0, 255)
        fired = []
        widget.on_levels_changed = lambda *a: fired.append(a)
        widget.set_channel("red")
        white_x = widget._marker_xs()["white"]
        widget._on_drag_begin(None, white_x, 10)
        widget._on_drag_update(None, -25.5, 0)  # white 255 -> 230
        # The override materialises on the RED channel only...
        red = widget.get_channel_levels()["red"]
        self.assertEqual(red, (0, 1.0, 230))
        self.assertIsNone(widget.get_channel_levels()["green"])
        # ... the master stays untouched, and the hook fired with the
        # channel's values (three arguments — the pinned shape).
        self.assertEqual(widget.get_levels(), (0, 1.0, 255))
        self.assertEqual(fired, [(0, 1.0, 230)])
        # Switching to another view moves the markers back to master.
        widget.set_channel("green")
        self.assertEqual(widget.get_active_levels(), (0, 1.0, 255))

    def test_drag_in_rgb_view_leaves_channel_levels_alone(self):
        widget = self.make_widget()
        widget.set_levels(0, 1.0, 255)
        widget.set_channel_levels({"red": (10, 1.0, 200)})
        fired = []
        widget.on_levels_changed = lambda *a: fired.append(a)
        self.assertEqual(widget.get_channel(), "rgb")
        white_x = widget._marker_xs()["white"]
        widget._on_drag_begin(None, white_x, 10)
        widget._on_drag_update(None, -25.5, 0)
        self.assertEqual(widget.get_levels(), (0, 1.0, 230))  # master moved
        self.assertEqual(
            widget.get_channel_levels()["red"], (10, 1.0, 200)
        )  # untouched
        self.assertEqual(fired, [(0, 1.0, 230)])

    def test_set_levels_keeps_master_under_a_channel_view(self):
        widget = self.make_widget()
        widget.set_channel("red")
        widget.set_channel_levels({"red": (40, 1.0, 210)})
        widget.set_levels(5, 2.0, 250)
        self.assertEqual(widget.get_levels(), (5, 2.0, 250))
        self.assertEqual(
            widget.get_channel_levels()["red"], (40, 1.0, 210)
        )

    def test_set_source_stores_the_luma_counts(self):
        from PIL import Image

        widget = self.make_widget()
        widget.set_source(Image.new("RGB", (40, 30), (200, 10, 30)))
        self.assertEqual(len(widget._luma), 256)
        self.assertEqual(sum(widget._luma), 40 * 30)  # every pixel counted
        widget.set_source(None)
        self.assertIsNone(widget._luma)

    def test_do_snapshot_renders_every_view(self):
        from gi.repository import Gtk
        from PIL import Image

        widget = self.make_widget()
        widget.set_source(Image.new("RGB", (40, 30), (200, 10, 30)))
        for view in CHANNEL_VIEWS:
            for stacked in (False, True):
                with self.subTest(view=view, stacked=stacked):
                    widget.set_channel(view)
                    widget.set_stacked(stacked)
                    snapshot = Gtk.Snapshot.new()
                    widget.do_snapshot(snapshot)  # must not raise
        # Markers on explicit channel levels, then an empty plot.
        widget.set_channel("red")
        widget.set_channel_levels({"red": (10, 1.4, 240)})
        snapshot = Gtk.Snapshot.new()
        widget.do_snapshot(snapshot)
        widget.set_source(None)
        for view in CHANNEL_VIEWS:
            widget.set_channel(view)
            snapshot = Gtk.Snapshot.new()
            widget.do_snapshot(snapshot)  # never raises


if __name__ == "__main__":
    unittest.main()
