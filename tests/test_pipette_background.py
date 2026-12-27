"""A pipette pick in the Edit pane no longer freezes the window (issue #298).

A neutral, black-point or white-point pick in the Edit pane samples the
full-size file rendered up to the picked step. With Smart Heal on that
render took seconds (River measured 7 s on a 3600x5400 scan) and ran on
the window thread, so the window froze. The render now runs on a worker
thread and the result is applied on the window thread when it is ready.

Every click here goes through the canvas the way GTK delivers it
(``gtk_click``: pressed, drag-end, released), never through the
sampling helper. The tests prove:

- with Smart Heal on, no Smart Heal pass and no pipette render runs on
  the window thread, for a pick of every kind and for a marker drag;
- the picked values equal today's (``pipettes.sample_for`` on the
  file and the settings as they were at the click);
- the click returns while the sample is still being read, and the
  status line says so;
- a pick whose file or earlier settings changed meanwhile is never
  applied, while a change to a later step keeps it;
- a second click while a pick is being read is ignored, its pipette
  keeps waiting, and the next click after it picks as before;
- a render error on the worker is reported and frees the pipette, and
  a fourth point that arrived meanwhile (an undo) is reported, never
  left as "Reading the picked spot…";
- the next pick for the same step, with the steps before it unchanged,
  reuses the render and is applied at once.

The freeze itself was Pillow holding Python's global lock through one
long median-filter call; ``tests.test_adjust.MedianInStripsTests``
proves the filter now runs in short row strips with the same bytes.

``render_proxy`` is stubbed so the live preview never waits on
rendering. GUI tests skip without a display. Originals are never
modified, and no scanner or installed converter is touched.

Issue: https://github.com/NRC2021/densilume/issues/298

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_pipette_background -v
"""

import shutil
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import adjust, pipettes  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from tests.test_neutral_points import (  # noqa: E402
    GTK_AVAILABLE,
    PATCH,
    _DisplayTestCase,
    cast_patches,
    gtk_click,
    make_scratch_dir,
)

#: Smart Heal on: the expensive step in front of every pipette.
HEAL = {"op": "defect_repair", "v": 1, "sensitivity": 80}


def dusty_patches():
    """The four cast patches with a dark corner and a white speck on each.

    Smart Heal removes the specks (and evens out the corner), so a
    sample of the healed image differs from one of the raw file: a pick
    that skipped the heal would read different values.
    """
    image = cast_patches()
    image.paste((20, 30, 40), (0, 0, 4, 4))
    for index in range(4):
        x = index * PATCH + PATCH // 2
        image.putpixel((x, PATCH // 2), (255, 255, 255))
        image.putpixel((x + 1, PATCH // 2), (255, 255, 255))
    return image


def on_window_thread():
    return threading.current_thread() is threading.main_thread()


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class EditPanePickOffTheWindowThreadTests(_DisplayTestCase):
    def setUp(self):
        from studio.ui.edit_page import EditPage

        self.tmp = make_scratch_dir()
        self.src = self.tmp / "dusty.tiff"
        dusty_patches().save(self.src)
        self.before = self.src.read_bytes()
        self.patches = [
            mock.patch("studio.render.render_proxy", side_effect=lambda image, recipe: image)
        ]
        # Spies: on which thread every Smart Heal pass and every pipette
        # render runs (True = the window thread).
        self.heal_threads = []
        self.render_threads = []
        real_heal = adjust.smart_heal
        real_render = pipettes.render

        def heal_spy(*args, **kwargs):
            self.heal_threads.append(on_window_thread())
            return real_heal(*args, **kwargs)

        def render_spy(*args, **kwargs):
            self.render_threads.append(on_window_thread())
            return real_render(*args, **kwargs)

        self.patches.append(mock.patch("studio.adjust.smart_heal", side_effect=heal_spy))
        self.patches.append(mock.patch("studio.pipettes.render", side_effect=render_spy))
        for patch in self.patches:
            patch.start()
        self.page = EditPage(presets_dir=self.tmp / "presets")
        self.load(self.src)
        self.panel = self.page._panel
        self.canvas = self.page._canvas
        self.controller = self.page._pipettes
        self.page.commit_recipe(Recipe(ops=[dict(HEAL)]))
        self.page._flush_pending_edit()
        self.changes = []
        self.panel.connect("changed", lambda _p: self.changes.append(1))
        self.heal_threads.clear()
        self.render_threads.clear()

    def tearDown(self):
        self.wait_for_picks()
        self.page._flush_pending_edit()
        self.page._live.cancel()
        self.page._load_generation += 1
        for patch in reversed(self.patches):
            patch.stop()
        self.assertEqual(self.src.read_bytes(), self.before, "the original was modified")
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- helpers ----------------------------------------------------------

    def load(self, path):
        """Open ``path`` and land its picture now, as the loader would."""
        self.page.open_files([str(path)])
        with Image.open(path) as handle:
            base = handle.convert("RGB")
        self.page._on_load_done(
            self.page._load_generation, str(path), base, (300.0, 300.0), None, False
        )
        # The real loader thread open_files started lands later with the
        # same generation and would swap in a second copy of the picture.
        self.page._load_generation += 1

    def wait_for_picks(self, timeout=20.0):
        """Run the main loop until no pick is being read, then drain it."""
        from gi.repository import GLib

        context = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while getattr(self.controller, "busy", False):
            if time.monotonic() > deadline:
                self.fail("the pick never finished")
            context.iteration(False)
            time.sleep(0.002)
        while context.pending():
            context.iteration(False)

    def centre_px(self, index):
        return (index * PATCH + PATCH / 2, PATCH / 2)

    def recipe(self):
        return self.page.get_current_recipe()

    def op(self, op_id, recipe=None):
        recipe = recipe if recipe is not None else self.recipe()
        return next((op for op in recipe.ops if op["op"] == op_id), None)

    def todays_sample(self, kind, px, py):
        """What the pick read before #298, for the settings at the click."""
        base = self.page.get_current_base()
        fx, fy = px / base.size[0], py / base.size[1]
        return pipettes.sample_for(base, self.recipe(), kind, fx, fy)

    def arm(self, kind):
        if kind == "neutral":
            self.panel.tools["neutral"].add_point_button.set_active(True)
        else:
            getattr(self.panel.tools["levels"], f"{kind}_pipette").set_active(True)
        self.assertEqual(self.controller.armed, kind)

    def gate_sampling(self):
        """Hold every worker-thread op render until the returned event is set."""
        gate = threading.Event()
        real = pipettes.op_input

        def gated(*args, **kwargs):
            if not on_window_thread():
                self.assertTrue(gate.wait(20.0), "the gate was never opened")
            return real(*args, **kwargs)

        patch = mock.patch("studio.pipettes.op_input", side_effect=gated)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(gate.set)  # never leave a worker waiting
        return gate

    # --- the window thread never renders ----------------------------------

    def test_a_pick_with_smart_heal_on_renders_off_the_window_thread(self):
        """No pick kind runs Smart Heal (or any pipette render) on the window thread.

        Before the fix the click itself rendered the file through Smart
        Heal on the window thread, so the window froze until it ended.
        """
        for kind, spot in (
            ("neutral", self.centre_px(1)),
            ("black", (1.0, 1.0)),
            ("white", self.centre_px(3)),
        ):
            with self.subTest(kind=kind):
                changes = len(self.changes)
                self.arm(kind)
                gtk_click(self.canvas, *spot)
                self.assertNotIn(True, self.heal_threads, "Smart Heal ran on the window thread")
                self.assertNotIn(True, self.render_threads, "a pipette render ran on the window thread")
                self.wait_for_picks()
                self.assertEqual(len(self.changes), changes + 1)
        self.assertIn(False, self.heal_threads, "Smart Heal never ran for the picks")
        self.assertEqual(len(self.canvas.get_pins()), 1)
        levels = self.op("levels")
        self.assertIsNotNone(levels["r"])

    def test_dragging_a_marker_with_smart_heal_on_renders_off_the_window_thread(self):
        """A marker drag re-samples its point off the window thread too."""
        self.arm("neutral")
        gtk_click(self.canvas, *self.centre_px(0))
        self.wait_for_picks()
        # A black pick in between leaves the pipette holding the render
        # in front of Levels, so the drag needs a new Smart Heal pass.
        self.arm("black")
        gtk_click(self.canvas, 1.0, 1.0)
        self.wait_for_picks()
        expected = self.todays_sample("neutral", *self.centre_px(2))
        self.heal_threads.clear()
        self.render_threads.clear()
        changes = len(self.changes)

        from studio.ui.preview_canvas import preview_to_widget

        pin = self.canvas.get_pins()[0]
        wx, wy = preview_to_widget((pin["x"], pin["y"]), self.canvas._zoom, self.canvas._pan)
        delta = 2 * PATCH * self.canvas._zoom
        self.canvas._on_pressed(None, 1, wx, wy)
        self.canvas._on_drag_update(None, delta, 0)
        self.canvas._on_drag_end(None, delta, 0)
        self.canvas._on_released(None, 1, wx + delta, wy)
        self.assertNotIn(True, self.heal_threads, "Smart Heal ran on the window thread")
        self.assertNotIn(True, self.render_threads, "a pipette render ran on the window thread")
        self.wait_for_picks()
        self.assertIn(False, self.heal_threads)
        self.assertEqual(len(self.changes), changes + 1)
        moved = self.op("neutral")["points"][0]
        self.assertAlmostEqual(moved["x"], self.centre_px(2)[0] / (4 * PATCH))
        self.assertEqual(moved["rgb"], expected)
        pin = self.canvas.get_pins()[0]
        self.assertAlmostEqual(pin["x"], self.centre_px(2)[0])

    # --- the values are today's -------------------------------------------

    def test_picked_values_equal_todays(self):
        """Each kind reads what the pick read before #298, Smart Heal included."""
        base = self.page.get_current_base()
        black_spot, white_spot, grey_spot = (1.0, 1.0), self.centre_px(3), self.centre_px(1)
        raw = pipettes.sample_mean(base, white_spot[0] / base.size[0], 0.5)

        expected_black = self.todays_sample("black", *black_spot)
        self.arm("black")
        gtk_click(self.canvas, *black_spot)
        self.wait_for_picks()
        expected_white = self.todays_sample("white", *white_spot)
        self.assertNotEqual(expected_white, raw, "the fixture must show the heal")
        self.arm("white")
        gtk_click(self.canvas, *white_spot)
        self.wait_for_picks()
        levels = self.op("levels")
        for channel, key in enumerate("rgb"):
            self.assertEqual(
                levels[key][::2],
                [round(expected_black[channel]), round(expected_white[channel])],
            )

        expected_grey = self.todays_sample("neutral", *grey_spot)
        self.arm("neutral")
        gtk_click(self.canvas, *grey_spot)
        self.wait_for_picks()
        point = self.op("neutral")["points"][0]
        self.assertEqual(point["rgb"], expected_grey)
        self.assertEqual(self.op("neutral")["gains"], pipettes.points_gains([point]))
        self.assertEqual(len(self.changes), 3)  # one per pick, as before

    # --- responsive, never stale ------------------------------------------

    def test_the_click_returns_while_the_sample_is_read(self):
        from studio.ui import pipette_controller

        gate = self.gate_sampling()
        self.arm("neutral")
        gtk_click(self.canvas, *self.centre_px(1))
        # Back on the window thread with the worker still held: the
        # window is free and nothing has been applied yet.
        self.assertTrue(self.controller.busy)
        self.assertIsNone(self.op("neutral"))
        self.assertEqual(self.page._status_label.get_text(), pipette_controller.SAMPLING_TEXT)
        self.assertEqual(self.canvas.get_tool(), "pan")  # one-shot, as before
        gate.set()
        self.wait_for_picks()
        self.assertFalse(self.controller.busy)
        self.assertEqual(len(self.op("neutral")["points"]), 1)

    def test_a_pick_is_dropped_when_an_earlier_setting_changes_meanwhile(self):
        from studio.ui import pipette_controller

        gate = self.gate_sampling()
        self.arm("neutral")
        gtk_click(self.canvas, *self.centre_px(1))
        # Smart Heal comes before the white balance: the sample being
        # read no longer matches what the step will see.
        self.page.commit_recipe(Recipe(ops=[dict(HEAL, sensitivity=20)]))
        gate.set()
        self.wait_for_picks()
        self.assertIsNone(self.op("neutral"))
        self.assertEqual(self.canvas.get_pins(), [])
        self.assertEqual(self.page._status_label.get_text(), pipette_controller.STALE_TEXT)
        # The next pick reads the new settings.
        self.arm("neutral")
        expected = self.todays_sample("neutral", *self.centre_px(1))
        gtk_click(self.canvas, *self.centre_px(1))
        self.wait_for_picks()
        self.assertEqual(self.op("neutral")["points"][0]["rgb"], expected)

    def test_a_pick_is_dropped_when_the_file_changes_meanwhile(self):
        from studio.ui import pipette_controller

        other = self.tmp / "other.tiff"
        Image.new("RGB", (80, 20), (90, 120, 150)).save(other)
        gate = self.gate_sampling()
        self.arm("white")
        gtk_click(self.canvas, *self.centre_px(3))
        self.load(other)
        self.page.commit_recipe(Recipe(ops=[dict(HEAL)]))  # same settings, other file
        gate.set()
        self.wait_for_picks()
        self.assertEqual(self.page.get_current_path(), str(other))
        self.assertIsNone(self.op("levels"))
        self.assertEqual(self.page._status_label.get_text(), pipette_controller.STALE_TEXT)
        self.page._select_path(str(self.src))
        self.assertIsNone(self.op("levels"))

    def test_a_change_to_a_later_step_keeps_the_pick(self):
        """Only the steps before the picked one decide what it reads."""
        gate = self.gate_sampling()
        expected = self.todays_sample("neutral", *self.centre_px(1))
        self.arm("neutral")
        gtk_click(self.canvas, *self.centre_px(1))
        self.page.commit_recipe(
            Recipe(ops=[dict(HEAL), {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}])
        )
        gate.set()
        self.wait_for_picks()
        self.assertEqual(self.op("neutral")["points"][0]["rgb"], expected)
        self.assertEqual(self.op("levels")["black"], 10)

    def test_a_render_error_on_the_worker_is_reported_and_frees_the_pipette(self):
        from studio.ui import pipette_controller

        def broken(*_args, **_kwargs):
            raise ValueError("render broke")

        with mock.patch("studio.pipettes.op_input", side_effect=broken):
            self.arm("black")
            gtk_click(self.canvas, 1.0, 1.0)
            self.wait_for_picks()
        self.assertFalse(self.controller.busy)
        self.assertIsNone(self.op("levels"))
        self.assertEqual(
            self.page._status_label.get_text(),
            pipette_controller.PICK_FAILED_TEXT.format(message="render broke"),
        )
        self.arm("black")  # the next pick works
        gtk_click(self.canvas, 1.0, 1.0)
        self.wait_for_picks()
        self.assertIsNotNone(self.op("levels"))

    def test_a_fourth_point_added_while_reading_is_reported(self):
        """An undo can bring back four points while a pick is read: say so."""
        from studio.ui import pipette_controller
        from studio.ui.tools.neutral_tool import ADD_POINT_FULL_TOOLTIP

        points = [
            {"x": 0.1 + 0.2 * index, "y": 0.5, "rgb": [60.0 + index, 50.0, 40.0]}
            for index in range(4)
        ]
        neutral = {"op": "neutral", "v": 1, "gains": pipettes.points_gains(points[:3]),
                   "points": points[:3]}
        self.page.commit_recipe(Recipe(ops=[dict(HEAL), neutral]))
        gate = self.gate_sampling()
        self.arm("neutral")
        gtk_click(self.canvas, *self.centre_px(1))
        full = dict(neutral, gains=pipettes.points_gains(points), points=points)
        self.page.commit_recipe(Recipe(ops=[dict(HEAL), full]))
        gate.set()
        self.wait_for_picks()
        self.assertEqual(len(self.op("neutral")["points"]), 4)
        self.assertEqual(
            self.page._status_label.get_text(),
            pipette_controller.PICK_FAILED_TEXT.format(message=ADD_POINT_FULL_TOOLTIP),
        )

    def test_a_second_click_while_reading_is_ignored_and_keeps_waiting(self):
        from studio.ui import pipette_controller

        gate = self.gate_sampling()
        self.arm("neutral")
        gtk_click(self.canvas, *self.centre_px(1))
        self.arm("black")
        gtk_click(self.canvas, 1.0, 1.0)
        self.assertEqual(self.page._status_label.get_text(), pipette_controller.BUSY_TEXT)
        self.assertEqual(self.controller.armed, "black")  # still waiting
        self.assertEqual(self.canvas.get_tool(), "pick")
        self.assertIsNone(self.op("levels"))
        gate.set()
        self.wait_for_picks()
        self.assertEqual(len(self.op("neutral")["points"]), 1)
        self.assertIsNone(self.op("levels"))
        self.assertEqual(self.controller.armed, "black")
        # The click after it picks, reading the white balance just set,
        # exactly as two clicks in a row did before #298.
        expected = self.todays_sample("black", 1.0, 1.0)
        gtk_click(self.canvas, 1.0, 1.0)
        self.wait_for_picks()
        self.assertEqual(
            [self.op("levels")[key][0] for key in "rgb"], [round(v) for v in expected]
        )
        self.assertEqual(len(self.changes), 2)
        self.assertIsNone(self.controller.armed)

    def test_the_next_pick_for_the_same_step_reuses_the_render_at_once(self):
        """A white pick after a black one reuses its render: no wait, no new Smart Heal.

        The manual says so (#337 review): the next pick for the same
        step, with the steps before it unchanged, is read at once.
        """
        self.arm("black")
        gtk_click(self.canvas, 1.0, 1.0)
        self.wait_for_picks()
        expected = self.todays_sample("white", *self.centre_px(3))
        self.heal_threads.clear()
        self.render_threads.clear()
        changes = len(self.changes)
        self.arm("white")
        gtk_click(self.canvas, *self.centre_px(3))
        # Applied before the click returns, with nothing rendered.
        self.assertFalse(self.controller.busy)
        self.assertEqual(len(self.changes), changes + 1)
        self.assertEqual(self.heal_threads, [])
        self.assertEqual(self.render_threads, [])
        self.assertEqual(
            [self.op("levels")[key][2] for key in "rgb"], [round(v) for v in expected]
        )


if __name__ == "__main__":
    unittest.main()
