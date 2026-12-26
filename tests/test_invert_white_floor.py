"""Issue #392: a White density click after Black pushed it up counts.

White density stays at least ``invert.MIN_RANGE`` above Black density, so
raising Black can move White up. The White box kept remembering the value
it had before that, and after Black was lowered again it took the next
one-step edit for GTK's rounding write-back: the box changed, the recipe
and the picture did not. Headless and scanner-free; skips without a
display.

Issue: https://github.com/NRC2021/densilume/issues/392

Run from the repo root:

    python3 -m unittest tests.test_invert_white_floor -v
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio.ops import invert  # noqa: E402
from tests.test_preview_seam import _DisplayTestCase  # noqa: E402


class WhiteFloorTests(_DisplayTestCase):
    def make_tool(self, kind, white=1.5):
        from studio.ui.tools.invert_panel import InvertTool

        self.changes = []
        tool = InvertTool(lambda: self.changes.append(1))
        tool.set_params(
            invert.validate(
                {
                    "base_rgb": [200.0] * 3,
                    "density_min": [0.4] * 3,
                    "density_max": [white] * 3,
                    "gamma": 1.0,
                    "kind": kind,
                }
            )
        )
        return tool

    @staticmethod
    def type_into(spin, text):
        spin.set_text(text)
        spin.update()

    @staticmethod
    def step_down(spin):
        from gi.repository import Gtk

        spin.spin(Gtk.SpinType.STEP_BACKWARD, 0.0)

    def test_a_step_on_white_after_black_pushed_it_is_one_change(self):
        for kind in invert.KINDS:
            with self.subTest(kind=kind):
                tool = self.make_tool(kind)
                black, white = tool.black_spins[0], tool.white_spins[0]
                self.type_into(black, "2.00")
                self.assertEqual(tool.get_op()["density_max"][0], 2.05)
                self.step_down(black)
                # White does not follow Black back down.
                self.assertEqual(tool.get_op()["density_max"][0], 2.05)
                self.changes.clear()
                self.step_down(white)
                self.assertEqual(self.changes, [1])
                self.assertAlmostEqual(white.get_value(), 2.04)
                stored = tool.get_op()["density_max"]
                self.assertEqual(stored[0], 2.04)
                if kind == "negative-bw":
                    self.assertEqual(stored, [2.04] * 3)

    def test_leaving_the_pushed_box_is_not_an_edit(self):
        tool = self.make_tool("negative-color")
        self.type_into(tool.black_spins[0], "2.00")
        self.changes.clear()
        tool.white_spins[0].update()  # what GTK does on focus-out
        self.assertEqual(self.changes, [])
        self.assertEqual(tool.get_op()["density_max"][0], 2.05)

    def test_a_white_value_black_does_not_push_stays_exact(self):
        tool = self.make_tool("negative-color", white=1.2346)
        exact = tool.get_op()["density_max"]
        self.type_into(tool.black_spins[0], "1.00")
        self.assertEqual(tool.get_op()["density_max"], exact)
