"""Issue #357: a black-and-white negative keeps its three channel values equal.

In ``Negative conversion`` with ``Film`` set to ``Black-and-white
negative`` the R, G and B boxes of each row move together (issue #92).
A loaded value with more digits than a box shows (0.1234 shown as
0.12) is kept exactly while the box is untouched (issue #296). With
both in, editing red to 0.13 and back to 0.12 stored 0.12, 0.1234,
0.1234: the other two boxes were moved with a plain ``set_value``, so
they still remembered their old loaded value and took the shown 0.12
for GTK's rounding of it. These tests type each edit into the red box
and leave it, as a photographer does, then read the op the panel
saves: every row (``Film base``, ``Black density``, ``White density``)
must hold one value on all three channels.

GUI classes use the display canary and skip without a display.
Headless and scanner-free.

Issue: https://github.com/NRC2021/densilume/issues/357

Run from the repo root:

    python3 -m unittest tests.test_invert_bw_channels_equal -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.test_number_fields_exact import GTK_AVAILABLE, _FocusBase  # noqa: E402

if GTK_AVAILABLE:
    from gi.repository import Gtk

    from studio.ops import invert
    from studio.ui.tools.invert_panel import InvertTool


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class BlackAndWhiteChannelsEqualTests(_FocusBase):
    """Each row of a black-and-white negative stores one value."""

    def setUp(self):
        super().setUp()
        self.tool = InvertTool(lambda: self.changes.append(1))
        # More digits than each box shows: base 200.4 shows "200",
        # Black 0.1234 shows "0.12", White 1.2234 shows "1.22".
        self.tool.set_params(
            invert.validate(
                {
                    "base_rgb": [200.4, 200.4, 200.4],
                    "density_min": [0.1234, 0.1234, 0.1234],
                    "density_max": [1.2234, 1.2234, 1.2234],
                    "gamma": 1.0,
                    "kind": "negative-bw",
                }
            )
        )
        self.assertEqual(self.tool._kind(), "negative-bw")
        self.changes.clear()

    def _edit_red_there_and_back(self, spins, key, there, back, expected):
        """Type ``there`` then ``back`` into the red box; all three store ``expected``."""
        self.focus_out(spins[0], text=there)
        self.assertEqual(len(self.changes), 1, "one edit, one change")
        self.focus_out(spins[0], text=back)
        self.assertEqual(len(self.changes), 2, "one edit, one change")
        self.assertEqual(self.tool.get_op()[key], [expected] * 3)
        # GTK writes a box's shown text back when it loses focus: the
        # boxes that moved with red keep the stored value, no change.
        for spin in spins[1:]:
            self.focus_out(spin)
        self.assertEqual(len(self.changes), 2)
        self.assertEqual(self.tool.get_op()[key], [expected] * 3)

    def test_black_density_red_there_and_back_stores_one_value(self):
        self._edit_red_there_and_back(
            self.tool.black_spins, "density_min", "0.13", "0.12", 0.12
        )
        # The other boxes take the value stored for red, not red's raw
        # number: an arrow step from 0.14 leaves red holding
        # 0.15000000000000002, and all three store 0.15.
        red = self.tool.black_spins[0]
        self.focus_out(red, text="0.14")
        red.spin(Gtk.SpinType.STEP_FORWARD, 0.0)
        self.assertEqual(len(self.changes), 4, "one edit, one change")
        self.assertEqual(self.tool.get_op()["density_min"], [0.15] * 3)
        invert.validate(self.tool._params())  # still a valid recipe

    def test_film_base_red_there_and_back_stores_one_value(self):
        self._edit_red_there_and_back(
            self.tool.base_spins, "base_rgb", "201", "200", 200.0
        )

    def test_white_density_red_there_and_back_stores_one_value(self):
        self._edit_red_there_and_back(
            self.tool.white_spins, "density_max", "1.23", "1.22", 1.22
        )
        invert.validate(self.tool._params())  # still a valid recipe


if __name__ == "__main__":
    unittest.main()
