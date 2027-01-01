"""Issue #159 — "saved by a newer version" is told apart from "corrupt".

A settings file whose ONLY problem is an op id or an op version this build
does not implement was written by a newer Densilume. ``recipe.load`` raises
``NewerRecipeError`` (a ``ValueError``) for it, ``recipe.load_sidecar``
reports ``status == "newer"``, and every place that said "could not be read"
says so in plain words. Invalid JSON, a wrong schema, bad parameters or
anything else wrong stays "unreadable" ("corrupt"). Saving is unchanged
(#144): both kinds are kept, byte for byte.

Every test checks that the capture's bytes are unchanged.

Issue: https://github.com/NRC2021/densilume/issues/159

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_newer_sidecar -v
"""

import json
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import edit_io  # noqa: E402
from studio import ops as oplib  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402
from studio.export import export_scan  # noqa: E402
from studio.recipe import NewerRecipeError, Recipe  # noqa: E402
from tests.test_edit_io import make_scratch_dir, make_tiff, stub_render  # noqa: E402
from tests.test_preview_seam import (  # noqa: E402
    GTK_AVAILABLE,
    _SidecarWindowCase,
    write_capture,
)

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
SHARPEN = {"op": "sharpen", "v": 1, "radius": 1.0, "amount": 100, "threshold": 0}


def sidecar_data(ops, **extra):
    data = {
        "schema": "lumenosity.recipe/1",
        "source": None,
        "ops": ops,
        "output": {"depth": "8", "icc": None, "size": None},
    }
    data.update(extra)
    return data


#: Valid files a NEWER build might write.
UNKNOWN_OP = sidecar_data([LEVELS, {"op": "film_grain_v9", "v": 1, "amount": 3}])
NEWER_VERSION = sidecar_data([dict(LEVELS, v=99)])
#: The slots this build reserves but has no op for yet. Worked out at run
#: time, as in test_ops and test_recipe: the set shrinks as the parity
#: round lands ops ("invert", the first example here, landed with #88).
RESERVED_OPS = [
    sidecar_data([{"op": op_id, "v": 1}])
    for op_id in oplib.CANONICAL_ORDER
    if op_id not in oplib.REGISTRY
]
#: A newer op version whose params this build cannot know: not checked.
NEWER_VERSION_NEW_PARAMS = sidecar_data([dict(LEVELS, v=2, curve_points=[1, 2])])

#: Files that are simply broken.
BROKEN = {
    "invalid json": "{bad",
    "wrong schema": sidecar_data([LEVELS], schema="densilume.recipe/9"),
    "bad parameters": sidecar_data([dict(LEVELS, black=-5)]),
    "an older version": sidecar_data([dict(LEVELS, v=0)]),
    "a version that is not a number": sidecar_data([dict(LEVELS, v="2")]),
    "a version that is a boolean": sidecar_data([dict(LEVELS, v=True)]),
    "a missing version": sidecar_data([{"op": "levels", "black": 0}]),
    "an op with no id": sidecar_data([{"v": 1}]),
    "an op id that is not text": sidecar_data([{"op": 5, "v": 1}]),
    "an empty op id": sidecar_data([{"op": "", "v": 1}]),
    "an op that is not an object": sidecar_data(["levels"]),
    "ops that are not a list": sidecar_data("levels"),
    "an unknown top-level key": sidecar_data([LEVELS], mystery=1),
    "a missing ops key": {"schema": "lumenosity.recipe/1"},
    "known ops out of order": sidecar_data([SHARPEN, LEVELS]),
    "a known op twice": sidecar_data([LEVELS, LEVELS]),
    "not an object": "[1, 2]",
    # A newer op does not excuse anything else that is wrong.
    "an unknown op beside bad parameters": sidecar_data(
        [dict(LEVELS, black=-5), {"op": "film_grain_v9", "v": 1}]
    ),
    "an unknown op before bad parameters": sidecar_data(
        [{"op": "film_grain_v9", "v": 1}, dict(LEVELS, black=-5)]
    ),
    "an unknown op beside a bad source": sidecar_data(
        [{"op": "film_grain_v9", "v": 1}], source={"path": "x"}
    ),
    "an unknown op beside a bad output": sidecar_data(
        [{"op": "film_grain_v9", "v": 1}],
        output={"depth": "7", "icc": None, "size": None},
    ),
    "an unknown op beside known ops out of order": sidecar_data(
        [SHARPEN, LEVELS, {"op": "film_grain_v9", "v": 1}]
    ),
}


def write_raw_sidecar(capture, data):
    """Write ``data`` as the capture's sidecar, bypassing validation."""
    text = data if isinstance(data, str) else json.dumps(data, indent=2)
    path = recipe_module.sidecar_path(capture)
    path.write_text(text, encoding="utf-8")
    return path, path.read_bytes()


class NewerRecipeErrorTests(unittest.TestCase):
    """``recipe.load`` and ``recipe.load_sidecar``."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.capture = make_tiff(self.tmp / "frame.tiff")
        self.capture_bytes = self.capture.read_bytes()

    def tearDown(self):
        self.assertEqual(self.capture.read_bytes(), self.capture_bytes)

    def test_it_is_a_value_error_so_old_callers_keep_working(self):
        self.assertTrue(issubclass(NewerRecipeError, ValueError))
        self.assertTrue(issubclass(oplib.NewerOpError, ValueError))

    def test_an_op_id_or_version_this_build_lacks_raises_it(self):
        for name, data in (
            ("an unknown op id", UNKNOWN_OP),
            ("a newer op version", NEWER_VERSION),
            ("a newer version with new parameters", NEWER_VERSION_NEW_PARAMS),
            *(
                (f"the reserved op slot {data['ops'][0]['op']!r}", data)
                for data in RESERVED_OPS
            ),
        ):
            with self.subTest(name):
                path, _data = write_raw_sidecar(self.capture, data)
                with self.assertRaises(NewerRecipeError):
                    recipe_module.load(path)

    def test_anything_else_wrong_stays_a_plain_value_error(self):
        for name, data in BROKEN.items():
            with self.subTest(name):
                path, _data = write_raw_sidecar(self.capture, data)
                with self.assertRaises(ValueError) as caught:
                    recipe_module.load(path)
                self.assertNotIsInstance(caught.exception, NewerRecipeError)

    def test_load_sidecar_says_newer_for_a_newer_file(self):
        for name, data in (
            ("an unknown op id", UNKNOWN_OP),
            ("a newer op version", NEWER_VERSION),
        ):
            with self.subTest(name):
                write_raw_sidecar(self.capture, data)
                loaded = recipe_module.load_sidecar(self.capture)
                self.assertEqual(loaded["status"], "newer")
                self.assertEqual(loaded["recipe"], Recipe())
                self.assertTrue(loaded["message"])

    def test_load_sidecar_still_says_corrupt_for_a_broken_file(self):
        for name, data in BROKEN.items():
            with self.subTest(name):
                write_raw_sidecar(self.capture, data)
                loaded = recipe_module.load_sidecar(self.capture)
                self.assertEqual(loaded["status"], "corrupt")

    def test_a_missing_or_good_sidecar_keeps_its_status(self):
        self.assertEqual(recipe_module.load_sidecar(self.capture)["status"], "missing")
        recipe_module.save_sidecar(Recipe(ops=[LEVELS]), self.capture)
        self.assertEqual(recipe_module.load_sidecar(self.capture)["status"], "loaded")

    def test_unreadable_kind_names_both_kinds(self):
        newer, _ = write_raw_sidecar(self.capture, UNKNOWN_OP)
        self.assertEqual(recipe_module.unreadable_kind(newer), "newer")
        corrupt, _ = write_raw_sidecar(self.capture, "{bad")
        self.assertEqual(recipe_module.unreadable_kind(corrupt), "corrupt")
        good = recipe_module.save_sidecar(Recipe(ops=[LEVELS]), self.capture)
        self.assertIsNone(recipe_module.unreadable_kind(good))
        self.assertIsNone(recipe_module.unreadable_kind(self.tmp / "nothing.json"))

    def test_an_op_list_with_a_newer_op_raises_the_same_through_the_registry(self):
        with self.assertRaises(oplib.NewerOpError):
            oplib.validate_ops([LEVELS, {"op": "film_grain_v9", "v": 1}])
        with self.assertRaises(oplib.NewerOpError):
            oplib.validate_op(dict(LEVELS, v=99))
        with self.assertRaises(ValueError) as caught:
            oplib.validate_op(dict(LEVELS, v=0))
        self.assertNotIsInstance(caught.exception, oplib.NewerOpError)


class KeptNoteWordingTests(unittest.TestCase):
    """The note a save shows for a kept settings file."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.capture = make_tiff(self.tmp / "frame.tiff")

    def kept(self, data):
        write_raw_sidecar(self.capture, data)
        _sidecar, backup = recipe_module.save_sidecar_with_backup(
            Recipe(ops=[LEVELS]), self.capture
        )
        return backup

    def test_a_kept_newer_file_says_it_was_saved_by_a_newer_version(self):
        backup = self.kept(UNKNOWN_OP)
        self.assertEqual(
            recipe_module.kept_note(backup),
            "the settings file saved by a newer version of Lumenosity was kept "
            f"as {backup.name}",
        )

    def test_a_kept_broken_file_keeps_the_old_wording(self):
        backup = self.kept("{bad")
        self.assertEqual(
            recipe_module.kept_note(backup),
            f"the settings file this version could not read was kept as {backup.name}",
        )

    def test_the_batch_summary_counts_each_kind_apart(self):
        newer = self.kept(NEWER_VERSION)
        corrupt = self.kept("{bad")
        self.assertEqual(
            edit_io.batch_kept_part([{"ok": True, "backup": str(newer)}]),
            "; 1 settings file(s) saved by a newer version kept",
        )
        self.assertEqual(
            edit_io.batch_kept_part([{"ok": True, "backup": str(corrupt)}]),
            "; 1 settings file(s) this version could not read kept",
        )
        both = edit_io.batch_kept_part(
            [
                {"ok": True, "backup": str(corrupt)},
                {"ok": True, "backup": str(newer)},
                {"ok": True, "backup": str(newer)},
                {"ok": True, "backup": None},
                {"ok": False},
            ]
        )
        self.assertEqual(
            both,
            "; 1 settings file(s) this version could not read kept"
            "; 2 settings file(s) saved by a newer version kept",
        )
        self.assertEqual(edit_io.batch_kept_part([{"ok": True, "backup": None}]), "")


class EditPaneWordingTests(unittest.TestCase):
    """``edit_io.open_for_edit`` and ``edit_io.save_edit``."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = make_tiff(self.tmp / "scan.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes)

    def test_opening_a_newer_file_says_so_and_starts_from_defaults(self):
        for name, data in (("an unknown op", UNKNOWN_OP), ("a newer version", NEWER_VERSION)):
            with self.subTest(name):
                write_raw_sidecar(self.src, data)
                opened, note = edit_io.open_for_edit(self.src)
                self.assertEqual(opened.ops, [])
                self.assertEqual(
                    note,
                    "Saved settings for scan.tiff were saved by a newer version "
                    "of Lumenosity — starting from defaults",
                )

    def test_opening_a_broken_file_still_says_it_could_not_be_read(self):
        write_raw_sidecar(self.src, "{bad")
        opened, note = edit_io.open_for_edit(self.src)
        self.assertEqual(opened.ops, [])
        self.assertEqual(
            note,
            "Saved settings for scan.tiff could not be read — starting from defaults",
        )

    def test_a_renamed_capture_with_a_newer_file_says_so(self):
        """#159 meets #194: renamed together with its capture, saved by a newer version.

        The sidecar's ``source`` names the old file and its ``sha256``
        matches the renamed one. With known ops that opens with them (the
        #194 renamed-capture check); with a newer op the file cannot be
        read at all, so it is reported as saved by a newer version and the
        renamed file starts from defaults with its own fresh source block.
        """
        renamed = self.tmp / "wedding_01.tiff"
        shutil.copy2(self.src, renamed)
        old_source = recipe_module.source_from_file(self.src)
        current = sidecar_data([LEVELS], source=old_source)
        newer = sidecar_data(UNKNOWN_OP["ops"], source=old_source)

        _path, data = write_raw_sidecar(renamed, current)
        opened, note = edit_io.open_for_edit(renamed)
        self.assertIsNone(note)
        self.assertEqual(opened.ops, [LEVELS])

        sidecar, data = write_raw_sidecar(renamed, newer)
        opened, note = edit_io.open_for_edit(renamed)
        self.assertEqual(opened.ops, [])
        self.assertEqual(Path(opened.source["path"]).name, "wedding_01.tiff")
        self.assertEqual(
            note,
            "Saved settings for wedding_01.tiff were saved by a newer version "
            "of Lumenosity — starting from defaults",
        )
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(renamed.read_bytes(), self.src_bytes)

    def test_only_the_files_own_newer_sidecar_is_reported(self):
        """#194's own-sidecar rule holds for newer files too.

        An ``_adjusted`` file has its capture's settings baked in, so the
        capture's sidecar is never read for it, even one saved by a newer
        version: no note, an empty recipe. The capture itself says so.
        """
        sidecar, data = write_raw_sidecar(self.src, UNKNOWN_OP)
        adjusted = make_tiff(self.tmp / "scan_adjusted.tiff")
        opened, note = edit_io.open_for_edit(adjusted)
        self.assertIsNone(note)
        self.assertEqual(opened.ops, [])
        _opened, capture_note = edit_io.open_for_edit(self.src)
        self.assertIn("were saved by a newer version", capture_note)
        self.assertEqual(sidecar.read_bytes(), data)

    def test_saving_over_a_newer_file_keeps_it_and_says_so(self):
        _path, data = write_raw_sidecar(self.src, UNKNOWN_OP)
        result = edit_io.save_edit(
            self.src, Recipe(ops=[LEVELS]), render_file=stub_render()
        )
        backup = self.tmp / "scan.tiff.lumenosity.unreadable-1.json"
        self.assertTrue(result["ok"], result)
        self.assertEqual(backup.read_bytes(), data)
        self.assertEqual(
            result["message"],
            f"the settings file saved by a newer version of Lumenosity was kept as {backup.name}",
        )

    def test_saving_over_a_broken_file_keeps_it_and_keeps_the_old_wording(self):
        _path, data = write_raw_sidecar(self.src, "{bad")
        result = edit_io.save_edit(
            self.src, Recipe(ops=[LEVELS]), render_file=stub_render()
        )
        backup = self.tmp / "scan.tiff.lumenosity.unreadable-1.json"
        self.assertEqual(backup.read_bytes(), data)
        self.assertEqual(
            result["message"], edit_io.UNREADABLE_KEPT_NOTE.format(backup=backup.name)
        )


class ExportNoteTests(unittest.TestCase):
    """The archive's manifest names a newer-version sidecar as such."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scan = self.tmp / "scan.tiff"
        Image.new("RGB", (16, 16), (90, 80, 70)).save(self.scan, format="TIFF")
        self.out = self.tmp / "archive"

    def manifest(self):
        result = export_scan(original_path=str(self.scan), output_dir=str(self.out))
        self.assertTrue(result["success"], result["errors"])
        return json.loads(Path(result["manifest_path"]).read_text())

    def test_a_newer_sidecar_is_noted_not_archived(self):
        sidecar, data = write_raw_sidecar(self.scan, UNKNOWN_OP)
        entry = self.manifest()["recipe"]
        self.assertEqual(entry["status"], "unreadable")
        self.assertIn("saved by a newer version of Lumenosity", entry["note"])
        self.assertIn("not archived", entry["note"])
        self.assertEqual(list(self.out.glob("*.lumenosity.json")), [])
        self.assertEqual(sidecar.read_bytes(), data)

    def test_a_broken_sidecar_keeps_its_note(self):
        write_raw_sidecar(self.scan, "{bad")
        entry = self.manifest()["recipe"]
        self.assertEqual(entry["status"], "unreadable")
        self.assertIn("could not be read", entry["note"])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowWordingTests(_SidecarWindowCase):
    """Load Settings from Capture… and Save Settings to Capture."""

    def test_loading_a_newer_file_toasts_that_it_is_from_a_newer_version(self):
        for name, data in (("an unknown op", UNKNOWN_OP), ("a newer version", NEWER_VERSION)):
            with self.subTest(name):
                capture = write_capture(self.tmp / f"{name.replace(' ', '_')}.tiff")
                write_raw_sidecar(capture, data)
                window = self.make_window()
                window._canvas.exposures[0]["sharpen"] = 3.0

                toasts = self.apply(window, capture)

                self.assertEqual(window._canvas.exposures[0]["sharpen"], 0.0)
                self.assertEqual(
                    toasts,
                    [
                        f"Saved settings for {capture.name} were saved by a newer "
                        "version of Lumenosity — using defaults"
                    ],
                )

    def test_loading_a_broken_file_still_says_it_could_not_be_read(self):
        capture = write_capture(self.tmp / "broken.tiff")
        write_raw_sidecar(capture, "{bad")
        window = self.make_window()

        toasts = self.apply(window, capture)

        self.assertEqual(
            toasts,
            ["Saved settings for broken.tiff could not be read — using defaults"],
        )

    def save(self, window, capture):
        exposure = window._canvas.exposures[0]
        exposure["capture_path"] = str(capture)
        exposure["sharpen"] = 2.0
        toasts = []
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window._on_save_recipe(None)
        return toasts

    def test_saving_over_a_newer_file_keeps_it_and_says_so(self):
        capture = write_capture(self.tmp / "roll.tiff")
        before = capture.read_bytes()
        _path, data = write_raw_sidecar(capture, UNKNOWN_OP)
        window = self.make_window()

        toasts = self.save(window, capture)

        backup = self.tmp / "roll.tiff.lumenosity.unreadable-1.json"
        self.assertEqual(backup.read_bytes(), data)
        self.assertEqual(
            toasts,
            [
                "Settings saved beside roll.tiff — the settings file saved by a "
                "newer version of Lumenosity was kept as "
                "roll.tiff.lumenosity.unreadable-1.json"
            ],
        )
        self.assertEqual(capture.read_bytes(), before)

    def test_saving_over_a_broken_file_keeps_the_old_wording(self):
        capture = write_capture(self.tmp / "roll.tiff")
        _path, data = write_raw_sidecar(capture, "{bad")
        window = self.make_window()

        toasts = self.save(window, capture)

        backup = self.tmp / "roll.tiff.lumenosity.unreadable-1.json"
        self.assertEqual(backup.read_bytes(), data)
        self.assertEqual(
            toasts,
            [
                "Settings saved beside roll.tiff — the settings file this version "
                "could not read was kept as roll.tiff.lumenosity.unreadable-1.json"
            ],
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ConvertAndLibraryWordingTests(unittest.TestCase):
    """The Convert pane's Saved settings row and the Library's status line."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.tiff = make_tiff(self.tmp / "scan.tiff")

    def make_convert_page(self):
        import studio.ui.convert_page as convert_module
        from studio.settings import Settings
        from studio.ui.convert_page import ConvertPage

        patcher = mock.patch.object(convert_module, "get_all_adapters", lambda: [])
        patcher.start()
        self.addCleanup(patcher.stop)
        notify_patcher = mock.patch("studio.ui.kit.show_toast")  # issue #255
        notify = notify_patcher.start()
        self.addCleanup(notify_patcher.stop)
        return ConvertPage(settings=Settings(path=self.tmp / "settings.json")), notify

    def test_convert_row_says_a_newer_file_is_from_a_newer_version(self):
        write_raw_sidecar(self.tiff, UNKNOWN_OP)
        page, notify = self.make_convert_page()

        page.set_input_path(str(self.tiff))

        self.assertEqual(
            page._recipe_row.get_subtitle(), "Saved by a newer version — defaults"
        )
        notify.assert_called_once()
        self.assertEqual(
            notify.call_args[0][1],
            "Saved settings for scan.tiff were saved by a newer version of "
            "Lumenosity — using defaults",
        )

    def test_convert_row_still_says_unreadable_for_a_broken_file(self):
        write_raw_sidecar(self.tiff, "{bad")
        page, notify = self.make_convert_page()

        page.set_input_path(str(self.tiff))

        self.assertEqual(page._recipe_row.get_subtitle(), "Unreadable — defaults")
        self.assertEqual(
            notify.call_args[0][1],
            "Saved settings for scan.tiff could not be read — using defaults",
        )

    def library_status(self, data):
        from gi.repository import Gtk

        from studio.settings import Settings
        from studio.ui.library_page import LibraryPage

        library = self.tmp / "library"
        library.mkdir()
        scan = make_tiff(library / "roll.tiff")
        write_raw_sidecar(scan, data)
        settings = Settings(path=self.tmp / "library-settings.json")
        settings.set("library_dir", str(library))
        page = LibraryPage(settings=settings)
        root = Gtk.Window()
        root.set_child(page)
        self.addCleanup(root.destroy)
        child = page._flow_box.get_child_at_index(0)
        page._on_file_activated(page._flow_box, child)
        return page._status_label.get_text(), scan

    def test_library_says_a_newer_file_is_from_a_newer_version(self):
        text, scan = self.library_status(UNKNOWN_OP)
        self.assertEqual(
            text, f"Selected: {scan} — saved settings are from a newer version — defaults"
        )

    def test_library_still_says_unreadable_for_a_broken_file(self):
        text, scan = self.library_status("{bad")
        self.assertEqual(text, f"Selected: {scan} — saved settings unreadable — defaults")


class ManualTests(unittest.TestCase):
    """Every message this issue adds or changes is in the user manual."""

    STRINGS = (
        "Saved settings for <file> were saved by a newer version of Lumenosity — starting from",
        "Saved settings for <file> were saved by a newer version of Lumenosity — using",
        "Saved settings for <name> were saved by a newer version of Lumenosity — using defaults",
        "Saved by a newer version — defaults",
        "saved settings are from a newer version — defaults",
        "the settings file saved by a newer version of Lumenosity was kept as <file>",
        "; {kept} settings file(s) saved by a newer version kept",
        "The settings sidecar was saved by a newer version of Lumenosity (<reason>); it was not archived.",
    )

    def test_the_manual_quotes_each_new_message(self):
        manual = " ".join(
            (REPO_ROOT / "docs" / "USER_MANUAL.md").read_text(encoding="utf-8").split()
        )
        for text in self.STRINGS:
            with self.subTest(text):
                self.assertIn(text, manual)

    def test_the_new_messages_are_the_ones_the_app_shows(self):
        """The strings above, with the placeholders filled, are what the code says."""
        self.assertIn(
            "were saved by a newer version of Lumenosity — starting from defaults",
            recipe_module.unreadable_note("newer", "x"),
        )
        self.assertIn(
            "were saved by a newer version of Lumenosity — using defaults",
            recipe_module.unreadable_note("newer", "x", then="using"),
        )
        self.assertEqual(
            recipe_module.BATCH_KEPT_PARTS["newer"],
            "; {kept} settings file(s) saved by a newer version kept",
        )


if __name__ == "__main__":
    unittest.main()
