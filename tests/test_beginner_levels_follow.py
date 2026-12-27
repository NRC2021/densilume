"""Issue #378: in Beginner, the Levels rows and markers change the picture
after Auto tone or a pick.

``Auto tone`` (default ``Grey world``) and ``Pick Black Point`` /
``Pick White Point`` write per-channel ``r``/``g``/``b`` levels, and a
channel's own levels replace the master values for that channel
(``studio/ops/levels.py``). Beginner shows only the master
``Black point`` / ``Mid gamma`` / ``White point`` rows and the histogram
markers, so those used to change nothing. River's choice (option A,
2026-12-24): in Beginner, a master edit (a row or a marker) also moves
each channel's own levels by the same amount. Black and white points
shift by the same number of levels and mid gamma scales by the same
factor, clamped like any levels triple. Expert does not change.

Acceptance (the issue's ``## Tests``):

1. After ``Auto tone``, raising ``Black point`` changes the render:
   ``test_black_point_after_auto_tone_changes_the_picture``.
2. The same after a ``Pick Black Point`` pick, for ``Mid gamma`` and
   for a histogram marker drag:
   ``test_mid_gamma_after_a_black_pick_changes_the_picture``,
   ``test_marker_drag_after_a_black_pick_changes_the_picture`` and
   ``test_marker_drag_after_auto_tone_changes_the_picture``.
3. Expert behaviour is unchanged:
   ``test_the_same_master_edit_moves_the_channels_in_beginner_only``,
   plus the existing ``tests/test_levels_v2.py`` and
   ``tests/test_expert_mode.py``.

GUI tests skip without a display. Nothing touches the scanner or an
installed tool.

Issue: https://github.com/NRC2021/densilume/issues/378

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_beginner_levels_follow -v
"""

import hashlib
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
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    from gi.repository import Gtk

    from studio import ops
    from studio.render import render
    from studio.ui.adjust_panel import AdjustmentPanel
    from tests.test_auto import (
        CASTS,
        _post_inline,
        _run_inline,
        neutral_scene,
        with_cast,
    )

CHANNELS = ("r", "g", "b")
BYTE_IDENTICAL = "the render is byte-identical: the edit changed nothing"


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class BeginnerLevelsFollowTests(unittest.TestCase):
    """A Beginner master edit moves every channel's own levels along."""

    @classmethod
    def setUpClass(cls):
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI tests: {exc}")
        # A colour cast that differs per channel, so Auto tone writes
        # per-channel levels (tests/test_auto.py's "mixed" cast).
        cls.source = with_cast(neutral_scene(), CASTS["mixed"])

    # --- helpers -------------------------------------------------------------

    def make_panel(self, mode="beginner"):
        panel = AdjustmentPanel(
            auto_start_worker=_run_inline, auto_post_to_main=_post_inline
        )
        panel.set_source_image(self.source)
        panel.set_mode(mode, persist=False)
        self.changes = []
        panel.connect("changed", lambda _panel: self.changes.append(1))
        return panel

    def auto_tone(self, panel):
        """Run Auto tone; return the levels op it wrote (with overrides)."""
        self.assertTrue(panel.apply_auto_tone())
        op = panel.tools["levels"].get_op()
        self.assertTrue(
            any(op.get(key) is not None for key in CHANNELS),
            f"the fixture must give per-channel levels, got {op}",
        )
        self.changes.clear()
        return op

    def black_pick(self, panel):
        """A Pick Black Point click; return the levels op it wrote."""
        levels = panel.tools["levels"]
        levels.apply_pick("black", (30, 20, 25))
        op = levels.get_op()
        self.assertEqual([op[key][0] for key in CHANNELS], [30, 20, 25])
        self.changes.clear()
        return op

    def rendered(self, panel):
        """SHA-256 of the panel's full render (a short failure message)."""
        image = render(self.source, panel.get_recipe())[0]
        return hashlib.sha256(image.tobytes()).hexdigest()

    def press(self, panel, marker):
        """Press on ``marker`` as a real drag does; return ``move(levels)``.

        ``move`` is one drag update, ``levels`` away from the press point
        (one level is 1/255 of the widget width), as GTK reports them.
        """
        histogram = panel.tools["levels"].histogram
        width = max(histogram.get_width(), 255)
        start = histogram._marker_xs()[marker]
        histogram._on_drag_begin(None, start, 10.0)
        self.assertEqual(histogram._drag_marker, marker)

        def move(offset):
            histogram._on_drag_update(None, offset / 255.0 * width, 0.0)

        return move

    def drag(self, panel, marker, *offsets):
        """One marker drag through each of ``offsets`` (see :meth:`press`)."""
        move = self.press(panel, marker)
        for offset in offsets:
            move(offset)

    def assert_valid(self, op):
        ops.validate_op(op)
        for key in CHANNELS:
            if op.get(key) is not None:
                black, mid, white = op[key]
                self.assertTrue(0 <= black < white <= 255, f"{key}: {op[key]}")
                self.assertTrue(0.1 <= mid <= 10.0, f"{key}: {op[key]}")

    # --- acceptance 1 --------------------------------------------------------

    def test_black_point_after_auto_tone_changes_the_picture(self):
        panel = self.make_panel()
        levels = panel.tools["levels"]
        before_op = self.auto_tone(panel)
        before = self.rendered(panel)

        levels.black_row.set_value(before_op["black"] + 40)

        self.assertEqual(self.changes, [1])          # one edit, one undo step
        self.assertNotEqual(self.rendered(panel), before, BYTE_IDENTICAL)
        op = levels.get_op()
        self.assertEqual(op["black"], before_op["black"] + 40)
        for key in CHANNELS:
            with self.subTest(channel=key):
                old = before_op.get(key)
                if old is None:
                    self.assertIsNone(op.get(key))   # still follows the master
                    continue
                self.assertEqual(op[key], [old[0] + 40, old[1], old[2]])
        self.assert_valid(op)

    # --- acceptance 2 --------------------------------------------------------

    def test_mid_gamma_after_a_black_pick_changes_the_picture(self):
        panel = self.make_panel()
        levels = panel.tools["levels"]
        before_op = self.black_pick(panel)
        before = self.rendered(panel)

        levels.mid_row.set_value(2.0)                # master gamma 1.0 -> 2.0

        self.assertEqual(self.changes, [1])
        self.assertNotEqual(self.rendered(panel), before, BYTE_IDENTICAL)
        op = levels.get_op()
        for key in CHANNELS:
            with self.subTest(channel=key):
                black, mid, white = op[key]
                self.assertEqual((black, white), (before_op[key][0], before_op[key][2]))
                self.assertAlmostEqual(mid, before_op[key][1] * 2.0)
        self.assert_valid(op)

    def test_mid_gamma_after_auto_tone_scales_each_channel_by_the_same_factor(self):
        panel = self.make_panel()
        levels = panel.tools["levels"]
        before_op = self.auto_tone(panel)
        before = self.rendered(panel)

        levels.mid_row.set_value(round(before_op["mid"] * 1.5, 2))
        factor = levels.get_op()["mid"] / before_op["mid"]

        self.assertEqual(self.changes, [1])
        self.assertNotEqual(self.rendered(panel), before, BYTE_IDENTICAL)
        op = levels.get_op()
        for key in CHANNELS:
            if before_op.get(key) is not None:
                with self.subTest(channel=key):
                    self.assertAlmostEqual(op[key][1], before_op[key][1] * factor)
                    self.assertEqual(op[key][0], before_op[key][0])
                    self.assertEqual(op[key][2], before_op[key][2])

    def test_marker_drag_after_a_black_pick_changes_the_picture(self):
        panel = self.make_panel()
        levels = panel.tools["levels"]
        before_op = self.black_pick(panel)
        before = self.rendered(panel)

        self.drag(panel, "black", 40)                # master black 0 -> 40

        self.assertEqual(self.changes, [1])
        self.assertNotEqual(self.rendered(panel), before, BYTE_IDENTICAL)
        op = levels.get_op()
        self.assertEqual(op["black"], 40)
        for key in CHANNELS:
            with self.subTest(channel=key):
                self.assertEqual(op[key][0], before_op[key][0] + 40)
        # The rows show the new master, as after any drag.
        self.assertEqual(levels.black_row.get_value(), 40)

    def test_marker_drag_after_auto_tone_changes_the_picture(self):
        panel = self.make_panel()
        levels = panel.tools["levels"]
        before_op = self.auto_tone(panel)
        before = self.rendered(panel)

        self.drag(panel, "white", -30)               # master white down 30

        self.assertEqual(self.changes, [1])
        self.assertNotEqual(self.rendered(panel), before, BYTE_IDENTICAL)
        op = levels.get_op()
        self.assertEqual(op["white"], before_op["white"] - 30)
        for key in CHANNELS:
            if before_op.get(key) is not None:
                with self.subTest(channel=key):
                    self.assertEqual(op[key][2], before_op[key][2] - 30)
        self.assert_valid(op)

    # --- the "same amount" rule at its limits --------------------------------

    def test_moving_back_restores_auto_tones_colour_correction(self):
        """A channel the limit stopped at 0 comes back to its own value.

        Auto tone puts the master on the median channel, so one channel's
        black point sits below the master's. Lowering the master to 0
        stops that channel at 0; raising it back restores every channel
        exactly: within one drag, over two drags, and over two row edits.
        """
        for how in ("one drag", "two drags", "rows"):
            with self.subTest(how=how):
                panel = self.make_panel()
                levels = panel.tools["levels"]
                auto_op = self.auto_tone(panel)
                auto_render = self.rendered(panel)
                master_black = auto_op["black"]
                overridden = [k for k in CHANNELS if auto_op.get(k) is not None]
                self.assertTrue(
                    any(auto_op[k][0] < master_black for k in overridden),
                    f"the fixture needs a channel black below the master: {auto_op}",
                )
                if how == "one drag":
                    move = self.press(panel, "black")
                    move(-master_black)
                elif how == "two drags":
                    self.drag(panel, "black", -master_black)
                else:
                    levels.black_row.set_value(0)
                low = levels.get_op()
                self.assertEqual(low["black"], 0)
                for key in overridden:
                    self.assertEqual(
                        low[key][0], max(0, auto_op[key][0] - master_black), key
                    )
                self.assert_valid(low)
                if how == "one drag":
                    move(0)                          # back to the press point
                elif how == "two drags":
                    self.drag(panel, "black", master_black)
                else:
                    levels.black_row.set_value(master_black)
                self.assertEqual(levels.get_op(), auto_op)
                self.assertEqual(self.rendered(panel), auto_render)
                self.assertEqual(self.changes, [1, 1])

    def test_follow_edits_stay_valid_levels_at_the_limits(self):
        panel = self.make_panel()
        levels = panel.tools["levels"]
        self.black_pick(panel)                       # blacks 30 / 20 / 25

        levels.white_row.set_value(100)              # master white 255 -> 100
        op = levels.get_op()
        self.assertEqual(
            [op[key] for key in CHANNELS],
            [[30, 1.0, 100], [20, 1.0, 100], [25, 1.0, 100]],
        )
        levels.black_row.set_value(99)               # master black 0 -> 99
        op = levels.get_op()
        self.assertEqual((op["black"], op["white"]), (99, 100))
        # Each black moves by 99; each white stays one level above it.
        self.assertEqual(
            [op[key] for key in CHANNELS],
            [[129, 1.0, 130], [119, 1.0, 120], [124, 1.0, 125]],
        )
        levels.black_row.set_value(250)              # the master's white follows: 251
        op = levels.get_op()
        self.assertEqual((op["black"], op["white"]), (250, 251))
        for key in CHANNELS:
            with self.subTest(channel=key):
                self.assertEqual(op[key], [254, 1.0, 255])   # stopped at the top
        self.assert_valid(op)
        self.assertEqual(self.changes, [1, 1, 1])

        # Gamma: a channel above the master's gamma stops at 10.
        panel = self.make_panel()
        levels = panel.tools["levels"]
        auto_op = self.auto_tone(panel)
        self.assertTrue(
            any(
                auto_op[k][1] > auto_op["mid"]
                for k in CHANNELS if auto_op.get(k) is not None
            ),
            f"the fixture needs a channel gamma above the master: {auto_op}",
        )
        levels.mid_row.set_value(10.0)
        op = levels.get_op()
        for key in CHANNELS:
            if auto_op.get(key) is not None:
                with self.subTest(channel=key):
                    self.assertAlmostEqual(
                        op[key][1], min(10.0, auto_op[key][1] * 10.0 / auto_op["mid"])
                    )
        self.assert_valid(op)

    # --- acceptance 3 and the mode switch -------------------------------------

    def test_the_same_master_edit_moves_the_channels_in_beginner_only(self):
        expert = self.make_panel("expert")
        expert_auto = self.auto_tone(expert)
        expert_before = self.rendered(expert)
        expert.tools["levels"].black_row.set_value(expert_auto["black"] + 40)
        expert_op = expert.tools["levels"].get_op()
        # Expert as before: the master moves, every override stays, and
        # a channel with its own levels ignores the master.
        for key in CHANNELS:
            self.assertEqual(expert_op.get(key), expert_auto.get(key), key)
        if all(expert_auto.get(key) is not None for key in CHANNELS):
            self.assertEqual(self.rendered(expert), expert_before)

        beginner = self.make_panel("beginner")
        beginner_auto = self.auto_tone(beginner)
        self.assertEqual(beginner_auto, expert_auto)
        beginner.tools["levels"].black_row.set_value(beginner_auto["black"] + 40)
        beginner_op = beginner.tools["levels"].get_op()
        for key in CHANNELS:
            if beginner_auto.get(key) is not None:
                self.assertEqual(
                    beginner_op[key][0], beginner_auto[key][0] + 40, key
                )

    def test_switching_to_expert_after_a_follow_edit_is_view_only(self):
        panel = self.make_panel()
        levels = panel.tools["levels"]
        auto_op = self.auto_tone(panel)
        levels.black_row.set_value(auto_op["black"] + 40)
        recipe = panel.get_recipe().to_dict()
        self.changes.clear()

        panel.set_mode("expert", persist=False)

        self.assertEqual(self.changes, [])
        self.assertEqual(panel.get_recipe().to_dict(), recipe)
        # Expert's own rows show the moved per-channel levels.
        for key, view in (("r", "red"), ("g", "green"), ("b", "blue")):
            if auto_op.get(key) is not None:
                with self.subTest(channel=key):
                    self.assertEqual(
                        levels.channel_rows[view]["black"].get_value(),
                        auto_op[key][0] + 40,
                    )


if __name__ == "__main__":
    unittest.main()
