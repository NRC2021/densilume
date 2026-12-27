"""Issue #379 — back in Expert, the Adjustments panel shows only the rows
the current settings call for.

Beginner hides every non-essential row and Expert puts back what each
tool wanted shown. A row the TOOL hides while Beginner already hides it
sends no ``notify::visible``, so before the fix Expert brought back rows
that no longer applied: White balance's ``Neutral point N`` rows (with
remove buttons that did nothing), the Noise reduction note and the
Adaptive contrast local-contrast note. The fix is one shared helper,
``Tool._set_row_visible`` in ``studio/ui/tools/_common.py``.

Acceptance (the issue's ``## Tests``):

1. Expert with two neutral points -> Beginner -> a recipe without points
   (and, separately, White balance ``Reset``) -> Expert: no point row is
   visible (``NeutralPointRowsTests``).
2. Noise reduction on -> Beginner -> a recipe without it -> Expert: the
   note is hidden (``NoteRowsTests``).
3. The same for Adaptive contrast's local-contrast note
   (``NoteRowsTests``).

Also: every tool's rows after a Beginner round trip match a panel that
never left Expert (``EveryToolTests``), and a mode switch stays view
only — no "changed" and no recipe change.

GUI tests skip without a display; nothing touches the scanner or an
installed converter.

Issue: https://github.com/NRC2021/densilume/issues/379

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_expert_rows_after_beginner -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.test_expert_mode import (  # noqa: E402
    GTK_AVAILABLE,
    _DisplayTestCase,
    full_recipe,
)

if GTK_AVAILABLE:
    from studio import ops
    from studio import recipe as recipe_module


def _point(x, y):
    return {"x": x, "y": y, "rgb": [150.0, 140.0, 120.0]}


def _neutral_op(*points):
    return {"op": "neutral", "v": 1, "gains": [0.93, 1.0, 1.17], "points": list(points)}


def _recipe(*op_list):
    return recipe_module.Recipe(ops=[ops.validate_op(op) for op in op_list])


NR_ON = {"op": "noise_reduction", "v": 1, "luminance": 40.0, "color": 0.0, "detail": 50.0}
LOCAL_CONTRAST_ON = {
    "op": "adaptive_contrast", "v": 1, "shadow_lift": 0.0,
    "highlight_comp": 0.0, "mask_size": 5.0, "local_contrast": 0.4,
}


def _all_on_recipe():
    """Every tool on, with two neutral points and local contrast on."""
    replaced = {
        "neutral": _neutral_op(_point(0.25, 0.4), _point(0.6, 0.7)),
        "adaptive_contrast": LOCAL_CONTRAST_ON,
    }
    return recipe_module.Recipe(
        ops=[
            ops.validate_op(replaced[op["op"]]) if op["op"] in replaced else op
            for op in full_recipe().ops
        ]
    )


class _Base(_DisplayTestCase):
    def setUp(self):
        self.panel = self.make_panel()
        self.panel.set_mode("expert", persist=False)

    def to_expert(self):
        """Switch to Expert; the switch itself must be view only."""
        before = self.panel.get_recipe().to_dict()
        changes = len(self.changes)
        self.panel.set_mode("expert", persist=False)
        self.assertEqual(self.panel.get_recipe().to_dict(), before)
        self.assertEqual(len(self.changes), changes)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NeutralPointRowsTests(_Base):
    """Acceptance 1: no ghost ``Neutral point N`` rows in Expert."""

    def setUp(self):
        super().setUp()
        self.neutral = self.panel.tools["neutral"]
        self.panel.set_recipe(_recipe(_neutral_op(_point(0.25, 0.4), _point(0.6, 0.7))))
        self.assertEqual(self.shown_points(), [0, 1])

    def shown_points(self):
        return [i for i, row in enumerate(self.neutral.point_rows) if row.get_visible()]

    def test_points_removed_by_a_recipe_in_beginner_stay_hidden_in_expert(self):
        self.panel.set_mode("beginner", persist=False)
        self.panel.set_recipe(recipe_module.Recipe())   # another file, Undo, Paste
        self.assertEqual(self.neutral.points(), [])
        self.to_expert()
        self.assertEqual(self.shown_points(), [])
        self.assertIsNone(self.neutral.get_op())
        self.assertEqual(self.changes, [])

    def test_points_removed_by_reset_in_beginner_stay_hidden_in_expert(self):
        self.panel.set_mode("beginner", persist=False)
        self.neutral.reset_button.emit("clicked")
        self.assertEqual(self.changes, [1])             # the Reset itself
        self.to_expert()
        self.assertEqual(self.shown_points(), [])
        self.assertIsNone(self.neutral.get_op())
        self.assertEqual(self.changes, [1])             # nothing from the switch

    def test_expert_shows_the_points_the_recipe_has_now(self):
        self.panel.set_mode("beginner", persist=False)
        self.panel.set_recipe(_recipe(_neutral_op(_point(0.5, 0.5))))
        self.assertEqual(self.shown_points(), [])       # Beginner hides them
        self.to_expert()
        self.assertEqual(self.shown_points(), [0])
        self.assertEqual(
            self.neutral.point_rows[0].get_subtitle(), "RGB 150 · 140 · 120 at 50% · 50%"
        )
        # Back and forth again: three points arrive while Beginner is on.
        self.panel.set_mode("beginner", persist=False)
        self.panel.set_recipe(
            _recipe(_neutral_op(_point(0.1, 0.1), _point(0.2, 0.2), _point(0.3, 0.3)))
        )
        self.to_expert()
        self.assertEqual(self.shown_points(), [0, 1, 2])
        self.assertEqual(self.changes, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NoteRowsTests(_Base):
    """Acceptance 2 and 3: an engine note follows its tool after Beginner."""

    def check_note_follows_tool(self, op_id, on_op):
        note = self.panel.tools[op_id].note_label
        self.panel.set_recipe(_recipe(on_op))
        self.assertTrue(note.get_visible())

        self.panel.set_mode("beginner", persist=False)
        self.panel.set_recipe(recipe_module.Recipe())   # the tool turns off
        self.assertFalse(note.get_visible())
        self.to_expert()
        self.assertIsNone(self.panel.tools[op_id].get_op())
        self.assertFalse(note.get_visible(), "off, yet Expert shows the note")

        self.panel.set_mode("beginner", persist=False)
        self.panel.set_recipe(_recipe(on_op))           # on again, still hidden
        self.assertFalse(note.get_visible())
        self.to_expert()
        self.assertTrue(note.get_visible())
        self.assertEqual(self.changes, [])

    def test_noise_reduction_note_hidden_in_expert_after_turning_off_in_beginner(self):
        self.check_note_follows_tool("noise_reduction", NR_ON)

    def test_local_contrast_note_hidden_in_expert_after_turning_off_in_beginner(self):
        self.check_note_follows_tool("adaptive_contrast", LOCAL_CONTRAST_ON)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class EveryToolTests(_Base):
    """Every tool: Expert after Beginner looks like Expert that never left."""

    def visibility(self, panel):
        return {
            op_id: [row.get_visible() for row in tool.rows]
            for op_id, tool in panel.tools.items()
        }

    def test_rows_after_a_beginner_round_trip_match_a_panel_that_stayed_in_expert(self):
        empty = recipe_module.Recipe()
        for name, before, after in (
            ("all on -> off", _all_on_recipe(), empty),
            ("off -> all on", empty, _all_on_recipe()),
        ):
            with self.subTest(case=name):
                travelled = self.make_panel()
                travelled.set_mode("expert", persist=False)
                travelled.set_recipe(before)
                travelled.set_mode("beginner", persist=False)
                travelled.set_recipe(after)
                travelled.set_mode("expert", persist=False)

                stayed = self.make_panel()
                stayed.set_mode("expert", persist=False)
                stayed.set_recipe(before)
                stayed.set_recipe(after)

                got, want = self.visibility(travelled), self.visibility(stayed)
            for op_id in want:
                with self.subTest(case=name, op=op_id):
                    self.assertEqual(got[op_id], want[op_id])


if __name__ == "__main__":
    unittest.main()
