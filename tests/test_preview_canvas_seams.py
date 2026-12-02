"""Issue #75 — preview canvas seams: the custom tool and the tool marks.

``PreviewCanvas`` hard-codes its left-button tools to draw / pan /
pick. Issue #96 needs a brush the canvas cannot express, so issue #75
adds two generic extension seams, covered here:

1. ``CustomToolTests`` — ``TOOL_MODES`` gains ``"custom"`` and
   ``set_custom_handler`` installs the handler whose
   ``press(x, y, state)``, ``drag(x, y)`` and ``release(x, y)``
   receive PREVIEW-px points on the primary button and nothing else
   happens: no exposure editing, no pan (no exposure callbacks fire).
   Missing handler methods are skipped silently, ``on_motion`` still
   fires, and middle-drag pan plus scroll zoom keep working.

2. ``MarksTests`` — ``set_marks``/``clear_marks`` manage the
   ``{"x", "y", "r", "kind"}`` preview-px marks that draw as circle
   outlines through ``Gsk`` rounded-rect borders — never cairo (see
   the module docstring of ``studio.ui.preview_canvas``).

Gestures are driven exactly the way ``tests/test_preview_canvas.py``
drives the "pick" tool (``_on_pressed`` / ``_on_drag_update`` /
``_on_drag_end`` / ``_on_released``). GUI tests skip without a
display, the pattern of ``tests/test_edit_page.py``. No scanner and
no installed converter is ever touched, and the pre-existing
``tests/test_preview_canvas.py`` must keep passing UNCHANGED.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    python3 -m unittest tests.test_preview_canvas_seams -v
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


if GTK_AVAILABLE:
    from studio.ui.preview_canvas import (
        TOOL_CURSORS,
        TOOL_MODES,
        PreviewCanvas,
        widget_to_preview,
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


class _RecordingHandler:
    """Custom-tool handler that records every call it receives."""

    def __init__(self):
        self.calls = []

    def press(self, x, y, state):
        self.calls.append(("press", x, y, state))

    def drag(self, x, y):
        self.calls.append(("drag", x, y))

    def release(self, x, y):
        self.calls.append(("release", x, y))


class _PressOnlyHandler:
    """A handler with only ``press``: the missing methods must skip."""

    def __init__(self):
        self.calls = []

    def press(self, x, y, state):
        self.calls.append(("press", x, y, state))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CustomToolTests(_DisplayTestCase):
    """The "custom" tool mode and its handler dispatch (issue #75)."""

    def make_canvas(self, size=(600, 300), dpi=(200.0, 300.0)):
        canvas = PreviewCanvas()
        canvas.set_preview(None, size, dpi)
        return canvas

    def expected_preview(self, canvas, x, y):
        return widget_to_preview((x, y), canvas._zoom, canvas._pan)

    def test_custom_is_a_tool_mode_with_a_crosshair_cursor(self):
        self.assertIn("custom", TOOL_MODES)
        self.assertEqual(TOOL_CURSORS["custom"], "crosshair")
        canvas = self.make_canvas()
        canvas.set_tool("custom")
        self.assertEqual(canvas.get_tool(), "custom")

    def test_press_drag_release_receive_preview_px(self):
        """Press/drag/release go to the handler in preview px.

        Driven exactly like the pick tests in
        ``tests/test_preview_canvas.py``; zoom is moved off identity so
        widget px and preview px differ and the conversion is proven.
        """
        canvas = self.make_canvas()
        canvas.zoom_in()  # non-identity zoom/pan
        handler = _RecordingHandler()
        canvas.set_custom_handler(handler)
        canvas.set_tool("custom")

        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 40, 30)
        canvas._on_drag_end(None, 40, 30)
        canvas._on_released(None, 1, 50, 40)

        press = self.expected_preview(canvas, 10, 10)
        end = self.expected_preview(canvas, 50, 40)
        self.assertEqual(
            [call[0] for call in handler.calls], ["press", "drag", "release"]
        )
        self.assertAlmostEqual(handler.calls[0][1], press[0])
        self.assertAlmostEqual(handler.calls[0][2], press[1])
        self.assertEqual(handler.calls[0][3], 0)  # no modifiers
        self.assertAlmostEqual(handler.calls[1][1], end[0])
        self.assertAlmostEqual(handler.calls[1][2], end[1])
        self.assertAlmostEqual(handler.calls[2][1], end[0])
        self.assertAlmostEqual(handler.calls[2][2], end[1])
        # The points really are preview px, not widget px.
        self.assertNotAlmostEqual(handler.calls[0][1], 10)
        self.assertNotAlmostEqual(handler.calls[1][1], 50)

    def test_click_presses_and_releases_once_without_drag(self):
        canvas = self.make_canvas()
        handler = _RecordingHandler()
        canvas.set_custom_handler(handler)
        canvas.set_tool("custom")

        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_released(None, 1, 10, 10)

        point = self.expected_preview(canvas, 10, 10)
        self.assertEqual([call[0] for call in handler.calls], ["press", "release"])
        for call in (handler.calls[0], handler.calls[1]):
            self.assertAlmostEqual(call[1], point[0])
            self.assertAlmostEqual(call[2], point[1])
        # A stray release without a press delivers nothing.
        canvas._on_released(None, 1, 10, 10)
        self.assertEqual([call[0] for call in handler.calls], ["press", "release"])

    def test_custom_mode_creates_no_exposures_and_fires_no_exposure_callbacks(self):
        canvas = self.make_canvas()
        events = []
        canvas.on_exposures_changed = lambda: events.append("exposures")
        canvas.on_selection_changed = lambda: events.append("selection")
        handler = _RecordingHandler()
        canvas.set_custom_handler(handler)
        canvas.set_tool("custom")

        # A band-sized left drag: no Exposure, no callbacks at all.
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 100, 80)
        canvas._on_drag_end(None, 100, 80)
        canvas._on_released(None, 1, 110, 90)

        self.assertEqual(canvas.exposures, [])
        self.assertIsNone(canvas.get_selected_index())
        self.assertEqual(events, [])
        self.assertEqual([call[0] for call in handler.calls], ["press", "drag", "release"])

    def test_custom_press_over_an_exposure_changes_nothing(self):
        canvas = self.make_canvas()
        index = canvas.add_exposure_px((10, 10, 110, 110))
        canvas.set_selected(index)
        events = []
        canvas.on_exposures_changed = lambda: events.append("exposures")
        canvas.on_selection_changed = lambda: events.append("selection")
        canvas.set_custom_handler(_RecordingHandler())
        canvas.set_tool("custom")

        # Inside the existing exposure (draw mode would move it).
        canvas._on_pressed(None, 1, 20, 20)
        canvas._on_drag_update(None, 30, 30)
        canvas._on_drag_end(None, 30, 30)
        canvas._on_released(None, 1, 50, 50)

        self.assertEqual(len(canvas.exposures), 1)
        self.assertEqual(canvas.exposures[0]["px"], (10.0, 10.0, 110.0, 110.0))
        self.assertEqual(canvas.get_selected_index(), index)
        self.assertEqual(events, [])

    def test_double_click_does_not_zoom_in_custom_mode(self):
        canvas = self.make_canvas(size=(600, 300))
        canvas.add_exposure_px((10, 20, 110, 220))
        canvas.zoom_fit()
        zoom_before = canvas._zoom
        canvas.set_tool("custom")
        canvas._on_pressed(None, 2, 100, 100)
        canvas._on_released(None, 2, 100, 100)
        self.assertEqual(canvas._zoom, zoom_before)

    def test_custom_left_drag_never_pans(self):
        canvas = self.make_canvas(size=(600, 300))
        handler = _RecordingHandler()
        canvas.set_custom_handler(handler)
        canvas.set_tool("custom")
        start_pan = canvas._pan

        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 60, 45)
        canvas._on_drag_end(None, 60, 45)
        canvas._on_released(None, 1, 70, 55)

        self.assertEqual(canvas._pan, start_pan)
        self.assertEqual([call[0] for call in handler.calls], ["press", "drag", "release"])

    def test_missing_handler_methods_are_skipped_silently(self):
        canvas = self.make_canvas()
        handler = _PressOnlyHandler()
        canvas.set_custom_handler(handler)
        canvas.set_tool("custom")

        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 40, 30)
        canvas._on_drag_end(None, 40, 30)
        canvas._on_released(None, 1, 50, 40)

        self.assertEqual([call[0] for call in handler.calls], ["press"])

    def test_no_or_empty_handler_is_silent(self):
        canvas = self.make_canvas()
        canvas.set_tool("custom")

        # No handler at all.
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 40, 30)
        canvas._on_drag_end(None, 40, 30)
        canvas._on_released(None, 1, 50, 40)
        self.assertEqual(canvas.exposures, [])

        # A handler with none of the methods.
        canvas.set_custom_handler(object())
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_drag_update(None, 40, 30)
        canvas._on_drag_end(None, 40, 30)
        canvas._on_released(None, 1, 50, 40)

        # set_custom_handler(None) clears an installed handler.
        handler = _RecordingHandler()
        canvas.set_custom_handler(handler)
        canvas.set_custom_handler(None)
        canvas._on_pressed(None, 1, 10, 10)
        canvas._on_released(None, 1, 10, 10)
        self.assertEqual(handler.calls, [])

    def test_middle_drag_pan_and_scroll_zoom_keep_working(self):
        canvas = self.make_canvas(size=(600, 300))
        handler = _RecordingHandler()
        canvas.set_custom_handler(handler)
        canvas.set_tool("custom")

        start_pan = canvas._pan
        canvas._on_pan_begin(None, 10, 10)
        canvas._on_pan_update(None, 30, -20)
        self.assertEqual(canvas._pan, (start_pan[0] + 30, start_pan[1] - 20))

        zoom_before = canvas._zoom
        self.assertTrue(canvas._on_scroll(None, 0, -1))
        self.assertGreater(canvas._zoom, zoom_before)

        # Neither one reached the custom handler.
        self.assertEqual(handler.calls, [])

    def test_on_motion_still_fires_in_custom_mode(self):
        canvas = self.make_canvas()
        handler = _RecordingHandler()
        canvas.set_custom_handler(handler)
        canvas.set_tool("custom")
        moves = []
        canvas.on_motion = lambda x, y: moves.append((x, y))

        canvas._on_motion(None, 12, 34)

        expected = self.expected_preview(canvas, 12, 34)
        self.assertEqual(len(moves), 1)
        self.assertAlmostEqual(moves[0][0], expected[0])
        self.assertAlmostEqual(moves[0][1], expected[1])
        self.assertEqual(handler.calls, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class MarksTests(_DisplayTestCase):
    """set_marks / clear_marks storage and Gsk circle outlines (#75)."""

    MARKS = [
        {"x": 10.0, "y": 20.0, "r": 5.0, "kind": "brush"},
        {"x": 30.0, "y": 40.0, "r": 8.0, "kind": "source"},
    ]

    def make_canvas(self, size=(600, 300), dpi=(200.0, 300.0)):
        canvas = PreviewCanvas()
        canvas.set_preview(None, size, dpi)
        return canvas

    def test_marks_start_empty(self):
        self.assertEqual(PreviewCanvas().get_marks(), [])
        self.assertEqual(self.make_canvas().get_marks(), [])

    def test_set_marks_stores_and_clear_marks_clears(self):
        canvas = self.make_canvas()
        canvas.set_marks(self.MARKS)
        self.assertEqual(canvas.get_marks(), self.MARKS)
        canvas.clear_marks()
        self.assertEqual(canvas.get_marks(), [])

    def test_set_marks_replaces_wholesale(self):
        canvas = self.make_canvas()
        canvas.set_marks(self.MARKS)
        canvas.set_marks([{"x": 1.0, "y": 2.0, "r": 3.0, "kind": "brush"}])
        self.assertEqual(len(canvas.get_marks()), 1)
        self.assertEqual(canvas.get_marks()[0]["kind"], "brush")

    def test_set_marks_rejects_malformed_marks(self):
        canvas = self.make_canvas()
        for bad in (
            {"x": 1.0, "y": 2.0, "r": 3.0, "kind": "bogus"},   # unknown kind
            {"x": 1.0, "y": 2.0, "kind": "brush"},             # no "r"
            {"x": 1.0, "y": 2.0, "r": 0.0, "kind": "brush"},   # empty radius
            {"x": 1.0, "y": 2.0, "r": -3.0, "kind": "source"},  # negative
            "not a mark",                                      # not a dict
        ):
            with self.assertRaises(ValueError):
                canvas.set_marks([bad])
        # The rejected call leaves the stored marks untouched.
        self.assertEqual(canvas.get_marks(), [])

    def test_marks_render_as_gsk_circle_outlines(self):
        """do_snapshot walks the mark path: Gsk rounded-rect borders."""
        from gi.repository import Gdk

        canvas = self.make_canvas()
        rect = Gdk.Rectangle()
        rect.x, rect.y = 0, 0
        rect.width, rect.height = 500, 380
        canvas.size_allocate(rect, -1)
        canvas.set_marks(self.MARKS)
        snapshot = self.Gtk.Snapshot.new()
        canvas.do_snapshot(snapshot)  # must not raise (never cairo)
        canvas.clear_marks()
        canvas.do_snapshot(snapshot)


if __name__ == "__main__":
    unittest.main()
