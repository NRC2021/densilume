"""``Copy Selected Settings…`` lists only the steps that can be copied.

Retouch strokes and densitometer points stay with their own file
(``recipe_edit.NON_TRANSFERABLE_OPS``), so the dialog leaves them out
entirely. Issue #320 (closed as a duplicate) adds the copy-and-paste check:
each file keeps its own strokes and points.

Issue: https://github.com/NRC2021/densilume/issues/319

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_copy_selected_steps -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
RETOUCH = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.5, 0.5]], "radius": 0.05, "hardness": 1.0}
    ],
}
RETOUCH_OTHER = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.1, 0.2]], "radius": 0.02, "hardness": 0.5}
    ],
}
DENSITOMETER = {"op": "densitometer", "v": 1, "points": [[0.25, 0.4, 3]]}
DENSITOMETER_OTHER = {"op": "densitometer", "v": 1, "points": [[0.8, 0.1, 1]]}


class CopySelectedStepsTests(unittest.TestCase):
    """The checkbox list of the copy dialog (skips without a display)."""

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
            raise unittest.SkipTest(f"display unusable: {exc}")

    def setUp(self):
        from studio.recipe import Recipe
        from studio.recipe_edit import RecipeClipboard
        from studio.ui.recipe_toolbar import RecipeToolbar

        self.Recipe = Recipe
        self.holder = {"recipe": Recipe(ops=[LEVELS])}
        self.messages = []
        self.clipboard = RecipeClipboard()
        self.toolbar = RecipeToolbar(
            get_recipe=lambda: self.holder["recipe"],
            set_recipe=lambda recipe: self.holder.update(recipe=recipe),
            notify=self.messages.append,
            clipboard=self.clipboard,
            presets_dir=Path("/tmp/opencode/rc319-no-presets"),
        )

    def _listed(self):
        self.toolbar._rebuild_copy_checks()
        return [op_id for op_id, _check in self.toolbar._copy_checks]

    def test_list_leaves_out_retouch_and_densitometer(self):
        """Every other step is listed and ticked; those two are not."""
        self.holder["recipe"] = self.Recipe(
            ops=[RETOUCH, LEVELS, GRAIN, DENSITOMETER]
        )
        self.assertEqual(self._listed(), ["levels", "grain"])
        self.assertTrue(all(c.get_active() for _i, c in self.toolbar._copy_checks))

    def test_recipe_with_only_non_transferable_steps_lists_nothing(self):
        """Nothing to tick means nothing to copy: Copy copies 0 settings."""
        self.holder["recipe"] = self.Recipe(ops=[RETOUCH, DENSITOMETER])
        self.assertEqual(self._listed(), [])
        self.toolbar._on_copy_selected_clicked(None)
        self.assertEqual(self.clipboard.op_ids(), [])
        self.assertEqual(self.messages, ["Copied 0 setting(s)"])

    def test_copy_and_paste_keep_each_files_own_strokes_and_points(self):
        """#320: the pasted file keeps its own; the source's never arrive."""
        self.holder["recipe"] = self.Recipe(
            ops=[RETOUCH, LEVELS, DENSITOMETER]
        )
        self.toolbar._rebuild_copy_checks()
        self.toolbar._on_copy_selected_clicked(None)
        self.assertEqual(self.clipboard.op_ids(), ["levels"])

        self.holder["recipe"] = self.Recipe(
            ops=[RETOUCH_OTHER, GRAIN, DENSITOMETER_OTHER]
        )
        self.assertTrue(self.toolbar.paste())
        ops = {op["op"]: op for op in self.holder["recipe"].ops}
        self.assertEqual(ops["levels"], LEVELS)
        self.assertEqual(ops["retouch"], RETOUCH_OTHER)
        self.assertEqual(ops["densitometer"], DENSITOMETER_OTHER)


if __name__ == "__main__":
    unittest.main()
