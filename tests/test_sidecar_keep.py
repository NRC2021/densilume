"""Issue #144 — a settings sidecar this build cannot read is never destroyed.

``recipe.load`` rejects an unknown op id and an op version this build does
not implement, so a sidecar written by a NEWER build (or edited by hand)
looks unreadable to an older one. Before #144 every writer then replaced
it. Now ``recipe.keep_unreadable_sidecar`` moves its bytes to the first
free ``<capture>.densilume.unreadable-<n>.json`` before any write, and the
Preview window's ``Save Settings to Capture`` and the Edit pane's
``Save Edited Copy`` toasts name that file. A readable sidecar saves
exactly as before. ``Save Settings to Capture`` also keeps the existing
sidecar's ``output`` block, since the Preview window has no output
controls.

Every test checks that the capture's bytes are unchanged.

Issue: https://github.com/NRC2021/densilume/issues/144

Run from the repo root:

    python3 -m unittest tests.test_sidecar_keep -v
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

from studio import edit_io  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from tests.test_edit_io import make_scratch_dir, make_tiff, stub_render  # noqa: E402
from tests.test_preview_seam import (  # noqa: E402
    GTK_AVAILABLE,
    _SidecarWindowCase,
    write_capture,
)

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}

#: A sidecar a NEWER build might write: an op id this build does not have.
UNKNOWN_OP_SIDECAR = {
    "schema": "densilume.recipe/1",
    "source": None,
    "ops": [LEVELS, {"op": "film_grain_v9", "v": 1, "amount": 3}],
    "output": {"depth": "8", "icc": None, "size": None},
}

#: ... or a version of a known op this build does not implement.
NEWER_VERSION_SIDECAR = {
    "schema": "densilume.recipe/1",
    "source": None,
    "ops": [dict(LEVELS, v=99)],
    "output": {"depth": "8", "icc": None, "size": None},
}


def write_raw_sidecar(capture, data):
    """Write ``data`` as the capture's sidecar, bypassing validation."""
    text = data if isinstance(data, str) else json.dumps(data, indent=2)
    path = recipe_module.sidecar_path(capture)
    path.write_text(text, encoding="utf-8")
    return path, path.read_bytes()


class KeepUnreadableSidecarTests(unittest.TestCase):
    """The pure helper and the ``save_sidecar`` guard (``studio/recipe.py``)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.capture = make_tiff(self.tmp / "frame.tiff")
        self.capture_bytes = self.capture.read_bytes()

    def tearDown(self):
        self.assertEqual(self.capture.read_bytes(), self.capture_bytes)

    def backup(self, n):
        return self.tmp / f"frame.tiff.densilume.unreadable-{n}.json"

    def test_unknown_op_sidecar_is_moved_with_identical_bytes(self):
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        kept = recipe_module.keep_unreadable_sidecar(self.capture)
        self.assertEqual(kept, self.backup(1))
        self.assertEqual(kept.read_bytes(), data)
        self.assertFalse(sidecar.exists())

    def test_newer_op_version_sidecar_is_moved_with_identical_bytes(self):
        _sidecar, data = write_raw_sidecar(self.capture, NEWER_VERSION_SIDECAR)
        kept = recipe_module.keep_unreadable_sidecar(self.capture)
        self.assertEqual(kept.read_bytes(), data)

    def test_readable_or_missing_sidecar_is_left_alone(self):
        self.assertIsNone(recipe_module.keep_unreadable_sidecar(self.capture))
        sidecar = recipe_module.save_sidecar(Recipe(ops=[LEVELS]), self.capture)
        data = sidecar.read_bytes()
        self.assertIsNone(recipe_module.keep_unreadable_sidecar(self.capture))
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])

    def test_an_earlier_backup_is_never_overwritten(self):
        self.backup(1).write_text("earlier backup", encoding="utf-8")
        _sidecar, data = write_raw_sidecar(self.capture, "{not json")
        kept = recipe_module.keep_unreadable_sidecar(self.capture)
        self.assertEqual(kept, self.backup(2))
        self.assertEqual(kept.read_bytes(), data)
        self.assertEqual(self.backup(1).read_text(encoding="utf-8"), "earlier backup")

    def test_save_sidecar_keeps_an_unreadable_file_then_writes(self):
        _sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        written = recipe_module.save_sidecar(Recipe(ops=[LEVELS]), self.capture)
        self.assertEqual(recipe_module.load(written).ops, [LEVELS])
        self.assertEqual(self.backup(1).read_bytes(), data)

    def test_a_backup_that_cannot_be_written_refuses_the_save(self):
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        real_open = open

        def failing_open(path, mode="r", *args, **kwargs):
            if "x" in mode:
                raise PermissionError("read-only folder")
            return real_open(path, mode, *args, **kwargs)

        with mock.patch("builtins.open", failing_open):
            with self.assertRaises(OSError):
                recipe_module.save_sidecar(Recipe(ops=[LEVELS]), self.capture)
        self.assertEqual(sidecar.read_bytes(), data)  # untouched
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])

    def test_a_half_written_backup_is_removed_and_the_sidecar_kept(self):
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)

        class FullDisk:
            def __init__(self, path):
                self.path = path
                Path(path).write_bytes(b"partial")

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def write(self, _data):
                raise OSError(28, "No space left on device")

        real_open = open

        def full_disk_open(path, mode="r", *args, **kwargs):
            if "x" in mode:
                return FullDisk(path)
            return real_open(path, mode, *args, **kwargs)

        with mock.patch("builtins.open", full_disk_open):
            with self.assertRaises(OSError):
                recipe_module.keep_unreadable_sidecar(self.capture)
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])

    def test_bad_arguments_raise_value_error_and_keep_nothing(self):
        _sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        with self.assertRaises(ValueError):
            recipe_module.save_sidecar({"ops": []}, self.capture)
        with self.assertRaises(ValueError):
            recipe_module.keep_unreadable_sidecar("")
        self.assertEqual(recipe_module.sidecar_path(self.capture).read_bytes(), data)


class EditPaneSaveTests(unittest.TestCase):
    """``edit_io.save_edit`` — the Edit pane's Save Edited Copy."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = make_tiff(self.tmp / "scan.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes)

    def save(self, render=None):
        return edit_io.save_edit(
            self.src, Recipe(ops=[LEVELS]), render_file=render or stub_render()
        )

    def check_kept(self, sidecar_data):
        _sidecar, data = write_raw_sidecar(self.src, sidecar_data)
        # Opening it falls back to defaults, exactly as before #144.
        _recipe, note = edit_io.open_for_edit(self.src)
        self.assertIn("could not be read", note)

        result = self.save()

        backup = self.tmp / "scan.tiff.densilume.unreadable-1.json"
        self.assertTrue(result["ok"], result)
        self.assertEqual(backup.read_bytes(), data)
        self.assertEqual(
            result["message"],
            edit_io.UNREADABLE_KEPT_NOTE.format(backup=backup.name),
        )
        self.assertEqual(recipe_module.load(result["sidecar"]).ops, [LEVELS])

    def test_unknown_op_sidecar_survives_an_edit_pane_save(self):
        self.check_kept(UNKNOWN_OP_SIDECAR)

    def test_newer_op_version_sidecar_survives_an_edit_pane_save(self):
        self.check_kept(NEWER_VERSION_SIDECAR)

    def test_readable_sidecar_saves_exactly_as_before(self):
        recipe_module.save_sidecar(Recipe(ops=[]), self.src)
        result = self.save()
        self.assertEqual(result["message"], "")
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])

    def test_renderer_note_and_backup_note_are_both_reported(self):
        write_raw_sidecar(self.src, "{not json")
        result = self.save(stub_render(error="deep render unavailable (x)"))
        self.assertEqual(
            result["message"],
            "deep render unavailable (x); "
            + edit_io.UNREADABLE_KEPT_NOTE.format(
                backup="scan.tiff.densilume.unreadable-1.json"
            ),
        )

    def test_a_failed_render_leaves_the_unreadable_sidecar_in_place(self):
        sidecar, data = write_raw_sidecar(self.src, UNKNOWN_OP_SIDECAR)
        result = self.save(stub_render(ok=False, error="boom"))
        self.assertFalse(result["ok"])
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class EditPaneToastTests(unittest.TestCase):
    """The Edit pane's toast now shows a successful save's note."""

    def toasts_for(self, result):
        from studio.ui.edit_page import EditPage

        tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, tmp, True)
        page = EditPage(presets_dir=tmp / "presets")
        toasts = []
        with mock.patch.object(page, "_toast", toasts.append):
            page._finish_save(result)
        return toasts

    def test_clean_save_toast_is_unchanged(self):
        toasts = self.toasts_for(
            {"ok": True, "render": "/x/a_edited.tiff", "sidecar": "s", "message": ""}
        )
        self.assertEqual(toasts, ["Saved a_edited.tiff and its settings"])

    def test_a_save_note_is_shown_after_the_saved_line(self):
        toasts = self.toasts_for(
            {"ok": True, "render": "/x/a_edited.tiff", "sidecar": "s",
             "message": "the settings file this version could not read was kept "
                        "as a.tiff.densilume.unreadable-1.json"}
        )
        self.assertEqual(
            toasts,
            [
                "Saved a_edited.tiff and its settings — the settings file this "
                "version could not read was kept as a.tiff.densilume.unreadable-1.json"
            ],
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowSaveTests(_SidecarWindowCase):
    """Save Settings to Capture over an unreadable or output-carrying sidecar."""

    def save(self, window, capture, **settings):
        exposure = window._canvas.exposures[0]
        exposure["capture_path"] = str(capture)
        exposure.update(settings)
        toasts = []
        with mock.patch.object(window, "_toast", toasts.append):
            window._on_save_recipe(None)
        return toasts

    def check_kept(self, sidecar_data):
        capture = write_capture(self.tmp / "roll.tiff")
        before = capture.read_bytes()
        _sidecar, data = write_raw_sidecar(capture, sidecar_data)
        window = self.make_window()

        toasts = self.save(window, capture, sharpen=2.0)

        backup = self.tmp / "roll.tiff.densilume.unreadable-1.json"
        self.assertEqual(backup.read_bytes(), data)
        saved = recipe_module.load(recipe_module.sidecar_path(capture))
        self.assertEqual([op["op"] for op in saved.ops], ["sharpen"])
        self.assertEqual(
            toasts,
            [
                "Settings saved beside roll.tiff — the settings file this version "
                "could not read was kept as roll.tiff.densilume.unreadable-1.json"
            ],
        )
        self.assertEqual(capture.read_bytes(), before)

    def test_unknown_op_sidecar_survives_save_settings_to_capture(self):
        self.check_kept(UNKNOWN_OP_SIDECAR)

    def test_newer_op_version_sidecar_survives_save_settings_to_capture(self):
        self.check_kept(NEWER_VERSION_SIDECAR)

    def test_the_existing_output_block_is_kept(self):
        capture = write_capture(self.tmp / "deep.tiff")
        before = capture.read_bytes()
        recipe_module.save_sidecar(
            Recipe(ops=[LEVELS], output={"depth": "16-gray", "icc": None, "size": None}),
            capture,
        )
        window = self.make_window()

        toasts = self.save(window, capture, sharpen=2.0)

        saved = recipe_module.load(recipe_module.sidecar_path(capture))
        self.assertEqual(saved.output["depth"], "16-gray")
        self.assertEqual(toasts, ["Settings saved beside deep.tiff"])
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])
        self.assertEqual(capture.read_bytes(), before)

    def test_without_an_existing_sidecar_the_output_is_the_default(self):
        capture = write_capture(self.tmp / "new.tiff")
        window = self.make_window()
        self.save(window, capture, sharpen=2.0)
        saved = recipe_module.load(recipe_module.sidecar_path(capture))
        self.assertEqual(saved.output, recipe_module.DEFAULT_OUTPUT)


if __name__ == "__main__":
    unittest.main()
