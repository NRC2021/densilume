"""Issue #91 — ``Saved profiles`` in the Adjustments panel, and own looks.

GUI tests (skipped without a display), driven through the controls a
person uses. Every folder is a scratch one, never the real ``~/.config``,
and the system's file chooser is replaced by a stand-in. Covers: saving
the negative conversion or the film look, using a saved one as one
change, the photographer's own looks in the ``Film profile`` list (also
one this computer has no file for), import, export and delete, both
windows, and that an error is shown and changes nothing.

Issue: https://github.com/NRC2021/densilume/issues/91

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_profiles_row -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import filmprofiles, profile_files  # noqa: E402
from studio import recipe as recipes  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

INVERT = {
    "op": "invert", "v": 1, "base_rgb": [221.5, 141.0, 98.3],
    "density_min": [0.05, 0.06, 0.07], "density_max": [1.31, 1.42, 1.53], "gamma": 1.15,
}
LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
CURVES = {"op": "curves", "v": 1, "master": [[0, 0], [96, 110], [255, 255]]}
PORTRA = {"op": "film_look", "v": 1, "profile": "portra-400", "strength": 0.6}
SETTINGS = {"film": "color", "base_rgb": [240, 210, 180], "contrast": 1.2, "warmth": 0.6}


def _gtk_available():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def look_document(name="Evening", **settings):
    return {
        "schema": "lumenosity.profile/1", "id": "user-shared", "name": name,
        "kind": "look", "version": 2, "contributor": "A. Photographer",
        "note": "matched by eye — not manufacturer data",
        "settings": {**SETTINGS, **settings},
    }


class FakeFileDialog:
    """Stands in for the system's file chooser: always chooses ``path``."""

    path = None

    def __init__(self, title):
        self.name = None

    def set_filters(self, filters):
        pass

    def set_initial_name(self, name):
        self.name = name

    def open(self, _window, _cancellable, on_done):
        on_done(self, None)

    def save(self, _window, _cancellable, on_done):
        type(self).offered_name = self.name
        on_done(self, None)

    def open_finish(self, _result):
        from gi.repository import Gio

        return Gio.File.new_for_path(str(self.path))

    save_finish = open_finish


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ProfilesCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gi.repository import Adw, Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI tests: {exc}")
        Adw.init()

    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-profiles-row-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.folder = self.tmp / "profiles"

    def make_panel(self, *ops):
        """An Adjustments panel on screen, showing ``ops``; counts its changes."""
        from gi.repository import Adw, Gtk

        from studio.ui.adjust_panel import AdjustmentPanel

        panel = AdjustmentPanel(profiles_dir=self.folder)
        panel.set_recipe(Recipe(ops=list(ops)))
        panel.changes = []
        panel.connect("changed", lambda _panel: panel.changes.append(panel.get_recipe().ops))
        window = Adw.Window(content=Gtk.ScrolledWindow(child=panel))
        window.set_default_size(700, 900)
        window.present()
        self.addCleanup(window.destroy)
        gui_harness.wait_until(panel.get_mapped)
        return panel

    def click_menu(self, panel, label):
        """Open ``Profiles`` and click ``label``, once no dialog is in the way."""
        self.assertTrue(gui_harness.wait_until(lambda: not self.list_dialogs(panel)))
        gui_harness.click(gui_harness.find(panel, "button", "Profiles", None))
        gui_harness.click(self.find_button(panel, label))

    @staticmethod
    def find_button(root, label):
        from gi.repository import Gtk

        return next(
            widget for widget in gui_harness.walk(root)
            if isinstance(widget, Gtk.Button) and widget.get_label() == label
        )

    @staticmethod
    def list_dialogs(panel):
        from gi.repository import Adw

        return [
            widget for widget in gui_harness.walk(panel.get_root())
            if isinstance(widget, Adw.AlertDialog)
        ]

    def find_dialog(self, panel):
        """The one open dialog, once it has finished opening."""
        (dialog,) = self.list_dialogs(panel)
        child = dialog.get_extra_child()
        self.assertTrue(gui_harness.wait_until(lambda: gui_harness.is_reachable(child)))
        return dialog

    def fill_in(self, panel, **values):
        """Set the open dialog's rows by title, then return the dialog."""
        from gi.repository import Adw

        dialog = self.find_dialog(panel)
        rows = {
            row.get_title(): row
            for row in gui_harness.walk(dialog) if isinstance(row, Adw.PreferencesRow)
        }
        for title, value in values.items():
            gui_harness.set_value(rows[title.replace("_", " ")], value)
        return dialog

    def says(self, panel):
        return panel.profiles_row.get_subtitle()

    def list_own(self):
        return [profile for _path, profile in profile_files.list_profiles(self.folder)]

    def list_looks(self, panel):
        """The texts of the ``Film profile`` list."""
        model = panel.tools["film_look"].dropdown.get_model()
        return [model.get_string(index) for index in range(model.get_n_items())]

    def choose_look(self, panel, name):
        gui_harness.set_value(
            panel.tools["film_look"].dropdown, self.list_looks(panel).index(name)
        )

    def write(self, document, name="shared.json"):
        path = self.tmp / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return path


class SaveAndUseTests(ProfilesCase):
    def test_the_conversion_is_saved_and_used_on_another_picture_as_one_change(self):
        panel = self.make_panel(INVERT, LEVELS, CURVES)
        self.click_menu(panel, "Save as Profile…")
        dialog = self.fill_in(panel, Profile_name="Lab roll")
        gui_harness.click(self.find_button(dialog, "Save"))
        self.assertEqual(self.says(panel), 'Saved "Lab roll", version 1')
        (saved,) = self.list_own()
        self.assertEqual((saved["kind"], saved["contributor"]), ("inversion", ""))
        self.assertEqual(saved["note"], profile_files.DEFAULT_NOTE)
        self.assertEqual(panel.changes, [])

        other = self.make_panel({**LEVELS, "black": 33})
        self.click_menu(other, "Lab roll — negative conversion")
        self.assertEqual(self.says(other), 'Set from "Lab roll"')
        self.assertEqual(len(other.changes), 1)
        self.assertEqual(
            other.changes[0],
            Recipe(ops=[INVERT, {**LEVELS, "black": 33}, CURVES]).ops,
        )

    def test_a_look_is_saved_with_its_strength_and_joins_the_list(self):
        panel = self.make_panel(INVERT, PORTRA)
        self.click_menu(panel, "Save as Profile…")
        dialog = self.fill_in(
            panel, What_to_save=0, Profile_name="Soft Portra",
            **{"Made by (optional)": "Luz"},
        )
        gui_harness.click(self.find_button(dialog, "Save"))
        (saved,) = self.list_own()
        self.assertEqual((saved["kind"], saved["contributor"]), ("look", "Luz"))
        self.assertEqual(saved["settings"]["strength"], 0.6)
        self.assertEqual(self.list_looks(panel)[-1], "Soft Portra")

        self.choose_look(panel, "Soft Portra")
        (_invert, look) = panel.get_recipe().ops
        self.assertEqual((look["profile"], look["strength"]), ("user-soft-portra", 1.0))
        picture = Image.linear_gradient("L").convert("RGB")
        self.assertEqual(
            filmprofiles.apply_look(picture, look["look"]).tobytes(),
            filmprofiles.apply_profile(picture, "portra-400", 0.6).tobytes(),
        )

    def test_cancel_saves_nothing(self):
        panel = self.make_panel(INVERT)
        self.click_menu(panel, "Save as Profile…")
        dialog = self.fill_in(panel, Profile_name="Lab roll")
        gui_harness.click(self.find_button(dialog, "Cancel"))
        self.assertFalse(self.folder.exists())

    def test_replacing_a_profile_asks_first(self):
        panel = self.make_panel(INVERT)
        panel.profiles_row.save_profile("inversion", "Lab roll")
        (path,) = self.folder.iterdir()
        before = path.read_bytes()
        panel.set_recipe(Recipe(ops=[{**INVERT, "gamma": 2.0}]))
        for answer, version, gamma in (("Cancel", 1, 1.15), ("Replace", 2, 2.0)):
            with self.subTest(answer=answer):
                self.click_menu(panel, "Save as Profile…")
                save_dialog = self.fill_in(panel, Profile_name="lab ROLL")
                gui_harness.click(self.find_button(save_dialog, "Save"))
                self.assertEqual(path.read_bytes(), before)
                self.assertTrue(gui_harness.wait_until(
                    lambda: self.list_dialogs(panel) not in ([], [save_dialog])
                    and len(self.list_dialogs(panel)) == 1
                ))
                (question,) = self.list_dialogs(panel)
                self.assertEqual(question.get_heading(), 'Replace profile "Lab roll"?')
                self.assertIn("version 2", question.get_body())
                self.assertEqual(question.get_default_response(), question.get_close_response())
                button = self.find_button(question, answer)
                gui_harness.wait_until(lambda: gui_harness.is_reachable(button))
                gui_harness.click(button)
                (saved,) = self.list_own()
                self.assertEqual((saved["version"], saved["settings"]["gamma"]), (version, gamma))
        self.assertEqual(self.says(panel), 'Saved "lab ROLL", version 2')

    def test_with_nothing_to_save_it_says_what_to_do(self):
        panel = self.make_panel(LEVELS)
        self.click_menu(panel, "Save as Profile…")
        self.assertIn("turn on Negative conversion", self.says(panel))

    def test_a_refused_save_is_explained_and_changes_nothing(self):
        panel = self.make_panel(INVERT)
        for name, reason in (("", "must not be empty"), ("Portra 400", "comes with Lumenosity")):
            with self.subTest(name=name):
                self.assertFalse(panel.profiles_row.save_profile("inversion", name))
                self.assertIn(reason, self.says(panel))
        self.assertEqual(self.list_own(), [])

    def test_a_conversion_is_refused_on_a_grey_file(self):
        self.make_panel(INVERT).profiles_row.save_profile("inversion", "Lab roll")
        panel = self.make_panel(LEVELS)
        panel.set_single_band(True)
        self.click_menu(panel, "Lab roll — negative conversion")
        self.assertIn("one grey channel", self.says(panel))
        self.assertEqual(panel.changes, [])
        self.assertEqual(panel.get_recipe().ops, Recipe(ops=[LEVELS]).ops)

    def test_the_row_is_for_expert_mode(self):
        panel = self.make_panel()
        self.assertTrue(gui_harness.is_reachable(panel.profiles_row))
        panel.set_mode("beginner")
        self.assertFalse(gui_harness.is_reachable(panel.profiles_row))


class ShareTests(ProfilesCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch("studio.ui.profiles_row.Gtk.FileDialog", FakeFileDialog)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_import_adds_the_look_and_names_that_look_like_markup_stay_text(self):
        panel = self.make_panel()
        FakeFileDialog.path = self.write(look_document("<b>B&W</b> _x"))
        self.click_menu(panel, "Import Profile…")
        self.assertEqual(self.says(panel), 'Imported "<b>B&W</b> _x"')
        self.assertIn(self.says(panel), gui_harness.visible_texts(panel.profiles_row))
        self.assertEqual(self.list_looks(panel)[-1], "<b>B&W</b> _x")
        self.click_menu(panel, "<b>B&W</b> _x — film look")
        self.assertEqual(len(panel.changes), 1)
        self.click_menu(panel, "Import Profile…")
        self.assertIn("You already have", self.says(panel))
        self.assertEqual(len(self.list_own()), 1)

    def test_a_bad_file_is_explained_and_nothing_changes(self):
        panel = self.make_panel()
        FakeFileDialog.path = self.write({**look_document(), "note": ""})
        self.click_menu(panel, "Import Profile…")
        self.assertIn("note must not be empty", self.says(panel))
        self.assertEqual((self.list_own(), panel.changes), ([], []))

    def test_export_offers_own_and_shipped_profiles(self):
        panel = self.make_panel()
        panel.profiles_row.import_profile(self.write(look_document()))
        for index, name in enumerate(("Evening", filmprofiles.PROFILES[0]["name"])):
            with self.subTest(name=name):
                FakeFileDialog.path = self.tmp / f"out-{index}.json"
                self.click_menu(panel, "Export Profile…")
                dialog = self.fill_in(panel, Profile=index)
                gui_harness.click(self.find_button(dialog, "Export…"))
                written = profile_files.load_profile(FakeFileDialog.path)
                self.assertEqual(written["name"], name)
                self.assertEqual(FakeFileDialog.offered_name, f"{written['id']}.json")
                self.assertIn(f"out-{index}.json", self.says(panel))

    def test_delete_asks_and_leaves_edited_pictures_alone(self):
        panel = self.make_panel()
        self.click_menu(panel, "Delete Profile…")
        self.assertIn("no profiles of your own", self.says(panel))
        for name in ("Dawn", "Dusk"):
            panel.profiles_row.import_profile(self.write(look_document(name)))
        self.choose_look(panel, "Dusk")
        before = panel.get_recipe().ops
        self.click_menu(panel, "Delete Profile…")
        dialog = self.fill_in(panel, Profile=1)
        self.assertEqual(dialog.get_heading(), 'Delete profile "Dusk"?')
        gui_harness.click(self.find_button(dialog, "Delete"))
        self.assertEqual([profile["name"] for profile in self.list_own()], ["Dawn"])
        self.assertEqual(panel.get_recipe().ops, before)
        self.assertEqual(self.list_looks(panel)[-2:], ["Dawn", "Dusk (from this file)"])
        self.assertEqual(len(panel.changes), 1)  # choosing it, not deleting it


class LookListTests(ProfilesCase):
    def look_step(self, **settings):
        (step,) = profile_files.get_profile_ops(look_document(**settings))
        return step

    def test_a_look_this_computer_has_no_file_for_is_shown_and_kept(self):
        step = {**self.look_step(), "strength": 0.4}
        panel = self.make_panel(step)
        self.assertEqual(self.list_looks(panel)[-1], "Evening (from this file)")
        self.assertEqual(panel.get_recipe().ops, Recipe(ops=[step]).ops)
        self.assertIn("own look", panel.tools["film_look"].row.get_subtitle())
        panel.set_recipe(Recipe())
        self.assertNotIn("Evening (from this file)", self.list_looks(panel))
        self.assertIn("Inspired by stock", panel.tools["film_look"].row.get_subtitle())

    def test_a_look_changed_since_keeps_the_pictures_own_values(self):
        panel = self.make_panel(self.look_step(warmth=-0.2))
        panel.profiles_row.import_profile(self.write(look_document()))
        self.assertEqual(
            self.list_looks(panel)[-2:], ["Evening", "Evening (from this file)"]
        )
        self.assertEqual(panel.get_recipe().ops[0]["look"]["warmth"], -0.2)
        self.assertEqual(panel.changes, [])

    def test_another_windows_profile_shows_when_this_window_is_used_again(self):
        panel, other = self.make_panel(), self.make_panel()
        other.profiles_row.import_profile(self.write(look_document()))
        self.assertNotIn("Evening", self.list_looks(panel))
        panel.get_root().set_visible(False)
        panel.get_root().present()
        self.assertTrue(
            gui_harness.wait_until(lambda: "Evening" in self.list_looks(panel))
        )


class WindowTests(ProfilesCase):
    """The two windows: one undo step, and a scan that applies the look."""

    def setUp(self):
        super().setUp()
        profile_files.import_profile(self.folder, self.write(look_document()))
        self.picture = self.tmp / "picture.tiff"
        Image.linear_gradient("L").convert("RGB").save(self.picture)
        self.original = self.picture.read_bytes()

    def test_edit_pane_undoes_a_profile_in_one_step_and_reopens_it(self):
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.edit_page import EditPage

        page = EditPage(presets_dir=self.tmp / "presets", profiles_dir=self.folder)
        panel = gui_harness.find_instance(page, AdjustmentPanel)
        page.open_files([str(self.picture)])
        self.assertTrue(gui_harness.wait_until(lambda: page.get_current_base() is not None))
        (profile,) = panel.profiles_row.list_own_profiles()
        self.assertTrue(panel.profiles_row.apply_profile(profile))
        applied = panel.get_recipe().ops
        self.assertEqual(applied, Recipe(ops=profile_files.get_profile_ops(profile)).ops)
        self.assertTrue(page.undo())
        self.assertEqual(panel.get_recipe().ops, [])
        self.assertTrue(page.redo())
        self.assertEqual(panel.get_recipe().ops, applied)
        self.assertEqual(self.picture.read_bytes(), self.original)

    def test_preview_window_stores_the_look_on_the_exposure(self):
        from studio.settings import Settings
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.preview_canvas import PreviewCanvas
        from studio.ui.preview_window import PreviewWindow

        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            presets_dir=self.tmp / "presets", profiles_dir=self.folder,
        )
        self.addCleanup(window.destroy)
        with mock.patch("studio.framedetect.detect_frames", return_value={"frames": []}):
            window.show_preview({
                "width": 256, "height": 256, "dpi": (25.4, 25.4),
                "output_path": str(self.picture),
            })
        canvas = gui_harness.find_instance(window, PreviewCanvas)
        panel = gui_harness.find_instance(window, AdjustmentPanel)
        canvas.set_exposures([])
        canvas.add_exposure_px((10, 10, 90, 90))
        canvas.add_exposure_px((100, 100, 200, 200))
        exposure = canvas.selected_exposure()
        (profile,) = panel.profiles_row.list_own_profiles()
        self.assertTrue(panel.profiles_row.apply_profile(profile))
        expected = Recipe(ops=profile_files.get_profile_ops(profile)).ops
        self.assertEqual(recipes.exposure_full_recipe(exposure).ops, expected)

        first, second = canvas.exposures
        self.assertIsNone(first["profile"])
        canvas.set_selected(0)
        self.assertEqual(panel.get_recipe().ops, [])
        canvas.set_selected(1)
        self.assertEqual(panel.get_recipe().ops, expected)
        self.assertEqual(self.picture.read_bytes(), self.original)


if __name__ == "__main__":
    unittest.main()
