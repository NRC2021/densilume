"""The Edit pane — ``studio/ui/edit_page.py`` (issue #75, PAR-05).

GUI tests (skipped without a display, like
``tests/test_shortcuts.py::ShortcutGuiWiringTests``). ``render_proxy``
is stubbed so no test waits on rendering, and the save/batch methods
run with ``run_sync=True`` so no main loop is needed. Every test builds
its own source TIFF and asserts its bytes are unchanged afterwards —
originals are never modified. No scanner and no installed converter is
ever touched.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_edit_page -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
LEVELS_B = {"op": "levels", "v": 1, "black": 20, "mid": 2.0, "white": 200}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
SHARPEN = {"op": "sharpen", "v": 1, "amount": 1.5}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-edit-page-", dir=_SCRATCH_BASE)).resolve()


class EditPageTests(unittest.TestCase):
    """EditPage behaviour (skips without a display)."""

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
        from PIL import Image

        from studio.recipe import Recipe, sidecar_path
        from studio.ui.edit_page import EditPage

        self.Recipe = Recipe
        self.sidecar_path = sidecar_path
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
        self.patches = [
            mock.patch("studio.render.render_proxy", side_effect=lambda image, recipe: image),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        # Opening a file loads it on a worker thread, and an edit arms a
        # debounce timer: let that land here, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self, debounce=True)
        self.page = EditPage(presets_dir=self.preset_dir)

    def tearDown(self):
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def _recipe(self, *ops):
        return self.Recipe(ops=list(ops))

    # --- opening ---------------------------------------------------------

    def test_open_files_skips_non_tiffs(self):
        """open_files([tiff, x.png]) adds one file and selects it."""
        added = self.page.open_files([str(self.src), str(self.tmp / "x.png")])
        self.assertEqual(added, 1)
        self.assertEqual(self.page.get_current_path(), str(self.src))

    def test_open_files_ignores_duplicates(self):
        """A file already open is not added twice."""
        self.assertEqual(self.page.open_files([str(self.src)]), 1)
        self.assertEqual(self.page.open_files([str(self.src)]), 0)

    def _load_now(self, path, single_band):
        """Run the base-load completion synchronously (no worker thread)."""
        from PIL import Image

        from studio.ui.edit_page import _dpi_pair

        with Image.open(path) as handle:
            dpi = _dpi_pair(handle.info)
            base = handle.convert("RGB")
        self.page._on_load_done(
            self.page._load_generation, str(path), base, dpi, None, single_band
        )

    def test_loaded_file_feeds_the_panel_histograms(self):
        """Review fix: the Levels/Curves histograms show the open file.

        The counts are made on a worker thread and land a moment after
        the picture (issue #352), so the main context is iterated.
        """
        import time

        from gi.repository import GLib

        self.page.open_files([str(self.src)])
        self._load_now(self.src, False)
        panel = self.page._panel
        context = GLib.MainContext.default()
        deadline = time.monotonic() + 5.0
        while (
            panel.tools["curves"].widget.get_counts() is None
            and time.monotonic() < deadline
        ):
            if not context.iteration(False):
                time.sleep(0.005)
        self.assertIsNotNone(panel.tools["curves"].widget.get_counts())
        self.assertIsNotNone(panel.tools["levels"].histogram._counts)
        self.assertTrue(panel.tools["curves"].channel_dropdown.get_sensitive())

    def test_grey_file_locks_the_per_channel_curves(self):
        """Review fix: an "L" file renders grey, so only Master applies."""
        from PIL import Image

        grey = self.tmp / "grey.tiff"
        Image.new("L", (16, 16), 100).save(grey)
        before = grey.read_bytes()
        self.page.open_files([str(grey)])
        self._load_now(grey, True)
        self.assertFalse(
            self.page._panel.tools["curves"].channel_dropdown.get_sensitive()
        )
        self.assertEqual(grey.read_bytes(), before)

    def test_initial_state(self):
        """Nothing open: no path, no recipe."""
        self.assertIsNone(self.page.get_current_path())
        self.assertIsNone(self.page.get_current_recipe())
        self.assertFalse(self.page.undo())
        self.assertFalse(self.page.redo())

    def test_save_without_a_file_fails_honestly(self):
        """save_current with no file open returns ok=False."""
        result = self.page.save_current(run_sync=True)
        self.assertFalse(result["ok"])
        self.assertIsNone(result["render"])

    # --- history (the §4.5 signal guard) ---------------------------------

    def test_undo_redo_restore_states_exactly(self):
        """Fire the debounce: undo gives the previous recipe, redo returns."""
        self.page.open_files([str(self.src)])
        initial = self.page.get_current_recipe().to_dict()
        self.page._panel.set_recipe(self._recipe(LEVELS))
        self.page._on_edit_timer()  # the debounced edit lands here
        edited = self.page.get_current_recipe().to_dict()
        self.assertNotEqual(edited, initial)

        self.assertTrue(self.page.undo())
        self.assertEqual(self.page.get_current_recipe().to_dict(), initial)
        self.assertTrue(self.page.redo())
        self.assertEqual(self.page.get_current_recipe().to_dict(), edited)

    def test_undo_must_not_clear_redo(self):
        """The changed-signal guard: an echo never pushes a state."""
        self.page.open_files([str(self.src)])
        self.page._panel.set_recipe(self._recipe(LEVELS))
        self.page._on_edit_timer()
        self.assertTrue(self.page.undo())
        self.assertTrue(self.page.redo())
        self.assertTrue(self.page.undo())
        # Simulate the panel echoing a change during set_recipe.
        self.page._applying = True
        try:
            self.page._on_panel_changed(self.page._panel)
        finally:
            self.page._applying = False
        self.assertIsNone(self.page._edit_timer, "the echo scheduled a push")
        self.assertTrue(self.page.redo())  # redo still works

    def test_pending_edit_is_flushed_before_undo(self):
        """A not-yet-debounced edit is pushed first, so undo steps over it."""
        self.page.open_files([str(self.src)])
        initial = self.page.get_current_recipe().to_dict()
        self.page._panel.set_recipe(self._recipe(LEVELS))
        # A user edit emits "changed", which arms the debounce (#202:
        # with no edit pending, nothing is flushed).
        self.page._on_panel_changed(self.page._panel)
        # No debounce fire: the edit is still pending.
        self.assertTrue(self.page.undo())
        self.assertEqual(self.page.get_current_recipe().to_dict(), initial)
        self.assertTrue(self.page.redo())
        self.assertEqual(self.page.get_current_recipe().ops, [LEVELS])

    def test_two_files_keep_separate_recipes_and_histories(self):
        """Each open file has its own recipe and undo stack."""
        self.page.open_files([str(self.src), str(self.src2)])
        self.page._panel.set_recipe(self._recipe(LEVELS))
        self.page._on_edit_timer()  # edit file a

        self.page._select_path(str(self.src2))
        self.assertEqual(self.page.get_current_recipe().ops, [])
        self.assertFalse(self.page.undo())  # b has no history yet

        self.page._select_path(str(self.src))
        self.assertEqual(self.page.get_current_recipe().ops, [LEVELS])
        self.assertTrue(self.page.undo())
        self.assertEqual(self.page.get_current_recipe().ops, [])

    def test_paste_is_one_undoable_step(self):
        """A toolbar paste (settings applied) lands as one history state."""
        self.page.open_files([str(self.src)])
        initial = self.page.get_current_recipe().to_dict()
        self.page._on_settings_applied(self._recipe(GRAIN))
        self.assertEqual(self.page.get_current_recipe().ops, [GRAIN])
        self.assertTrue(self.page.undo())
        self.assertEqual(self.page.get_current_recipe().to_dict(), initial)
        self.assertTrue(self.page.redo())
        self.assertEqual(self.page.get_current_recipe().ops, [GRAIN])

    # --- saving (acceptance 1 at page level) ------------------------------

    def test_save_current_writes_new_file_and_sidecar(self):
        """run_sync save writes <stem>_edited.tiff + sidecar, bytes unchanged."""
        self.page.open_files([str(self.src)])
        self.page._panel.set_recipe(self._recipe(LEVELS))
        self.page._on_edit_timer()
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["render"], str(self.tmp / "a_edited.tiff"))
        self.assertTrue(Path(result["render"]).is_file())
        self.assertTrue(self.sidecar_path(self.src).is_file())
        self.assertEqual(self.src.read_bytes(), self.bytes_before[self.src])

    def test_save_twice_uses_the_next_free_name(self):
        """A second save never overwrites the first render."""
        self.page.open_files([str(self.src)])
        first = self.page.save_current(run_sync=True)
        self.assertTrue(first["ok"], first["message"])
        first_bytes = Path(first["render"]).read_bytes()
        second = self.page.save_current(run_sync=True)
        self.assertTrue(second["ok"], second["message"])
        self.assertEqual(second["render"], str(self.tmp / "a_edited-2.tiff"))
        self.assertEqual(Path(first["render"]).read_bytes(), first_bytes)

    # --- batch (acceptance 2 at page level) -------------------------------

    def test_apply_preset_to_all_counts_kept_unreadable_settings(self):
        """Issue #144: the summary counts the unreadable sidecars kept."""
        from studio import presets

        presets.save_preset(self.preset_dir, "Warm", [LEVELS])
        self.sidecar_path(self.src).write_text("{not json", encoding="utf-8")
        self.page.open_files([str(self.src), str(self.src2)])
        results = self.page.apply_preset_to_all("Warm", run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        self.assertEqual(
            self.page._status_label.get_text(),
            'Preset "Warm": 2 of 2 files saved; 1 settings file(s) this '
            "version could not read kept",
        )
        kept = self.tmp / f"{self.src.name}.densilume.unreadable-1.json"
        self.assertEqual(kept.read_text(encoding="utf-8"), "{not json")

    def test_apply_preset_to_all_saves_every_file(self):
        """A preset over the open files: N results, N renders, N sidecars."""
        from studio import presets

        presets.save_preset(self.preset_dir, "Warm", [LEVELS])
        self.page.open_files([str(self.src), str(self.src2)])
        results = self.page.apply_preset_to_all("Warm", run_sync=True)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(item["ok"] for item in results), results)
        self.assertEqual(
            self.page._status_label.get_text(), 'Preset "Warm": 2 of 2 files saved'
        )
        for source in (self.src, self.src2):
            edited = self.tmp / f"{source.stem}_edited.tiff"
            self.assertTrue(edited.is_file())
            self.assertTrue(self.sidecar_path(source).is_file())
            self.assertEqual(source.read_bytes(), self.bytes_before[source])
        # The pane follows the sidecars and keeps it undoable.
        self.assertEqual(self.page.get_current_recipe().ops, [LEVELS])
        self.assertTrue(self.page.undo())

    def _assert_saved_as(self, source, ops):
        """The sidecar holds ``ops`` and the _edited copy is a render of them."""
        from PIL import Image

        from studio.recipe import load_sidecar
        from studio.render import render_file

        self.assertEqual(load_sidecar(source)["recipe"].ops, ops)
        self.assertEqual(self.page._docs[str(source)]["recipe"].ops, ops)
        expected = self.tmp / f"{source.stem}_expected.tiff"
        result = render_file(source, self.Recipe(ops=list(ops)), expected)
        self.assertTrue(result.get("success"), result)
        with Image.open(self.tmp / f"{source.stem}_edited.tiff") as saved, \
                Image.open(expected) as wanted:
            self.assertEqual(saved.size, wanted.size)
            self.assertEqual(saved.tobytes(), wanted.tobytes())

    def test_apply_preset_to_all_includes_the_unsaved_change(self):
        """Issue #197: an unsaved Levels change + a Sharpen preset are saved.

        The Levels edit is still pending (no debounce fire, nothing
        saved); the saved settings and the _edited copy must hold Levels
        AND Sharpen — what the pane shows afterwards.
        """
        from studio import presets

        presets.save_preset(self.preset_dir, "Crisp", [SHARPEN])
        self.page.open_files([str(self.src)])
        self.page._panel.set_recipe(self._recipe(LEVELS))
        # A user edit emits "changed", which arms the debounce.
        self.page._on_panel_changed(self.page._panel)
        results = self.page.apply_preset_to_all("Crisp", run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        self._assert_saved_as(self.src, [LEVELS, SHARPEN])
        self.assertEqual(self.page.get_current_recipe().ops, [LEVELS, SHARPEN])

    def test_apply_preset_to_all_includes_another_files_unsaved_change(self):
        """Issue #197: a file not on screen keeps its unsaved change too."""
        from studio import presets

        presets.save_preset(self.preset_dir, "Crisp", [SHARPEN])
        self.page.open_files([str(self.src), str(self.src2)])
        self.page._panel.set_recipe(self._recipe(LEVELS))
        self.page._on_edit_timer()  # a: committed to history, never saved
        self.page._select_path(str(self.src2))
        results = self.page.apply_preset_to_all("Crisp", run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        self._assert_saved_as(self.src, [LEVELS, SHARPEN])
        self._assert_saved_as(self.src2, [SHARPEN])

    def test_apply_preset_to_all_without_unsaved_changes_is_unchanged(self):
        """Issue #197: no unsaved change — the saved settings plus the preset."""
        from studio import presets
        from studio.recipe import save_sidecar

        presets.save_preset(self.preset_dir, "Crisp", [SHARPEN])
        save_sidecar(self._recipe(GRAIN), self.src)
        self.page.open_files([str(self.src)])
        results = self.page.apply_preset_to_all("Crisp", run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        self._assert_saved_as(self.src, [GRAIN, SHARPEN])

    def test_apply_preset_to_all_keeps_each_files_own_strokes(self):
        """Issue #165: a preset's strokes land nowhere; pane matches sidecar."""
        from studio import presets
        from studio.recipe import Recipe, load_sidecar, save_sidecar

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
        presets.save_preset(self.preset_dir, "Hand", [other, LEVELS])
        save_sidecar(Recipe(ops=[own, GRAIN]), self.src)
        self.page.open_files([str(self.src), str(self.src2)])
        results = self.page.apply_preset_to_all("Hand", run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        expected = {
            str(self.src): [own, LEVELS, GRAIN],
            str(self.src2): [LEVELS],
        }
        for source in (self.src, self.src2):
            with self.subTest(source=source.name):
                self.assertEqual(
                    load_sidecar(source)["recipe"].ops, expected[str(source)]
                )
                self.assertEqual(
                    self.page._docs[str(source)]["recipe"].ops,
                    expected[str(source)],
                )
                self.assertEqual(source.read_bytes(), self.bytes_before[source])

    def test_apply_preset_to_all_without_files(self):
        """No open files: no batch, and it says so."""
        from studio import presets

        presets.save_preset(self.preset_dir, "Warm", [LEVELS])
        self.assertEqual(self.page.apply_preset_to_all("Warm", run_sync=True), [])
        self.assertEqual(
            self.page._status_label.get_text(), "No file is open in the Edit pane"
        )

    # --- issue #202: a partial-strength film look is kept --------------

    def _open_with_partial_look(self):
        """Open ``a.tiff`` whose sidecar holds a film look at strength 0.5."""
        from studio import filmprofiles
        from studio.recipe import save_sidecar

        look = {
            "op": "film_look",
            "v": 1,
            "profile": filmprofiles.PROFILES[0]["id"],
            "strength": 0.5,
        }
        save_sidecar(self._recipe(look, GRAIN), self.src)
        self.page.open_files([str(self.src)])
        return look

    def test_partial_film_look_saves_unchanged_without_an_edit(self):
        """#202: Save Edited Copy with no change keeps strength 0.5.

        The settings file holds 0.5, and the edited copy is the real
        render of the 0.5 recipe, not of the full-strength look.
        """
        from PIL import Image

        from studio import ops
        from studio.recipe import load_sidecar

        look = self._open_with_partial_look()
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(load_sidecar(self.src)["recipe"].ops, [look, GRAIN])

        with Image.open(self.src) as handle:
            base = handle.convert("RGB")
        with Image.open(result["render"]) as handle:
            saved = handle.convert("RGB").tobytes()
        full = dict(look, strength=1.0)
        self.assertEqual(saved, ops.apply_ops(base, [look, GRAIN])[0].tobytes())
        self.assertNotEqual(saved, ops.apply_ops(base, [full, GRAIN])[0].tobytes())

    def test_partial_film_look_survives_another_edit(self):
        """#202: moving another control leaves the look at strength 0.5."""
        look = self._open_with_partial_look()
        self.page._panel.tools["sharpen"].row.set_value(2.5)
        self.page._on_edit_timer()
        ops = self.page.get_current_recipe().ops
        self.assertIn(look, ops)
        # A new Edit-pane sharpen edit starts brightness-only (#98).
        self.assertIn({"op": "sharpen", "v": 1, "amount": 2.5, "mode": "luminance"}, ops)

    def test_picking_another_look_is_full_strength_and_undo_restores(self):
        """#202 option B: a picked look is at 1.0; Undo brings back 0.5."""
        look = self._open_with_partial_look()
        tool = self.page._panel.tools["film_look"]
        tool.dropdown.set_selected(3)
        self.page._on_edit_timer()
        picked = [op for op in self.page.get_current_recipe().ops
                  if op["op"] == "film_look"]
        self.assertEqual(picked[0]["strength"], 1.0)
        self.assertEqual(picked[0]["profile"], tool.profile_ids[3])
        self.assertTrue(self.page.undo())
        self.assertIn(look, self.page.get_current_recipe().ops)
        self.assertEqual(tool.get_op(), look)

    def test_open_switch_and_save_leave_nothing_to_undo(self):
        """#202: opening, switching files and saving are not undoable edits."""
        self._open_with_partial_look()
        self.page.open_files([str(self.src2)])
        self.page._select_path(str(self.src))
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertFalse(self.page._undo_button.get_sensitive())
        self.assertFalse(self.page.undo())

    def test_flush_without_an_edit_never_pushes(self):
        """#202: with no edit pending, a save keeps the opened recipe as is.

        Even a panel that cannot show some value of the recipe must not
        turn the save into an edit or an undo step.
        """
        from studio.recipe import load_sidecar

        look = self._open_with_partial_look()
        with mock.patch.object(
            self.page._panel, "get_recipe", return_value=self._recipe(LEVELS)
        ):
            result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(load_sidecar(self.src)["recipe"].ops, [look, GRAIN])
        self.assertFalse(self.page.undo())

    def test_apply_unknown_preset_reports(self):
        """A missing preset fails in the status line, never a crash."""
        self.page.open_files([str(self.src)])
        self.assertEqual(self.page.apply_preset_to_all("Gone", run_sync=True), [])
        self.assertIn("not found", self.page._status_label.get_text())


if __name__ == "__main__":
    unittest.main()
