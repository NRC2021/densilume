"""Clone/heal brush UI — ``studio/ui/retouch_brush.py`` (issue #96).

GUI tests (skipped without a display, like ``tests/test_edit_page.py``).
``render_proxy`` is stubbed so no test waits on rendering; the brush is
driven through its ``"custom"``-tool handler in preview px exactly as
the canvas delivers it. Every test builds its own source TIFFs and
asserts their bytes are unchanged afterwards — originals are never
modified. No scanner and no installed converter is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/96

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_retouch_brush -v
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

NO_SOURCE_TEXT = "Ctrl+click to set the clone source first"


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-retouch-brush-", dir=_SCRATCH_BASE)).resolve()


class RetouchBrushTests(unittest.TestCase):
    """The Retouch brush group on the Edit pane (skips without a display)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gdk, GLib, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Gdk = Gdk
        cls.GLib = GLib
        cls.Gtk = Gtk

    def setUp(self):
        from PIL import Image

        from studio.recipe import sidecar_path
        from studio.ui import retouch_brush
        from studio.ui.edit_page import EditPage

        self.sidecar_path = sidecar_path
        self.EditPage = EditPage
        self.tmp = make_scratch_dir()
        self.preset_dir = self.tmp / "presets"
        self.src = self.tmp / "a.tiff"
        self.src2 = self.tmp / "b.tiff"
        Image.new("RGB", (64, 48), (120, 90, 60)).save(self.src)
        Image.new("RGB", (32, 32), (10, 20, 30)).save(self.src2)
        self.bytes_before = {
            self.src: self.src.read_bytes(),
            self.src2: self.src2.read_bytes(),
        }
        patcher = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        notify_patcher = mock.patch.object(retouch_brush, "_notify")
        self.notify = notify_patcher.start()
        self.addCleanup(notify_patcher.stop)
        # A stroke or a file switch leaves a render or a load running:
        # let it land here, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = self._new_page()
        self.page.open_files([str(self.src)])
        self._wait_for_base(self.page)

    def tearDown(self):
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def _new_page(self):
        return self.EditPage(presets_dir=self.preset_dir)

    def _wait_for_base(self, page, timeout=5.0):
        """Pump the GLib context until the page's base image has loaded."""
        context = self.GLib.MainContext.default()
        deadline = time.time() + timeout
        while page.get_current_base() is None and time.time() < deadline:
            while context.pending():
                context.iteration(False)
            time.sleep(0.005)
        self.assertIsNotNone(page.get_current_base(), "base image never loaded")

    # --- widget lookup (the group lives on the canvas toolbar) -------------

    def _find(self, predicate):
        stack = [self.page._canvas_toolbar]
        while stack:
            widget = stack.pop()
            if predicate(widget):
                return widget
            child = widget.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
        raise AssertionError("widget not found in the canvas toolbar")

    def _toggle(self, label):
        return self._find(
            lambda widget: isinstance(widget, self.Gtk.ToggleButton)
            and widget.get_label() == label
        )

    def _scale(self, label):
        return self._find(
            lambda widget: isinstance(widget, self.Gtk.Scale)
            and widget.get_tooltip_text() == label
        )

    # --- driving the brush -------------------------------------------------

    def _handler(self):
        handler = self.page.canvas._custom_handler
        self.assertIsNotNone(handler, "no custom handler installed")
        return handler

    def _stroke(self, *points, state=0):
        """One press-drag-release in preview px (one stroke per call)."""
        handler = self._handler()
        handler.press(*points[0], state)
        for point in points[1:]:
            handler.drag(*point)
        handler.release(*points[-1])

    def _set_source(self, x, y):
        self._handler().press(x, y, self.Gdk.ModifierType.CONTROL_MASK)

    def _retouch_ops(self, recipe):
        return [op for op in recipe.ops if op["op"] == "retouch"]

    # --- strokes (one drag = one stroke = one undo step) --------------------

    def test_a_stroke_adds_one_stroke_and_one_undo_step(self):
        """A heal drag lands as one stroke and exactly one history step."""
        self._toggle("Heal").set_active(True)
        self._stroke((10.0, 10.0), (14.0, 12.0))
        ops = self._retouch_ops(self.page.get_current_recipe())
        self.assertEqual(len(ops), 1)
        self.assertEqual(len(ops[0]["strokes"]), 1)
        stroke = ops[0]["strokes"][0]
        self.assertEqual(stroke["mode"], "heal")
        self.assertNotIn("offset", stroke)  # heal strokes never carry one
        self.assertEqual(len(stroke["points"]), 2)
        self.assertAlmostEqual(stroke["points"][0][0], 10.0 / 64)
        self.assertAlmostEqual(stroke["points"][0][1], 10.0 / 48)
        self.assertAlmostEqual(stroke["points"][1][0], 14.0 / 64)
        self.assertAlmostEqual(stroke["points"][1][1], 12.0 / 48)
        self.assertAlmostEqual(stroke["radius"], 0.02)
        self.assertAlmostEqual(stroke["hardness"], 0.5)
        self.assertTrue(self.page.undo())
        self.assertEqual(self._retouch_ops(self.page.get_current_recipe()), [])
        self.assertFalse(self.page.undo())  # exactly one step was pushed

    def test_undo_removes_the_stroke(self):
        """undo() drops the stroke; redo() paints it back."""
        self._toggle("Heal").set_active(True)
        self._stroke((10.0, 10.0))
        self.assertEqual(
            len(self._retouch_ops(self.page.get_current_recipe())[0]["strokes"]), 1
        )
        self.assertTrue(self.page.undo())
        self.assertEqual(self._retouch_ops(self.page.get_current_recipe()), [])
        self.assertTrue(self.page.redo())
        ops = self._retouch_ops(self.page.get_current_recipe())
        self.assertEqual(ops[0]["strokes"][0]["mode"], "heal")

    def test_two_strokes_need_two_undos(self):
        """Each stroke is its own undo step, in order."""
        self._toggle("Heal").set_active(True)
        self._stroke((10.0, 10.0), (12.0, 11.0))
        self._stroke((30.0, 20.0), (33.0, 21.0))
        ops = self._retouch_ops(self.page.get_current_recipe())
        self.assertEqual(len(ops), 1)
        self.assertEqual(len(ops[0]["strokes"]), 2)
        self.assertTrue(self.page.undo())
        strokes = self._retouch_ops(self.page.get_current_recipe())[0]["strokes"]
        self.assertEqual(len(strokes), 1)
        self.assertAlmostEqual(strokes[0]["points"][0][0], 10.0 / 64)  # the FIRST stays
        self.assertTrue(self.page.undo())
        self.assertEqual(self._retouch_ops(self.page.get_current_recipe()), [])
        self.assertFalse(self.page.undo())

    def test_clone_stroke_carries_the_source_offset(self):
        """Ctrl sets the source; the stroke's offset is source - start (D2)."""
        self._toggle("Clone").set_active(True)
        self._set_source(30.0, 20.0)
        self._stroke((10.0, 10.0), (14.0, 12.0))
        self.notify.assert_not_called()
        stroke = self._retouch_ops(self.page.get_current_recipe())[0]["strokes"][0]
        self.assertEqual(stroke["mode"], "clone")
        self.assertAlmostEqual(stroke["offset"][0], (30.0 - 10.0) / 64)
        self.assertAlmostEqual(stroke["offset"][1], (20.0 - 10.0) / 48)

    def test_clone_without_a_source_notifies_and_adds_nothing(self):
        """Clone with no source: one toast, no stroke, no undo step."""
        self._toggle("Clone").set_active(True)
        self._stroke((10.0, 10.0), (14.0, 12.0))
        self.notify.assert_called_once_with(self.page, NO_SOURCE_TEXT)
        self.assertEqual(self._retouch_ops(self.page.get_current_recipe()), [])
        self.assertFalse(self.page.undo())

    def test_sliders_map_to_radius_and_hardness(self):
        """The two sliders are baked into the stroke's radius and hardness."""
        self._toggle("Heal").set_active(True)
        self._scale("Radius").set_value(0.1)
        self._scale("Hardness").set_value(0.8)
        self._stroke((10.0, 10.0), (12.0, 11.0))
        stroke = self._retouch_ops(self.page.get_current_recipe())[0]["strokes"][0]
        self.assertAlmostEqual(stroke["radius"], 0.1)
        self.assertAlmostEqual(stroke["hardness"], 0.8)

    # --- toolbar modes ----------------------------------------------------

    def test_off_restores_pan(self):
        """Off returns the canvas to pan; the brush modes own "custom"."""
        self.assertEqual(self.page.canvas.get_tool(), "pan")
        self._toggle("Clone").set_active(True)
        self.assertEqual(self.page.canvas.get_tool(), "custom")
        self.assertIsNotNone(self.page.canvas._custom_handler)
        self._toggle("Heal").set_active(True)
        self.assertEqual(self.page.canvas.get_tool(), "custom")
        self._toggle("Off").set_active(True)
        self.assertEqual(self.page.canvas.get_tool(), "pan")

    def test_brush_mark_follows_the_pointer(self):
        """A "brush" mark tracks the cursor while a brush mode is active."""
        self._toggle("Heal").set_active(True)
        self.page.canvas.on_motion(12.0, 9.0)
        marks = self.page.canvas.get_marks()
        brushes = [mark for mark in marks if mark["kind"] == "brush"]
        self.assertEqual(len(brushes), 1)
        self.assertAlmostEqual(brushes[0]["x"], 12.0)
        self.assertAlmostEqual(brushes[0]["y"], 9.0)
        self.assertAlmostEqual(brushes[0]["r"], 0.02 * 64)

    def test_file_switch_resets_the_marks(self):
        """A file switch drops the source mark and the clone source."""
        self._toggle("Clone").set_active(True)
        self._set_source(30.0, 20.0)
        self.assertTrue(
            any(mark["kind"] == "source" for mark in self.page.canvas.get_marks())
        )
        self.page.open_files([str(self.src2)])
        self.assertEqual(self.page.canvas.get_marks(), [])
        # The source is gone with them: a clone stroke is refused again.
        self._stroke((5.0, 5.0), (6.0, 6.0))
        self.notify.assert_called_once_with(self.page, NO_SOURCE_TEXT)

    # --- save + reopen (the S1 passthrough, end to end) -------------------

    def test_saved_render_reopens_with_strokes_intact(self):
        """A saved render's sidecar reopens with the strokes unchanged."""
        self._toggle("Heal").set_active(True)
        self._stroke((10.0, 10.0), (14.0, 12.0))
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertTrue(Path(result["render"]).is_file())
        self.assertTrue(self.sidecar_path(self.src).is_file())

        reopened = self._new_page()
        reopened.open_files([str(self.src)])
        ops = self._retouch_ops(reopened.get_current_recipe())
        self.assertEqual(len(ops), 1)
        self.assertEqual(len(ops[0]["strokes"]), 1)
        stroke = ops[0]["strokes"][0]
        self.assertEqual(stroke["mode"], "heal")
        self.assertNotIn("offset", stroke)
        self.assertEqual(len(stroke["points"]), 2)
        self.assertAlmostEqual(stroke["points"][0][0], 10.0 / 64)
        self.assertAlmostEqual(stroke["points"][0][1], 10.0 / 48)
        self.assertAlmostEqual(stroke["points"][1][0], 14.0 / 64)
        self.assertAlmostEqual(stroke["points"][1][1], 12.0 / 48)
        self.assertAlmostEqual(stroke["radius"], 0.02)
        self.assertAlmostEqual(stroke["hardness"], 0.5)


if __name__ == "__main__":
    unittest.main()
