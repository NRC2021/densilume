"""Issue #304 — presets and archives saved by a newer version are kept and named.

#159 taught the Edit pane and the Preview window to say "saved by a newer
version" for a settings file whose only problem is an op this build does not
have. This module covers the three places #159 left behind:

- presets: a newer preset is listed and marked, never applied, and a save
  under its name keeps the old file as a backup and names it;
- raw archives: a newer archived recipe opens with the Edit pane's wording
  instead of "failed its checksum check";
- the Queue pane's ``Settings File…``: a newer file gets the same wording.

Issue #358 adds a fourth case: a preset whose only problem is a setting this
build does not know, on a tool and tool version it does know (the op-version
rule of #305 lets a new optional setting arrive without a new version). It is
listed, marked, refused and backed up exactly like the others; a bad value for
a setting this build DOES know still makes the preset broken.

A recipe that is really damaged keeps today's messages. Every test points the
presets folder, HOME and XDG_CONFIG_HOME at a scratch folder, and the module
refuses to run if the real presets folder could be reached.

Issues: https://github.com/NRC2021/densilume/issues/304 and
https://github.com/NRC2021/densilume/issues/358

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_newer_presets_archives -v
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

from studio import ops as oplib  # noqa: E402
from studio import presets  # noqa: E402
from studio import recipe as recipes  # noqa: E402
from studio.export import MANIFEST_NAME, compute_checksums  # noqa: E402
from studio.raw_archive import (  # noqa: E402
    export_raw_archive,
    open_archive,
    verify_archive,
)
from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402
from tests.test_raw_archive_ui import _GuiMixin, snapshot_tree  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
#: An op a newer build might have, and this one has never heard of.
FUTURE_OP = {"op": "film_grain_v9", "v": 1, "amount": 3}
#: A setting a newer build added to a tool this build has (issue #358).
NEW_SETTING = {"a_new_setting": 2.0}
NEWER_TEXT = "saved by a newer version"

_REAL_PRESETS_DIR = Path.home() / ".config" / "lumenosity" / "presets"
_ENV_PATCH = None
_HOME = None


def setUpModule():
    """HOME and XDG_CONFIG_HOME point at a scratch folder for the whole module."""
    global _ENV_PATCH, _HOME
    _HOME = Path(tempfile.mkdtemp(prefix="pn-newer-home-", dir=_SCRATCH_BASE)).resolve()
    _ENV_PATCH = mock.patch.dict(
        os.environ, {"HOME": str(_HOME), "XDG_CONFIG_HOME": str(_HOME / ".config")}
    )
    _ENV_PATCH.start()
    # The default folder now resolves inside the scratch HOME, never the real one.
    if presets.default_presets_dir() != _HOME / ".config" / "lumenosity" / "presets":
        raise RuntimeError("the presets folder is not isolated from the real HOME")


def tearDownModule():
    _ENV_PATCH.stop()
    shutil.rmtree(_HOME, ignore_errors=True)


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-newer-presets-", dir=_SCRATCH_BASE)).resolve()


def _plain(op_id):
    """A valid op of ``op_id`` at its default settings."""
    module = oplib.REGISTRY[op_id]
    return {"op": op_id, "v": module.VERSION, **module.validate({})}


def write_newer_preset(directory, name="Future Look", ops=None):
    """A preset file a newer build wrote: valid, but with an op this build lacks."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / presets.preset_filename(name)
    payload = {
        "schema": presets.SCHEMA,
        "name": name,
        "ops": ops if ops is not None else [LEVELS, FUTURE_OP],
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def write_newer_preset_file(directory, file_name, name="Warm"):
    """A newer preset whose FILE name does not match its ``name`` field.

    The kind of file River's QA step makes by hand: dropped into the
    presets folder under any file name.
    """
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / file_name
    payload = {"schema": presets.SCHEMA, "name": name, "ops": [LEVELS, FUTURE_OP]}
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


class IsolationTests(unittest.TestCase):
    """The tests in this module can never reach River's real presets."""

    def test_default_presets_dir_is_the_scratch_home(self):
        default = presets.default_presets_dir()
        self.assertEqual(default, _HOME / ".config" / "lumenosity" / "presets")
        self.assertNotEqual(default, _REAL_PRESETS_DIR)


class NewerPresetListTests(unittest.TestCase):
    """A newer preset is listed and marked, never skipped."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_a_newer_preset_is_listed_and_marked(self):
        presets.save_preset(self.dir, "Warm", [LEVELS])
        write_newer_preset(self.dir, "Future Look")
        self.assertEqual(presets.list_presets(self.dir), ["Future Look", "Warm"])
        entries = presets.list_preset_entries(self.dir)
        self.assertEqual(
            [(entry["name"], entry["newer"]) for entry in entries],
            [("Future Look", True), ("Warm", False)],
        )
        self.assertIn(NEWER_TEXT, presets.preset_label(entries[0]))
        self.assertTrue(presets.preset_label(entries[0]).startswith("Future Look"))
        self.assertEqual(presets.preset_label(entries[1]), "Warm")

    def test_loading_a_newer_preset_says_so(self):
        write_newer_preset(self.dir, "Future Look")
        with self.assertRaises(recipes.NewerRecipeError) as caught:
            presets.load_preset(self.dir, "Future Look")
        self.assertIn(NEWER_TEXT, str(caught.exception))
        self.assertIn("Future Look", str(caught.exception))
        self.assertNotIn("unknown op", str(caught.exception))

    def test_a_newer_op_version_counts_as_newer_too(self):
        write_newer_preset(self.dir, "Future Look", ops=[dict(LEVELS, v=99)])
        self.assertTrue(presets.list_preset_entries(self.dir)[0]["newer"])

    def test_each_entry_acts_on_its_own_file(self):
        """A newer file whose file name differs from its name loads as newer."""
        newer = write_newer_preset_file(self.dir, "future-test.json", name="Warm")
        plain = presets.save_preset(self.dir, "Warm", [GRAIN])
        entries = presets.list_preset_entries(self.dir)
        # Equal names sort by file name ("Warm.json" before "future-test.json").
        self.assertEqual(
            [(entry["name"], entry["newer"], entry["file"]) for entry in entries],
            [("Warm", False, plain.name), ("Warm", True, newer.name)],
        )
        with self.assertRaises(recipes.NewerRecipeError) as caught:
            presets.load_preset(self.dir, "Warm", file=entries[1]["file"])
        self.assertIn(NEWER_TEXT, str(caught.exception))
        self.assertEqual(
            presets.load_preset(self.dir, "Warm", file=entries[0]["file"])["ops"],
            [GRAIN],
        )
        self.assertTrue(presets.delete_preset(self.dir, "Warm", file=entries[1]["file"]))
        self.assertFalse(newer.exists())
        self.assertTrue(plain.exists())

    def test_an_entry_file_outside_the_folder_is_refused(self):
        for bad in ("../Warm.json", "/tmp/Warm.json", "Warm.txt", "", ".."):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    presets.load_preset(self.dir, "Warm", file=bad)
                with self.assertRaises(ValueError):
                    presets.delete_preset(self.dir, "Warm", file=bad)

    def test_a_damaged_preset_is_still_skipped(self):
        """Assumption 2: damage keeps today's behaviour."""
        (self.dir / "broken.json").write_text("{not json", encoding="utf-8")
        write_newer_preset(
            self.dir, "Both", ops=[dict(LEVELS, black=-5), FUTURE_OP]
        )
        self.assertEqual(presets.list_presets(self.dir), [])
        self.assertEqual(presets.list_preset_entries(self.dir), [])
        with self.assertRaises(ValueError) as caught:
            presets.load_preset(self.dir, "Both")
        self.assertNotIsInstance(caught.exception, recipes.NewerRecipeError)


class NewerPresetSaveTests(unittest.TestCase):
    """A save never replaces a newer preset without keeping it."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.dir, True)

    def _others(self, kept):
        return [p for p in sorted(self.dir.iterdir()) if p != kept]

    def test_saving_under_a_newer_presets_name_keeps_it_as_a_backup(self):
        original = write_newer_preset(self.dir, "Future Look")
        original_bytes = original.read_bytes()
        path = presets.save_preset(self.dir, "Future Look", [GRAIN])
        self.assertEqual(path, original)
        self.assertEqual(presets.load_preset(self.dir, "Future Look")["ops"], [GRAIN])
        backups = self._others(path)
        self.assertEqual(len(backups), 1, backups)
        self.assertEqual(backups[0].read_bytes(), original_bytes)
        self.assertIn("newer", backups[0].name)
        # The backup is a file, not a preset: the list shows one entry only.
        self.assertEqual(presets.list_presets(self.dir), ["Future Look"])

    def test_the_backup_is_named_to_the_caller(self):
        original = write_newer_preset(self.dir, "Future Look")
        original_bytes = original.read_bytes()
        path, backup = presets.save_preset_keeping(self.dir, "Future Look", [GRAIN])
        self.assertEqual(path, original)
        self.assertEqual(backup.parent, self.dir)
        self.assertEqual(backup.read_bytes(), original_bytes)

    def test_a_second_newer_save_never_overwrites_the_first_backup(self):
        original = write_newer_preset(self.dir, "Future Look")
        first_bytes = original.read_bytes()
        _path, first = presets.save_preset_keeping(self.dir, "Future Look", [GRAIN])
        write_newer_preset(self.dir, "Future Look", ops=[GRAIN, FUTURE_OP])
        second_bytes = (self.dir / "Future-Look.json").read_bytes()
        _path, second = presets.save_preset_keeping(self.dir, "Future Look", [LEVELS])
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_bytes(), first_bytes)
        self.assertEqual(second.read_bytes(), second_bytes)

    def test_a_save_over_a_normal_preset_makes_no_backup(self):
        presets.save_preset(self.dir, "Warm", [LEVELS])
        _path, backup = presets.save_preset_keeping(self.dir, "Warm", [GRAIN])
        self.assertIsNone(backup)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["Warm.json"])

    def test_a_different_name_for_the_same_file_is_refused(self):
        """Two names, one file name: refused, the newer file untouched (as #199)."""
        original = write_newer_preset(self.dir, "B&W punchy")
        before = original.read_bytes()
        with self.assertRaises(ValueError) as caught:
            presets.save_preset(self.dir, "B/W punchy", [GRAIN])
        self.assertIn("similar name", str(caught.exception))
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual([p.name for p in self.dir.iterdir()], [original.name])

    def test_a_failed_backup_leaves_the_newer_file_in_place(self):
        original = write_newer_preset(self.dir, "Future Look")
        before = original.read_bytes()
        with mock.patch.object(presets, "_keep_backup", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                presets.save_preset(self.dir, "Future Look", [GRAIN])
        self.assertEqual(original.read_bytes(), before)

    def test_a_damaged_preset_is_replaced_as_before(self):
        """Assumption 2: only the newer kind gets a backup."""
        path = self.dir / "Same.json"
        path.write_text("{not json", encoding="utf-8")
        _path, backup = presets.save_preset_keeping(self.dir, "Same", [GRAIN])
        self.assertIsNone(backup)
        self.assertEqual(presets.load_preset(self.dir, "Same")["ops"], [GRAIN])
        self.assertEqual([p.name for p in self.dir.iterdir()], ["Same.json"])


class UnknownSettingPresetTests(unittest.TestCase):
    """Issue #358: an unknown setting on a known tool is newer, not broken."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.sharpen = _plain("sharpen")

    def _newer_sharpen(self, name="Future Sharpen", **extra):
        return write_newer_preset(
            self.dir, name, ops=[dict(self.sharpen, **NEW_SETTING, **extra)]
        )

    def test_a_preset_with_an_unknown_setting_is_listed_and_marked(self):
        presets.save_preset(self.dir, "Warm", [LEVELS])
        self._newer_sharpen()
        entries = presets.list_preset_entries(self.dir)
        self.assertEqual(
            [(entry["name"], entry["newer"]) for entry in entries],
            [("Future Sharpen", True), ("Warm", False)],
        )
        self.assertIn(NEWER_TEXT, presets.preset_label(entries[0]))

    def test_applying_it_is_refused_with_the_newer_note(self):
        self._newer_sharpen()
        with self.assertRaises(recipes.NewerRecipeError) as caught:
            presets.load_preset(self.dir, "Future Sharpen")
        self.assertIn(NEWER_TEXT, str(caught.exception))
        self.assertIn("Future Sharpen", str(caught.exception))
        self.assertNotIn("unknown parameter", str(caught.exception))

    def test_every_tool_treats_an_unknown_setting_as_newer(self):
        for op_id, module in oplib.REGISTRY.items():
            with self.subTest(op=op_id):
                params = module.validate({})
                op = {"op": op_id, "v": module.VERSION, **params, **NEW_SETTING}
                path = write_newer_preset(self.dir, f"Future {op_id}", ops=[op])
                entry = presets._inspect(path)
                self.assertEqual(entry, {"name": f"Future {op_id}", "newer": True})

    def test_an_unknown_setting_beside_an_unknown_tool_is_newer(self):
        self._newer_sharpen()
        write_newer_preset(
            self.dir, "Both", ops=[dict(self.sharpen, **NEW_SETTING), FUTURE_OP]
        )
        self.assertTrue(
            all(entry["newer"] for entry in presets.list_preset_entries(self.dir))
        )

    def test_saving_over_it_keeps_the_original_bytes_in_a_backup(self):
        original = self._newer_sharpen()
        original_bytes = original.read_bytes()
        path, backup = presets.save_preset_keeping(self.dir, "Future Sharpen", [GRAIN])
        self.assertEqual(path, original)
        self.assertIsNotNone(backup)
        self.assertEqual(backup.read_bytes(), original_bytes)
        self.assertEqual(presets.load_preset(self.dir, "Future Sharpen")["ops"], [GRAIN])
        self.assertEqual(presets.list_presets(self.dir), ["Future Sharpen"])

    def test_a_bad_value_for_a_known_setting_is_still_broken(self):
        write_newer_preset(
            self.dir, "Bad", ops=[dict(self.sharpen, amount=-5)]
        )
        self.assertEqual(presets.list_preset_entries(self.dir), [])
        with self.assertRaises(ValueError) as caught:
            presets.load_preset(self.dir, "Bad")
        self.assertNotIsInstance(caught.exception, recipes.NewerRecipeError)

    def test_a_bad_known_value_outranks_an_unknown_setting(self):
        """On the same tool, and on another tool in the same preset."""
        cases = {
            "same tool": [dict(self.sharpen, amount=-5, **NEW_SETTING)],
            "other tool": [
                {"op": "grain", "v": 1, "strength": -1},
                dict(self.sharpen, **NEW_SETTING),
            ],
        }
        for label, ops in cases.items():
            with self.subTest(case=label):
                path = write_newer_preset(self.dir, f"Bad {label}", ops=ops)
                self.assertIsNone(presets._inspect(path))
                with self.assertRaises(ValueError) as caught:
                    presets.load_preset(self.dir, f"Bad {label}")
                self.assertNotIsInstance(caught.exception, recipes.NewerRecipeError)

    def test_a_wrong_tool_order_outranks_an_unknown_setting(self):
        path = write_newer_preset(
            self.dir, "Order", ops=[dict(self.sharpen, **NEW_SETTING), GRAIN]
        )
        self.assertIsNone(presets._inspect(path))

    def test_a_missing_or_wrong_version_is_not_made_newer_by_a_setting(self):
        for label, version in (("old", 0), ("text", "1")):
            with self.subTest(version=label):
                path = write_newer_preset(
                    self.dir,
                    f"V {label}",
                    ops=[dict(self.sharpen, v=version, **NEW_SETTING)],
                )
                self.assertIsNone(presets._inspect(path))

    def test_saving_a_preset_with_an_unknown_setting_is_still_refused(self):
        """A new preset is checked strictly: only a FILE can be newer."""
        with self.assertRaises(ValueError) as caught:
            presets.save_preset(
                self.dir, "Typo", [dict(self.sharpen, **NEW_SETTING)]
            )
        self.assertNotIsInstance(caught.exception, recipes.NewerRecipeError)
        self.assertEqual(list(self.dir.iterdir()), [])


class UnknownSettingScopeTests(unittest.TestCase):
    """The recipe rules of #305 are unchanged: a recipe with one is not newer."""

    def test_a_recipe_with_an_unknown_setting_is_still_plain_broken(self):
        op = dict(_plain("sharpen"), **NEW_SETTING)
        with self.assertRaises(ValueError) as caught:
            recipes.Recipe(ops=[op])
        self.assertNotIsInstance(caught.exception, recipes.NewerRecipeError)
        self.assertIn("unknown parameter", str(caught.exception))

    def test_validate_ops_is_strict_unless_asked(self):
        op = dict(_plain("sharpen"), **NEW_SETTING)
        with self.assertRaises(oplib.UnknownSettingError) as caught:
            oplib.validate_ops([op])
        self.assertEqual(caught.exception.names, ["a_new_setting"])
        self.assertNotIsInstance(caught.exception, oplib.NewerOpError)
        with self.assertRaises(oplib.NewerOpError):
            oplib.validate_ops([op], unknown_settings_newer=True)


class _ToolbarCase(_GuiMixin, unittest.TestCase):
    def setUp(self):
        from studio.recipe_edit import RecipeClipboard
        from studio.ui.recipe_toolbar import RecipeToolbar

        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.presets_dir = self.tmp / "presets"
        self.holder = {"recipe": recipes.Recipe(ops=[LEVELS])}
        self.messages = []
        self.toolbar = RecipeToolbar(
            get_recipe=lambda: self.holder["recipe"],
            set_recipe=lambda recipe: self.holder.update(recipe=recipe),
            notify=self.messages.append,
            clipboard=RecipeClipboard(),
            presets_dir=self.presets_dir,
        )


class ToolbarNewerPresetTests(_ToolbarCase):
    """The Presets menu in the Edit pane and the Preview window."""

    def test_the_menu_lists_a_newer_preset_with_its_mark(self):
        presets.save_preset(self.presets_dir, "Warm", [LEVELS])
        write_newer_preset(self.presets_dir, "Future Look")
        self.toolbar.refresh_presets()
        labels = [button.get_label() for button in self.toolbar._preset_buttons]
        self.assertEqual(len(labels), 2)
        self.assertTrue(labels[0].startswith("Future Look"), labels)
        self.assertIn(NEWER_TEXT, labels[0])
        self.assertEqual(labels[1], "Warm")

    def test_clicking_a_newer_preset_says_why_it_cannot_apply(self):
        write_newer_preset(self.presets_dir, "Future Look")
        self.toolbar.refresh_presets()
        before = self.holder["recipe"]
        self.toolbar._preset_buttons[0].emit("clicked")
        self.assertIs(self.holder["recipe"], before)
        self.assertIn(NEWER_TEXT, self.messages[-1])
        self.assertIn("Future Look", self.messages[-1])

    def test_a_preset_with_an_unknown_setting_is_listed_and_refused(self):
        """Issue #358: same menu mark and same note as a newer tool."""
        write_newer_preset(
            self.presets_dir,
            "Future Sharpen",
            ops=[dict(_plain("sharpen"), **NEW_SETTING)],
        )
        self.toolbar.refresh_presets()
        labels = [button.get_label() for button in self.toolbar._preset_buttons]
        self.assertEqual(len(labels), 1)
        self.assertIn(NEWER_TEXT, labels[0])
        before = self.holder["recipe"]
        self.toolbar._preset_buttons[0].emit("clicked")
        self.assertIs(self.holder["recipe"], before)
        self.assertIn(NEWER_TEXT, self.messages[-1])
        self.assertIn("Future Sharpen", self.messages[-1])

    def test_saving_over_a_newer_preset_names_the_backup(self):
        original = write_newer_preset(self.presets_dir, "Future Look")
        original_bytes = original.read_bytes()
        self.toolbar.save_preset_button.emit("clicked")
        dialog = self.toolbar._dialog
        dialog.get_extra_child().set_text("Future Look")
        dialog.emit("response", "save")
        backups = [p for p in self.presets_dir.iterdir() if p != original]
        self.assertEqual(len(backups), 1, backups)
        self.assertEqual(backups[0].read_bytes(), original_bytes)
        self.assertIn('Saved preset "Future Look"', self.messages[-1])
        self.assertIn(NEWER_TEXT, self.messages[-1])
        self.assertIn(backups[0].name, self.messages[-1])

    def test_a_plain_save_keeps_its_old_message(self):
        self.toolbar.save_preset_button.emit("clicked")
        dialog = self.toolbar._dialog
        dialog.get_extra_child().set_text("Cool")
        dialog.emit("response", "save")
        self.assertEqual(self.messages[-1], 'Saved preset "Cool"')


class ToolbarEntryFileTests(_ToolbarCase):
    """Each Presets menu entry and Delete choice acts on its OWN file (#304).

    A newer preset dropped in by hand can have a file name that does not
    match its name, and can share its name with an ordinary preset.
    """

    def _button(self, newer):
        for button in self.toolbar._preset_buttons:
            if (NEWER_TEXT in button.get_label()) == newer:
                return button
        raise AssertionError("no such preset button")

    def _delete_choice(self, newer):
        """Open ``Delete Preset…``, pick the newer or the plain entry, confirm."""
        self.toolbar.delete_preset_button.emit("clicked")
        dialog = self.toolbar._dialog
        dropdown = dialog.get_extra_child()
        model = dropdown.get_model()
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        index = next(i for i, label in enumerate(labels) if (NEWER_TEXT in label) == newer)
        dropdown.set_selected(index)
        dialog.emit("response", "delete")

    def test_clicking_a_newer_preset_with_another_file_name_says_newer(self):
        write_newer_preset_file(self.presets_dir, "future-test.json", name="Warm")
        self.toolbar.refresh_presets()
        before = self.holder["recipe"]
        self._button(newer=True).emit("clicked")
        self.assertIs(self.holder["recipe"], before)
        self.assertIn(NEWER_TEXT, self.messages[-1])
        self.assertIn("Warm", self.messages[-1])
        self.assertNotIn("not found", self.messages[-1])

    def test_a_newer_and_a_plain_preset_of_one_name_each_apply_their_own_file(self):
        write_newer_preset_file(self.presets_dir, "future-test.json", name="Warm")
        presets.save_preset(self.presets_dir, "Warm", [GRAIN])
        self.toolbar.refresh_presets()
        before = self.holder["recipe"]
        self._button(newer=True).emit("clicked")
        self.assertIs(self.holder["recipe"], before)
        self.assertIn(NEWER_TEXT, self.messages[-1])
        self._button(newer=False).emit("clicked")
        self.assertEqual(self.messages[-1], 'Applied preset "Warm"')
        self.assertIn(GRAIN, self.holder["recipe"].ops)

    def test_deleting_the_newer_entry_removes_its_own_file(self):
        newer = write_newer_preset_file(self.presets_dir, "future-test.json", name="Warm")
        plain = presets.save_preset(self.presets_dir, "Warm", [GRAIN])
        self.toolbar.refresh_presets()
        self._delete_choice(newer=True)
        self.assertFalse(newer.exists())
        self.assertTrue(plain.exists())

    def test_deleting_the_plain_entry_removes_its_own_file(self):
        newer = write_newer_preset_file(self.presets_dir, "future-test.json", name="Warm")
        plain = presets.save_preset(self.presets_dir, "Warm", [GRAIN])
        newer_bytes = newer.read_bytes()
        self.toolbar.refresh_presets()
        self._delete_choice(newer=False)
        self.assertFalse(plain.exists())
        self.assertEqual(newer.read_bytes(), newer_bytes)


class EditApplyAllEntryFileTests(_GuiMixin, unittest.TestCase):
    """``Apply Preset to All Files…`` maps the chosen entry to its own file."""

    def setUp(self):
        import studio.ui.edit_page as edit_module

        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.presets_dir = self.tmp / "presets"
        patch = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.page = edit_module.EditPage(presets_dir=self.presets_dir)
        self.statuses = []
        self.page._set_status = self.statuses.append
        self.dialogs = []
        dialogs = self.dialogs

        class CapturedDialog(self.Adw.AlertDialog):
            """Kept instead of shown (the page has no window in a test)."""

            def present(self_inner, _parent):
                dialogs.append(self_inner)

        for patch in (
            mock.patch.object(edit_module.Adw, "AlertDialog", CapturedDialog),
            mock.patch.object(self.page, "get_root", return_value=object()),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_newer_entry_says_newer_even_beside_a_plain_one(self):
        write_newer_preset_file(self.presets_dir, "future-test.json", name="Warm")
        presets.save_preset(self.presets_dir, "Warm", [GRAIN])
        self.page._on_apply_all_clicked(None)
        dialog = self.dialogs[-1]
        dropdown = dialog.get_extra_child()
        model = dropdown.get_model()
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        dropdown.set_selected(
            next(i for i, label in enumerate(labels) if NEWER_TEXT in label)
        )
        dialog.emit("response", "apply")
        self.assertIn(NEWER_TEXT, self.statuses[-1])
        self.assertIn("Warm", self.statuses[-1])


class QueueNewerTests(_GuiMixin, unittest.TestCase):
    """The Queue pane: the preset picker and ``Settings File…``."""

    def setUp(self):
        from PIL import Image

        import studio.ui.queue_page as queue_module
        from studio import startup
        from studio.settings import Settings
        from tests.test_queue_page import fake_adapters, stub_scanner_probes

        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.preset_dir = self.tmp / "presets"
        self.preset_dir.mkdir()
        self.src = self.tmp / "a.tiff"
        Image.new("RGB", (32, 24), (120, 90, 60)).save(self.src)
        self.src_bytes = self.src.read_bytes()
        patches = [
            mock.patch.object(queue_module, "get_all_adapters", fake_adapters),
            mock.patch("studio.presets.default_presets_dir", lambda: self.preset_dir),
            mock.patch("studio.render.render_proxy", side_effect=lambda i, r: i),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        stub_scanner_probes(self)
        self.page = queue_module.QueuePage(settings=Settings(path=self.tmp / "s.json"))
        self.page.apply_adapter_availability(
            startup.check_converter_availability(self.page.get_adapters())
        )
        self.page.set_mode("preset")

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes)

    def _summary(self):
        """What the pane says went wrong: its error banner (issue #255)."""
        return " ".join(harness.banner_texts(self.page))

    def test_the_dropdown_lists_a_newer_preset_with_its_mark(self):
        presets.save_preset(self.preset_dir, "Warm", [LEVELS])
        write_newer_preset(self.preset_dir, "Future Look")
        self.page._refresh_preset_choices()
        model = self.page._preset_dropdown.get_model()
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        self.assertEqual(len(labels), 2)
        self.assertTrue(labels[0].startswith("Future Look"), labels)
        self.assertIn(NEWER_TEXT, labels[0])
        self.assertEqual(labels[1], "Warm")

    def test_applying_a_newer_preset_says_so_and_changes_nothing(self):
        write_newer_preset(self.preset_dir, "Future Look")
        self.page._refresh_preset_choices()
        self.page._add_preset_file(str(self.src))
        self.page._preset_dropdown.set_selected(0)
        self.page._preset_apply_button.emit("clicked")
        self.assertIn(NEWER_TEXT, self._summary())
        self.assertIn("Future Look", self._summary())
        self.assertFalse(recipes.sidecar_path(self.src).exists())

    def test_the_dropdown_maps_a_newer_entry_to_its_own_file(self):
        write_newer_preset_file(self.preset_dir, "future-test.json", name="Warm")
        presets.save_preset(self.preset_dir, "Warm", [GRAIN])
        self.page._refresh_preset_choices()
        self.page._add_preset_file(str(self.src))
        model = self.page._preset_dropdown.get_model()
        labels = [model.get_string(i) for i in range(model.get_n_items())]
        self.page._preset_dropdown.set_selected(
            next(i for i, label in enumerate(labels) if NEWER_TEXT in label)
        )
        self.page._preset_apply_button.emit("clicked")
        self.assertIn(NEWER_TEXT, self._summary())
        self.assertIn("Warm", self._summary())
        self.assertFalse(recipes.sidecar_path(self.src).exists())

    def test_settings_file_with_a_newer_recipe_says_newer(self):
        newer = self.tmp / "future_recipe.json"
        newer.write_text(
            json.dumps(
                {
                    "schema": "lumenosity.recipe/1",
                    "source": None,
                    "ops": [LEVELS, FUTURE_OP],
                    "output": {"depth": "8", "icc": None, "size": None},
                }
            ),
            encoding="utf-8",
        )
        newer_bytes = newer.read_bytes()
        self.page._add_preset_file(str(self.src))
        self._choose_settings_file(newer)
        self.assertIn(NEWER_TEXT, self._summary())
        self.assertIn("future_recipe.json", self._summary())
        self.assertNotIn("unknown op", self._summary())
        self.assertEqual(newer.read_bytes(), newer_bytes)
        self.assertFalse(recipes.sidecar_path(self.src).exists())

    def test_settings_file_that_is_damaged_keeps_its_message(self):
        broken = self.tmp / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        self.page._add_preset_file(str(self.src))
        self._choose_settings_file(broken)
        self.assertNotIn(NEWER_TEXT, self._summary())
        self.assertTrue(self._summary())

    def _choose_settings_file(self, path):
        """Click ``Settings File…`` and pick ``path`` in its file dialog.

        The dialog is a stand-in ``Gtk.FileDialog`` (issue #255).
        """
        with file_dialog_support.fake_file_dialogs() as dialogs:
            harness.click(harness.find_labelled(self.page, "button", "Settings File…"))
        dialogs.last.choose(path)


def make_newer_archive(tmp):
    """A raw archive whose archived recipe was written by a newer build.

    Archives a capture normally, then swaps the archived settings for a
    file with an op this build lacks and re-records every checksum, so the
    ONLY thing wrong with the archive is that its recipe is newer.
    """
    from PIL import Image

    scan = tmp / "scan.tiff"
    Image.new("RGB", (32, 24), (120, 90, 60)).save(scan, format="TIFF")
    recipe = recipes.exposure_to_recipe(
        {"levels": (10, 1.2, 240)}, source=recipes.source_from_file(scan)
    )
    recipes.save_sidecar(recipe, scan)
    archive = tmp / "roll_01"
    result = export_raw_archive(str(scan), str(archive))
    if not result["ok"]:
        raise AssertionError(f"raw archive export failed: {result['message']}")
    sidecar = archive / recipes.sidecar_path(scan).name
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    data["ops"].append(FUTURE_OP)
    sidecar.write_text(json.dumps(data, indent=2), encoding="utf-8")
    manifest_path = archive / MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checksums = compute_checksums(str(archive))
    checksums.pop(MANIFEST_NAME, None)
    manifest["checksums"] = checksums
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return scan, archive


class NewerArchiveTests(unittest.TestCase):
    """verify_archive / open_archive with a recipe from a newer version."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scan, self.archive = make_newer_archive(self.tmp)
        self.archive_bytes = snapshot_tree(self.archive)

    def tearDown(self):
        self.assertEqual(snapshot_tree(self.archive), self.archive_bytes)

    def test_verify_reports_the_recipe_as_newer_not_as_a_failure(self):
        verified = verify_archive(self.archive)
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertEqual(verified["recipe_status"], "newer")
        self.assertIsNone(verified["recipe"])
        self.assertTrue(verified["capture"])

    def test_open_archive_opens_the_capture_with_the_newer_note(self):
        capture, recipe, note = open_archive(self.archive)
        self.assertEqual(capture, str(self.archive / "scan.tiff"))
        self.assertEqual(recipe.ops, [])
        self.assertEqual(
            note, recipes.unreadable_note("newer", "roll_01", then="starting from")
        )
        self.assertIn(NEWER_TEXT, note)

    def test_a_damaged_recipe_still_fails_the_check(self):
        """Assumption 2: damage keeps today's wording."""
        sidecar = next(self.archive.glob("*.lumenosity.json"))
        sidecar.write_text("{not json", encoding="utf-8")
        manifest_path = self.archive / MANIFEST_NAME
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        checksums = compute_checksums(str(self.archive))
        checksums.pop(MANIFEST_NAME, None)
        manifest["checksums"] = checksums
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.archive_bytes = snapshot_tree(self.archive)
        verified = verify_archive(self.archive)
        self.assertFalse(verified["ok"])
        self.assertEqual(verified["recipe_status"], "corrupt")
        self.assertTrue(
            any("Archived settings unreadable" in e for e in verified["errors"])
        )
        with self.assertRaises(ValueError):
            open_archive(self.archive)


class NewerArchiveEditPaneTests(_GuiMixin, unittest.TestCase):
    """Opening a newer-recipe archive in the Edit pane."""

    def setUp(self):
        from studio.ui.edit_page import EditPage

        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scan, self.archive = make_newer_archive(self.tmp)
        self.archive_bytes = snapshot_tree(self.archive)
        patch = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        patch.start()
        self.addCleanup(patch.stop)
        # Opening the archive loads its scan on a worker thread: let that
        # land here, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = EditPage(presets_dir=self.tmp / "presets")

    def tearDown(self):
        self.assertEqual(snapshot_tree(self.archive), self.archive_bytes)

    def test_the_toast_says_newer_never_checksum(self):
        toasts = []
        self.page.show_toast = lambda message: toasts.append(str(message))
        self.assertEqual(self.page.open_files([str(self.archive)]), 1)
        self.assertEqual(len(toasts), 1, toasts)
        self.assertIn(NEWER_TEXT, toasts[0])
        self.assertNotIn("checksum", toasts[0])
        target = self.page._docs[str(self.archive)]["target"]
        self.assertEqual(target.kind, "archive")


if __name__ == "__main__":
    unittest.main()
