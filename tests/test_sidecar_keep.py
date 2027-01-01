"""Issue #144 — a settings sidecar this build cannot read is never destroyed.

``recipe.load`` rejects an unknown op id and an op version this build does
not implement, so a sidecar written by a NEWER build (or edited by hand)
looks unreadable to an older one. Before #144 every writer then replaced
it. Now ``recipe.save_sidecar_with_backup`` copies its bytes to the first
free ``<capture>.lumenosity.unreadable-<n>.json``, and only a completed
write of the new sidecar replaces the original (a failed write removes
the copy and leaves the original in place). The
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
import os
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
from tests import gui_harness as harness  # noqa: E402
from tests.test_edit_io import make_scratch_dir, make_tiff, stub_render  # noqa: E402
from tests.test_preview_seam import (  # noqa: E402
    GTK_AVAILABLE,
    _SidecarWindowCase,
    write_capture,
)

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}

#: A sidecar a NEWER build might write: an op id this build does not have.
UNKNOWN_OP_SIDECAR = {
    "schema": "lumenosity.recipe/1",
    "source": None,
    "ops": [LEVELS, {"op": "film_grain_v9", "v": 1, "amount": 3}],
    "output": {"depth": "8", "icc": None, "size": None},
}

#: ... or a version of a known op this build does not implement.
NEWER_VERSION_SIDECAR = {
    "schema": "lumenosity.recipe/1",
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
    """``save_sidecar_with_backup`` / ``save_sidecar`` (``studio/recipe.py``)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.capture = make_tiff(self.tmp / "frame.tiff")
        self.capture_bytes = self.capture.read_bytes()

    def tearDown(self):
        self.assertEqual(self.capture.read_bytes(), self.capture_bytes)

    def backup(self, n):
        return self.tmp / f"frame.tiff.lumenosity.unreadable-{n}.json"

    def backups(self):
        return sorted(self.tmp.glob("*.unreadable-*"))

    def save(self, ops=(LEVELS,)):
        return recipe_module.save_sidecar_with_backup(
            Recipe(ops=list(ops)), self.capture
        )

    def test_unknown_op_sidecar_is_kept_with_identical_bytes(self):
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        written, kept = self.save()
        self.assertEqual(written, sidecar)
        self.assertEqual(kept, self.backup(1))
        self.assertEqual(kept.read_bytes(), data)
        self.assertEqual(recipe_module.load(sidecar).ops, [LEVELS])
        self.assertEqual(self.backups(), [self.backup(1)])

    def test_newer_op_version_sidecar_is_kept_with_identical_bytes(self):
        _sidecar, data = write_raw_sidecar(self.capture, NEWER_VERSION_SIDECAR)
        _written, kept = self.save()
        self.assertEqual(kept.read_bytes(), data)

    def test_readable_or_missing_sidecar_is_replaced_with_no_backup(self):
        _written, kept = self.save(ops=[])
        self.assertIsNone(kept)
        written, kept = self.save()
        self.assertIsNone(kept)
        self.assertEqual(recipe_module.load(written).ops, [LEVELS])
        self.assertEqual(self.backups(), [])

    def test_an_earlier_backup_is_never_overwritten(self):
        self.backup(1).write_text("earlier backup", encoding="utf-8")
        _sidecar, data = write_raw_sidecar(self.capture, "{not json")
        _written, kept = self.save()
        self.assertEqual(kept, self.backup(2))
        self.assertEqual(kept.read_bytes(), data)
        self.assertEqual(self.backup(1).read_text(encoding="utf-8"), "earlier backup")

    def test_a_dangling_symlink_at_a_backup_name_is_skipped(self):
        # Path.exists() follows the link and called it free, but the
        # exclusive create rejected it: the save looped forever.
        _sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        os.symlink(self.tmp / "nonexistent", self.backup(1))
        _written, kept = self.save()
        self.assertEqual(kept, self.backup(2))
        self.assertEqual(kept.read_bytes(), data)
        self.assertTrue(self.backup(1).is_symlink())  # left as it was

    def test_save_sidecar_keeps_an_unreadable_file_then_writes(self):
        _sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        written = recipe_module.save_sidecar(Recipe(ops=[LEVELS]), self.capture)
        self.assertEqual(recipe_module.load(written).ops, [LEVELS])
        self.assertEqual(self.backup(1).read_bytes(), data)

    def test_a_failed_write_leaves_the_original_and_no_backup(self):
        # The original is only replaced once the new sidecar is written;
        # until then the copy is removed again, so retries add nothing.
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        with mock.patch.object(
            recipe_module, "save", side_effect=OSError(28, "No space left on device")
        ):
            for _attempt in range(3):
                with self.assertRaises(OSError):
                    self.save()
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(self.backups(), [])

    def test_a_write_that_fails_on_disk_leaves_the_original(self):
        # The real ``save`` failing (its temp path is a folder), not a mock.
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        (self.tmp / (sidecar.name + ".tmp")).mkdir()
        with self.assertRaises(OSError):
            self.save()
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(self.backups(), [])

    def test_the_backup_is_a_hard_link_to_the_original(self):
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        inode = sidecar.stat().st_ino
        _written, kept = self.save()
        self.assertEqual(kept.stat().st_ino, inode)  # the original file itself
        self.assertNotEqual(sidecar.stat().st_ino, inode)
        self.assertEqual(kept.read_bytes(), data)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads anything")
    def test_a_sidecar_with_no_read_permission_is_kept_too(self):
        # The hard link needs no read access, so even a file this user
        # cannot open is kept rather than replaced.
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        sidecar.chmod(0)
        try:
            _written, kept = self.save()
        finally:
            for path in self.tmp.iterdir():
                path.chmod(0o644)
        self.assertEqual(kept.read_bytes(), data)

    def test_without_hard_links_the_bytes_are_copied(self):
        # e.g. a FAT/exFAT scan drive, where link() fails with EPERM.
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        with mock.patch.object(
            recipe_module.os, "link", side_effect=PermissionError(1, "no links")
        ):
            _written, kept = self.save()
        self.assertEqual(kept, self.backup(1))
        self.assertEqual(kept.read_bytes(), data)
        self.assertEqual(recipe_module.load(sidecar).ops, [LEVELS])

    def test_a_backup_that_cannot_be_written_refuses_the_save(self):
        sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        real_open = open

        def failing_open(path, mode="r", *args, **kwargs):
            if "x" in mode:
                raise PermissionError("read-only folder")
            return real_open(path, mode, *args, **kwargs)

        with mock.patch("builtins.open", failing_open), mock.patch.object(
            recipe_module.os, "link", side_effect=PermissionError(13, "read-only")
        ):
            with self.assertRaises(OSError):
                recipe_module.save_sidecar(Recipe(ops=[LEVELS]), self.capture)
        self.assertEqual(sidecar.read_bytes(), data)  # untouched
        self.assertEqual(self.backups(), [])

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

        with mock.patch("builtins.open", full_disk_open), mock.patch.object(
            recipe_module.os, "link", side_effect=PermissionError(1, "no links")
        ):
            with self.assertRaises(OSError):
                self.save()
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(self.backups(), [])

    def test_bad_arguments_raise_value_error_and_keep_nothing(self):
        _sidecar, data = write_raw_sidecar(self.capture, UNKNOWN_OP_SIDECAR)
        with self.assertRaises(ValueError):
            recipe_module.save_sidecar({"ops": []}, self.capture)
        with self.assertRaises(ValueError):
            recipe_module.save_sidecar_with_backup(Recipe(), "")
        self.assertEqual(recipe_module.sidecar_path(self.capture).read_bytes(), data)
        self.assertEqual(self.backups(), [])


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
        # Opening it falls back to defaults, exactly as before #144. These
        # fixtures are files a newer build wrote, which #159 words as such.
        _recipe, note = edit_io.open_for_edit(self.src)
        self.assertIn("saved by a newer version of Lumenosity", note)

        result = self.save()

        backup = self.tmp / "scan.tiff.lumenosity.unreadable-1.json"
        self.assertTrue(result["ok"], result)
        self.assertEqual(backup.read_bytes(), data)
        self.assertEqual(
            result["message"],
            "the settings file saved by a newer version of Lumenosity was kept "
            f"as {backup.name}",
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
                backup="scan.tiff.lumenosity.unreadable-1.json"
            ),
        )

    def test_a_failed_sidecar_write_leaves_the_unreadable_sidecar_in_place(self):
        sidecar, data = write_raw_sidecar(self.src, UNKNOWN_OP_SIDECAR)
        with mock.patch.object(recipe_module, "save", side_effect=OSError("disk full")):
            result = self.save()
        self.assertFalse(result["ok"])
        self.assertEqual(result["message"], "disk full")
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])

    def test_the_result_names_the_backup(self):
        write_raw_sidecar(self.src, UNKNOWN_OP_SIDECAR)
        result = self.save()
        self.assertEqual(
            result["backup"], str(self.tmp / "scan.tiff.lumenosity.unreadable-1.json")
        )
        self.assertIsNone(self.save()["backup"])  # now readable: nothing kept

    def test_batch_kept_part_counts_results_with_a_backup(self):
        self.assertEqual(edit_io.batch_kept_part([]), "")
        self.assertEqual(edit_io.batch_kept_part([{"ok": True, "backup": None}]), "")
        self.assertEqual(
            edit_io.batch_kept_part(
                [{"backup": "a"}, {"backup": None}, {"backup": "b"}, "junk"]
            ),
            "; 2 settings file(s) this version could not read kept",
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
        with mock.patch.object(page, "show_toast", toasts.append, create=True):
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
                        "as a.tiff.lumenosity.unreadable-1.json"}
        )
        self.assertEqual(
            toasts,
            [
                "Saved a_edited.tiff and its settings — the settings file this "
                "version could not read was kept as a.tiff.lumenosity.unreadable-1.json"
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
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window._on_save_recipe(None)
        return toasts

    def check_kept(self, sidecar_data):
        capture = write_capture(self.tmp / "roll.tiff")
        before = capture.read_bytes()
        _sidecar, data = write_raw_sidecar(capture, sidecar_data)
        window = self.make_window()

        toasts = self.save(window, capture, sharpen=2.0)

        backup = self.tmp / "roll.tiff.lumenosity.unreadable-1.json"
        self.assertEqual(backup.read_bytes(), data)
        saved = recipe_module.load(recipe_module.sidecar_path(capture))
        self.assertEqual([op["op"] for op in saved.ops], ["sharpen"])
        self.assertEqual(
            toasts,
            [
                "Settings saved beside roll.tiff — the settings file saved by a "
                "newer version of Lumenosity was kept as "
                "roll.tiff.lumenosity.unreadable-1.json"
            ],
        )
        self.assertEqual(capture.read_bytes(), before)

    def test_unknown_op_sidecar_survives_save_settings_to_capture(self):
        self.check_kept(UNKNOWN_OP_SIDECAR)

    def test_newer_op_version_sidecar_survives_save_settings_to_capture(self):
        self.check_kept(NEWER_VERSION_SIDECAR)

    def test_a_failed_write_leaves_the_unreadable_sidecar_in_place(self):
        capture = write_capture(self.tmp / "full.tiff")
        sidecar, data = write_raw_sidecar(capture, UNKNOWN_OP_SIDECAR)
        window = self.make_window()

        with mock.patch.object(recipe_module, "save", side_effect=OSError("disk full")):
            toasts = self.save(window, capture, sharpen=2.0)

        self.assertEqual(toasts, [])
        [banner] = harness.banner_texts(window)
        self.assertTrue(banner.startswith("Settings could not be saved: disk full. "))
        self.assertEqual(sidecar.read_bytes(), data)
        self.assertEqual(list(self.tmp.glob("*.unreadable-*")), [])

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
