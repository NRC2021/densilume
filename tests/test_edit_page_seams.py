"""Edit-page extension seams — ``studio/ui/edit_page.py`` (issue #75).

GUI tests (skipped without a display, like ``tests/test_edit_page.py``).
The extension loader, the opener routing and the public extension API
are exercised with fake extension modules and fake edit targets;
``render_proxy`` is stubbed so no test waits on rendering, and saves run
with ``run_sync=True``. Every test builds its own source TIFF and
asserts its bytes are unchanged afterwards — originals are never
modified. No scanner and no installed converter is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_edit_page_seams -v
"""

import contextlib
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
GRAIN = {"op": "grain", "v": 1, "strength": 2}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-edit-seams-", dir=_SCRATCH_BASE)).resolve()


class EditPageSeamTests(unittest.TestCase):
    """EditPage extension seams (skips without a display)."""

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

        from studio.recipe import Recipe
        from studio.ui import edit_page as edit_page_module
        from studio.ui.edit_page import EditPage

        self.Recipe = Recipe
        self.edit_page = edit_page_module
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
        # Opening a file loads it on a worker thread: let that land here,
        # never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = self._new_page()

    def tearDown(self):
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def _new_page(self):
        return self.EditPage(presets_dir=self.preset_dir)

    def _recipe(self, *ops):
        return self.Recipe(ops=list(ops))

    def _target(self, **fields):
        """An ``edit_io.EditTarget`` once S3 lands, a stand-in before it."""
        from studio import edit_io

        target_class = getattr(edit_io, "EditTarget", None)
        if target_class is not None:
            return target_class(**fields)
        return types.SimpleNamespace(**fields)

    # --- _load_extensions ------------------------------------------------

    def test_extension_module_is_attached(self):
        """A fake module in sys.modules gets attach_to_edit_page(page)."""
        calls = []
        module = types.ModuleType("fake_edit_ext")
        module.attach_to_edit_page = calls.append
        with mock.patch.object(self.edit_page, "EXTENSION_MODULES", ("fake_edit_ext",)):
            with mock.patch.dict(sys.modules, {"fake_edit_ext": module}):
                page = self._new_page()
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0], page)

    def test_missing_extension_module_is_skipped(self):
        """A module that is not installed is skipped; the rest still run."""
        calls = []
        plain = types.ModuleType("fake_edit_ext_plain")  # no attach_to_edit_page
        attached = types.ModuleType("fake_edit_ext_after")
        attached.attach_to_edit_page = calls.append
        names = (
            "studio.ui._s4_no_such_extension",
            "fake_edit_ext_plain",
            "fake_edit_ext_after",
        )
        with mock.patch.object(self.edit_page, "EXTENSION_MODULES", names):
            with mock.patch.dict(
                sys.modules,
                {"fake_edit_ext_plain": plain, "fake_edit_ext_after": attached},
            ):
                page = self._new_page()
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0], page)

    def test_raising_attach_keeps_the_page_working(self):
        """An attach_to_edit_page that raises is printed to stderr, not fatal."""

        def boom(page):
            raise RuntimeError("extension attach exploded")

        module = types.ModuleType("fake_edit_ext_bad")
        module.attach_to_edit_page = boom
        stderr = io.StringIO()
        with mock.patch.object(
            self.edit_page, "EXTENSION_MODULES", ("fake_edit_ext_bad",)
        ):
            with mock.patch.dict(sys.modules, {"fake_edit_ext_bad": module}):
                with contextlib.redirect_stderr(stderr):
                    page = self._new_page()
        self.assertIn("extension attach exploded", stderr.getvalue())
        self.assertEqual(page.open_files([str(self.src)]), 1)
        self.assertEqual(page.get_current_path(), str(self.src))

    def test_other_import_errors_are_not_swallowed(self):
        """Only a missing extension module itself is ignored (issue #75)."""
        other = ModuleNotFoundError(
            "No module named 'other.dependency'", name="other.dependency"
        )
        with mock.patch.object(self.edit_page, "EXTENSION_MODULES", ("fake_edit_ext",)):
            with mock.patch.object(
                self.edit_page.importlib, "import_module", side_effect=other
            ):
                with self.assertRaises(ModuleNotFoundError):
                    self.page._load_extensions()

    # --- commit_recipe ---------------------------------------------------

    def test_commit_recipe_is_one_undo_step(self):
        """commit_recipe lands as exactly one undoable settings step."""
        self.assertFalse(self.page.commit_recipe(self._recipe(GRAIN)))
        self.page.open_files([str(self.src)])
        initial = self.page.get_current_recipe().to_dict()
        self.assertTrue(self.page.commit_recipe(self._recipe(GRAIN)))
        self.assertEqual(self.page.get_current_recipe().ops, [GRAIN])
        self.assertTrue(self.page.undo())
        self.assertEqual(self.page.get_current_recipe().to_dict(), initial)
        self.assertFalse(self.page.undo())  # exactly one step was pushed
        self.assertTrue(self.page.redo())
        self.assertEqual(self.page.get_current_recipe().ops, [GRAIN])

    # --- openers + targets ----------------------------------------------

    def test_opener_sees_folders_and_non_tiffs_first(self):
        """Registered openers get every path before the TIFF fallback."""
        folder = self.tmp / "pack"
        folder.mkdir()
        png = self.tmp / "note.png"
        targets = []

        def opener(path):
            target = self._target(
                image_path=str(self.src),
                recipe=self._recipe(),
                note=None,
                kind="archive",
                label=None,
                save=None,
            )
            targets.append(target)
            return target

        seen = mock.Mock(side_effect=opener)
        self.page.register_opener(seen, ("*.png", "*.pack"), "Archives")
        self.assertEqual(self.page.open_files([str(folder), str(png)]), 2)
        self.assertEqual(
            [call.args[0] for call in seen.call_args_list],
            [Path(str(folder)), Path(str(png))],
        )
        self.assertEqual(self.page.get_current_path(), str(folder))
        self.assertIs(self.page._docs[str(png)]["target"], targets[1])

    def test_opener_target_is_saved_through_its_own_save(self):
        """save_current goes through the target's own save callback."""
        saves = []

        def save(recipe):
            saves.append(recipe)
            return {
                "ok": True,
                "render": str(self.tmp / "custom.tiff"),
                "sidecar": None,
                "message": "",
            }

        target = self._target(
            image_path=str(self.src),
            recipe=self._recipe(),
            note=None,
            kind="file",
            label=None,
            save=save,
        )
        self.page.register_opener(lambda path: target, ("*.tiff",), "My scans")
        self.assertEqual(self.page.open_files([str(self.src)]), 1)
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["render"], str(self.tmp / "custom.tiff"))
        self.assertEqual(len(saves), 1)
        self.assertFalse((self.tmp / "a_edited.tiff").exists())

    def test_batch_skips_and_counts_non_file_targets(self):
        """The batch skips archive targets and says how many it skipped."""
        from studio import presets

        saves = []

        def save(recipe):
            saves.append(recipe)
            return {"ok": True, "render": None, "sidecar": None, "message": ""}

        archive = self._target(
            image_path=str(self.src2),
            recipe=self._recipe(),
            note=None,
            kind="archive",
            label="pack",
            save=save,
        )
        self.page.register_opener(
            lambda path: archive if str(path).endswith(".pack") else None,
            ("*.pack",),
            "Raw packs",
        )
        pack = self.tmp / "one.pack"
        pack.write_bytes(b"stub")
        presets.save_preset(self.preset_dir, "Warm", [LEVELS])
        self.assertEqual(self.page.open_files([str(self.src), str(pack)]), 2)
        results = self.page.apply_preset_to_all("Warm", run_sync=True)
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results[0]["message"])
        self.assertEqual(saves, [])
        self.assertTrue((self.tmp / "a_edited.tiff").is_file())
        self.assertEqual(
            self.page._status_label.get_text(),
            'Preset "Warm": 1 of 1 files saved; 1 archive(s) skipped',
        )

    # --- the rest of the public API --------------------------------------

    def test_focus_tool_delegates_to_the_panel(self):
        """focus_tool forwards to the panel and returns its answer."""
        focus = mock.Mock(side_effect=lambda op_id: op_id == "levels")
        with mock.patch.object(self.page._panel, "focus_tool", focus, create=True):
            self.assertTrue(self.page.focus_tool("levels"))
            self.assertFalse(self.page.focus_tool("grain"))
        self.assertEqual(
            [call.args[0] for call in focus.call_args_list], ["levels", "grain"]
        )

    def test_widgets_land_in_their_slots(self):
        """A canvas tool goes after the view toggles; a header above the toolbar."""
        tool = self.Gtk.Button(label="Ext tool")
        self.page.add_canvas_tool(tool)
        self.assertIs(self.page._canvas_toolbar.get_last_child(), tool)
        header = self.Gtk.Label(label="Ext header")
        self.page.add_header_widget(header)
        self.assertIs(self.page._header_slot.get_first_child(), header)
        column = self.page._toolbar.get_parent()
        order = []
        child = column.get_first_child()
        while child is not None:
            order.append(child)
            child = child.get_next_sibling()
        self.assertLess(
            order.index(self.page._header_slot), order.index(self.page._toolbar)
        )

    def test_current_changed_callback_fires_on_every_switch(self):
        """add_current_changed_callback sees every file switch."""
        seen = []
        self.page.add_current_changed_callback(seen.append)
        self.page.open_files([str(self.src)])
        self.page.open_files([str(self.src2)])
        self.assertEqual(seen, [str(self.src), str(self.src2)])
        self.page._select_path(str(self.src))
        self.assertEqual(seen, [str(self.src), str(self.src2), str(self.src)])


if __name__ == "__main__":
    unittest.main()
