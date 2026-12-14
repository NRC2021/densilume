"""Copy, paste and presets toolbar — ``studio/ui/recipe_toolbar.py``
(issue #75, PAR-05).

GUI tests (skipped without a display, like
``tests/test_shortcuts.py::ShortcutGuiWiringTests``). The toolbar is
built with a fresh ``RecipeClipboard()``, a temp presets directory and a
list as the ``notify`` sink — no scanner, no real converter tool, no
real ``~/.config``. Dialog flows are driven through their ``response``
signal directly.

Issue #204: the Presets menu re-reads the shared presets folder each
time it opens, so a preset saved or deleted through the other toolbar
(Edit pane vs Preview window) shows up, or is gone, the next time.

Issues: https://github.com/NRC2021/densilume/issues/75
        https://github.com/NRC2021/densilume/issues/204

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_recipe_toolbar -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
LEVELS_B = {"op": "levels", "v": 1, "black": 20, "mid": 1.2, "white": 200}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
SHARPEN = {"op": "sharpen", "v": 1, "amount": 1.5}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-recipe-toolbar-", dir=_SCRATCH_BASE)).resolve()


class RecipeToolbarTests(unittest.TestCase):
    """RecipeToolbar behaviour and dialog wiring (skips without a display)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def setUp(self):
        from studio.recipe import Recipe
        from studio.recipe_edit import RecipeClipboard
        from studio.ui.recipe_toolbar import RecipeToolbar

        self.Recipe = Recipe
        self.tmp = make_scratch_dir()
        self.presets_dir = self.tmp / "presets"
        self.holder = {"recipe": Recipe(ops=[LEVELS])}
        self.messages = []
        self.clipboard = RecipeClipboard()
        self.toolbar = RecipeToolbar(
            get_recipe=lambda: self.holder["recipe"],
            set_recipe=self._set_recipe,
            notify=self.messages.append,
            clipboard=self.clipboard,
            presets_dir=self.presets_dir,
        )

    def _set_recipe(self, recipe):
        self.holder["recipe"] = recipe

    def _recipe(self, *ops):
        return self.Recipe(ops=list(ops))

    # --- copy / paste ----------------------------------------------------

    def test_copy_all_then_paste_replaces_the_ops(self):
        """A whole copy then paste replaces the target's whole ops list."""
        self.assertEqual(self.toolbar.copy_all(), 1)
        self.holder["recipe"] = self._recipe(GRAIN)
        self.assertTrue(self.toolbar.paste())
        self.assertEqual(self.holder["recipe"].ops, [LEVELS])
        self.assertEqual(self.messages[0], "Copied 1 setting(s)")
        self.assertEqual(self.messages[1], "Pasted 1 setting(s)")

    def test_empty_paste_notifies(self):
        """Nothing copied: False plus the fixed §3 message."""
        self.assertFalse(self.toolbar.paste())
        self.assertEqual(self.messages, ["Nothing to paste — copy settings first"])
        self.assertEqual(self.holder["recipe"].ops, [LEVELS])

    def test_copy_selected_merges_only_the_chosen_ops(self):
        """copy_selected(["levels"]) then paste merges only levels."""
        self.holder["recipe"] = self._recipe(LEVELS_B, SHARPEN)
        self.assertEqual(self.toolbar.copy_selected(["levels"]), 1)
        self.holder["recipe"] = self._recipe(LEVELS, GRAIN)
        self.assertTrue(self.toolbar.paste())
        self.assertEqual(
            [op["op"] for op in self.holder["recipe"].ops], ["levels", "grain"]
        )
        self.assertEqual(self.holder["recipe"].ops[0], LEVELS_B)
        self.assertEqual(self.messages[-1], "Pasted 1 setting(s)")

    def test_copy_selected_popover_uses_op_labels(self):
        """The popover lists one checkbox per op, labelled with LABEL."""
        self.holder["recipe"] = self._recipe(LEVELS, GRAIN)
        self.toolbar._rebuild_copy_checks()
        labels = [check.get_label() for _op_id, check in self.toolbar._copy_checks]
        self.assertEqual(labels, ["levels", "grain reduction"])
        self.toolbar._copy_checks[0][1].set_active(False)
        self.toolbar._on_copy_selected_clicked(None)
        self.assertEqual(self.clipboard.op_ids(), ["grain"])
        self.assertEqual(self.clipboard.paste_onto(self._recipe()).ops, [GRAIN])

    def test_paste_onto_a_recipe_keeps_the_clipboard(self):
        """Pasting twice works; the held ops are not consumed."""
        self.toolbar.copy_all()
        self.holder["recipe"] = self._recipe(GRAIN)
        self.assertTrue(self.toolbar.paste())
        self.holder["recipe"] = self._recipe(SHARPEN)
        self.assertTrue(self.toolbar.paste())
        self.assertEqual(self.holder["recipe"].ops, [LEVELS])

    # --- presets ---------------------------------------------------------

    def test_save_preset_then_refresh_lists_it(self):
        """Saving a preset puts it on disk and in the Presets menu."""
        path = self.toolbar.save_preset("Warm")
        self.assertIsNotNone(path)
        self.assertTrue(path.is_file())
        self.assertEqual(self.toolbar.refresh_presets(), ["Warm"])
        self.assertEqual(self.messages[-1], 'Saved preset "Warm"')
        self.assertEqual([b.get_label() for b in self.toolbar._preset_buttons], ["Warm"])

    def test_apply_preset_merges(self):
        """A preset merges into the current recipe (decision E4)."""
        self.holder["recipe"] = self._recipe(LEVELS_B)
        self.toolbar.save_preset("Warm")
        self.holder["recipe"] = self._recipe(LEVELS, GRAIN)
        self.assertTrue(self.toolbar.apply_preset("Warm"))
        self.assertEqual(
            [op["op"] for op in self.holder["recipe"].ops], ["levels", "grain"]
        )
        self.assertEqual(self.holder["recipe"].ops[0], LEVELS_B)
        self.assertEqual(self.messages[-1], 'Applied preset "Warm"')

    def test_apply_hand_written_preset_keeps_the_recipes_own_strokes(self):
        """Issue #165: a preset's strokes are never applied (decision D4)."""
        from studio import presets

        own = {
            "op": "retouch",
            "v": 1,
            "strokes": [
                {"mode": "heal", "points": [[0.9, 0.9]], "radius": 0.05, "hardness": 1.0}
            ],
        }
        other = {
            "op": "retouch",
            "v": 1,
            "strokes": [
                {"mode": "heal", "points": [[0.1, 0.2]], "radius": 0.02, "hardness": 0.5}
            ],
        }
        # save_preset validates but does not filter: like a hand-written file.
        presets.save_preset(self.presets_dir, "Hand", [other, LEVELS_B])
        self.holder["recipe"] = self._recipe(own, GRAIN)
        self.assertTrue(self.toolbar.apply_preset("Hand"))
        self.assertEqual(self.holder["recipe"].ops, [own, LEVELS_B, GRAIN])
        self.holder["recipe"] = self._recipe(GRAIN)
        self.assertTrue(self.toolbar.apply_preset("Hand"))
        self.assertEqual(self.holder["recipe"].ops, [LEVELS_B, GRAIN])

    def test_apply_unknown_preset_notifies(self):
        """A missing preset: False and the ValueError message, no crash."""
        self.assertFalse(self.toolbar.apply_preset("Gone"))
        self.assertIn("not found", self.messages[-1])

    def test_delete_preset_removes_it(self):
        """delete_preset removes the file and updates the menu."""
        self.toolbar.save_preset("Warm")
        self.assertTrue(self.toolbar.delete_preset("Warm"))
        self.assertEqual(self.toolbar.refresh_presets(), [])
        self.assertEqual(self.messages[-1], 'Deleted preset "Warm"')
        self.assertFalse(self.toolbar.delete_preset("Warm"))
        self.assertEqual(self.messages[-1], 'No preset named "Warm"')

    def test_save_preset_bad_name_never_raises(self):
        """A bad name notifies the ValueError and returns None."""
        self.assertIsNone(self.toolbar.save_preset(""))
        self.assertIn("must not be empty", self.messages[-1])
        self.assertIsNone(self.toolbar.save_preset("Empty", op_ids=[]))
        self.assertIn("at least one op", self.messages[-1])

    # --- dialogs ---------------------------------------------------------

    def test_save_preset_dialog_writes_on_save(self):
        """The save dialog's Save response saves the typed name."""
        self.toolbar._on_save_preset_clicked(None)
        dialog = self.toolbar._dialog
        entry = dialog.get_extra_child()
        entry.set_text("Cool")
        self.assertEqual(dialog.get_heading(), "Save as Preset")
        dialog.emit("response", "save")
        self.assertEqual(self.toolbar.refresh_presets(), ["Cool"])
        self.assertEqual(self.messages[-1], 'Saved preset "Cool"')

    def test_save_preset_dialog_cancel_saves_nothing(self):
        """The save dialog's Cancel response writes nothing."""
        self.toolbar._on_save_preset_clicked(None)
        dialog = self.toolbar._dialog
        dialog.get_extra_child().set_text("Cool")
        dialog.emit("response", "cancel")
        self.assertEqual(self.toolbar.refresh_presets(), [])

    def test_delete_dialog_heading_names_the_preset(self):
        """Delete confirm heading is `Delete preset "{name}"?` (§3)."""
        self.toolbar.save_preset("Alpha")
        self.toolbar.save_preset("Beta")
        self.toolbar._on_delete_preset_clicked(None)
        dialog = self.toolbar._dialog
        self.assertEqual(dialog.get_heading(), 'Delete preset "Alpha"?')
        dropdown = dialog.get_extra_child()
        dropdown.set_selected(1)
        self.assertEqual(dialog.get_heading(), 'Delete preset "Beta"?')
        dialog.emit("response", "delete")
        self.assertEqual(self.toolbar.refresh_presets(), ["Alpha"])
        self.assertEqual(self.messages[-1], 'Deleted preset "Beta"')

    def test_delete_dialog_cancel_removes_nothing(self):
        """The delete dialog's Cancel response removes nothing."""
        self.toolbar.save_preset("Alpha")
        self.toolbar._on_delete_preset_clicked(None)
        self.toolbar._dialog.emit("response", "cancel")
        self.assertEqual(self.toolbar.refresh_presets(), ["Alpha"])

    def test_delete_dialog_without_presets_notifies(self):
        """No presets: no dialog, just a clear message."""
        self.toolbar._on_delete_preset_clicked(None)
        self.assertEqual(self.messages[-1], "There are no presets to delete")


    # --- two toolbars on one presets folder (issue #204) -------------------

    def _menu_names_after_opening(self, toolbar):
        """Open ``toolbar``'s Presets menu in a window; the names it lists."""
        from gi.repository import GLib

        window = self.Gtk.Window()
        window.set_child(toolbar)
        window.present()
        try:
            toolbar.presets_button.popup()
            context = GLib.MainContext.default()
            while context.iteration(False):
                pass
            return [button.get_label() for button in toolbar._preset_buttons]
        finally:
            toolbar.presets_button.popdown()
            window.set_child(None)
            window.destroy()

    def _other_toolbar(self):
        from studio.recipe_edit import RecipeClipboard
        from studio.ui.recipe_toolbar import RecipeToolbar

        return RecipeToolbar(
            get_recipe=lambda: self.holder["recipe"],
            set_recipe=self._set_recipe,
            notify=self.messages.append,
            clipboard=RecipeClipboard(),
            presets_dir=self.presets_dir,
        )

    def test_preset_saved_in_the_other_toolbar_shows_when_the_menu_opens(self):
        """#204: the Edit pane's menu lists a preset the Preview window saved."""
        edit_toolbar = self._other_toolbar()  # built before the save
        self.assertEqual(self._menu_names_after_opening(edit_toolbar), [])

        self.assertIsNotNone(self.toolbar.save_preset("Warm"))

        self.assertEqual(self._menu_names_after_opening(edit_toolbar), ["Warm"])

    def test_preset_deleted_in_the_other_toolbar_is_gone_when_the_menu_opens(self):
        """#204: a preset deleted through one toolbar leaves the other's menu."""
        self.assertIsNotNone(self.toolbar.save_preset("Warm"))
        edit_toolbar = self._other_toolbar()
        self.assertEqual(self._menu_names_after_opening(edit_toolbar), ["Warm"])

        self.assertTrue(self.toolbar.delete_preset("Warm"))

        self.assertEqual(self._menu_names_after_opening(edit_toolbar), [])


if __name__ == "__main__":
    unittest.main()
