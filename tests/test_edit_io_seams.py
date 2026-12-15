"""Edit targets, ``save_target`` and the batch ``replace_all`` seam —
``studio/edit_io.py`` (issue #75).

Pure, headless file-I/O tests for the extension points downstream work
builds on (issue #112's raw archive and future edit-document kinds).
Every test builds its own source TIFF and records the source's bytes;
``tearDown`` asserts they are unchanged, so the "originals are never
modified" rule is checked after EVERY test. No scanner and no installed
converter is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    python3 -m unittest tests.test_edit_io_seams -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import edit_io  # noqa: E402
from studio.recipe import Recipe, save_sidecar, sidecar_path  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
LEVELS_OTHER = {"op": "levels", "v": 1, "black": 20, "mid": 1.1, "white": 250}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-edit-seams-tests-", dir=_SCRATCH_BASE)).resolve()


def make_tiff(path) -> Path:
    """A small RGB TIFF fixture."""
    Image.new("RGB", (64, 48), (120, 90, 60)).save(path)
    return Path(path)


def stub_render(ok=True, error=None):
    """A render_file stand-in that reports without writing anything."""

    def _render(src, recipe, out, depth="8"):
        return {
            "success": ok,
            "error": error,
            "depth": depth,
            "backend": "stub",
            "bits_per_sample": 8,
            "output_path": str(out),
            "input_unchanged": True,
            "steps": [],
            "recipe_hash": None,
        }

    return _render


class FileTargetTests(unittest.TestCase):
    """file_target: exactly what open_for_edit returns, wrapped."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.src = make_tiff(self.dir / "a.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes, "source was modified")

    def test_target_equals_open_for_edit(self):
        """Same recipe and note as open_for_edit; a plain file target."""
        recipe, note = edit_io.open_for_edit(self.src)
        target = edit_io.file_target(self.src)
        self.assertEqual(target.recipe.to_dict(), recipe.to_dict())
        self.assertEqual(target.note, note)
        self.assertEqual(target.image_path, str(self.src))
        self.assertEqual(target.kind, "file")
        self.assertIsNone(target.save)
        self.assertEqual(target.label or Path(target.image_path).name, "a.tiff")

    def test_corrupt_sidecar_note_is_carried(self):
        """The §3 note comes through exactly as open_for_edit gives it."""
        sidecar = sidecar_path(self.src)
        sidecar.write_text("{not json", encoding="utf-8")
        recipe, note = edit_io.open_for_edit(self.src)
        target = edit_io.file_target(self.src)
        self.assertEqual(target.note, note)
        self.assertEqual(
            target.note,
            "Saved settings for a.tiff could not be read — starting from defaults",
        )
        self.assertEqual(target.recipe.to_dict(), recipe.to_dict())

    def test_bad_input_fails_exactly_like_open_for_edit(self):
        """A bad src raises the same exception from both — nothing rewritten."""
        missing = self.dir / "gone.tiff"
        try:
            edit_io.open_for_edit(missing)
        except Exception as open_exc:
            with self.assertRaises(type(open_exc)) as caught:
                edit_io.file_target(missing)
            self.assertEqual(str(caught.exception), str(open_exc))
        else:
            self.fail("open_for_edit accepted a missing file")


class SaveTargetTests(unittest.TestCase):
    """save_target: save_edit's dict shape, custom hooks, never a raise."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.src = make_tiff(self.dir / "a.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes, "source was modified")

    def test_no_custom_save_matches_save_edit(self):
        """With no hook the dict is save_edit's, byte for byte the same."""
        target = edit_io.file_target(self.src)
        recipe = Recipe(ops=[LEVELS])
        via_target = edit_io.save_target(target, recipe, render_file=stub_render())
        via_save = edit_io.save_edit(self.src, recipe, render_file=stub_render())
        self.assertTrue(via_target["ok"], via_target["message"])
        self.assertEqual(sorted(via_target), ["backup", "message", "ok", "render", "sidecar"])
        self.assertEqual(via_target, via_save)

    def test_no_custom_save_writes_the_same_file_as_save_edit(self):
        """REAL renders: identical bytes on disk, the same sidecar."""
        target = edit_io.file_target(self.src)
        recipe = Recipe(
            ops=[LEVELS],
            output={"depth": "8", "icc": "srgb", "size": None},
            app="edit-io-seams-test",
        )
        via_target = edit_io.save_target(target, recipe)
        via_save = edit_io.save_edit(self.src, recipe)
        self.assertTrue(via_target["ok"], via_target["message"])
        self.assertTrue(via_save["ok"], via_save["message"])
        self.assertEqual(via_target["message"], "")
        self.assertEqual(via_target["sidecar"], via_save["sidecar"])
        self.assertEqual(
            Path(via_target["render"]).read_bytes(),
            Path(via_save["render"]).read_bytes(),
            "save_target rendered different bytes than save_edit",
        )

    def test_custom_save_is_called_and_its_result_returned(self):
        """The hook runs with the recipe; its dict comes back unchanged."""
        calls = []

        def _save(recipe):
            calls.append(recipe)
            return {"ok": True, "render": "from-the-hook", "sidecar": None, "message": ""}

        target = edit_io.EditTarget(
            image_path=str(self.src), recipe=Recipe(ops=[LEVELS]), save=_save
        )
        recipe = Recipe(ops=[GRAIN])
        result = edit_io.save_target(target, recipe)
        self.assertEqual(
            result,
            {"ok": True, "render": "from-the-hook", "sidecar": None, "message": ""},
        )
        self.assertEqual(len(calls), 1)
        self.assertIs(calls[0], recipe)
        self.assertFalse((self.dir / "a_edited.tiff").exists())
        self.assertFalse(sidecar_path(self.src).exists())

    def test_save_that_raises_yields_ok_false_and_nothing_escapes(self):
        """A throwing hook becomes a failure dict, never an exception."""

        def _save(recipe):
            raise RuntimeError("the archive is closed")

        target = edit_io.EditTarget(
            image_path=str(self.src), recipe=Recipe(ops=[LEVELS]), save=_save
        )
        result = edit_io.save_target(target, Recipe(ops=[LEVELS]))
        self.assertFalse(result["ok"])
        self.assertIsNone(result["render"])
        self.assertIsNone(result["sidecar"])
        self.assertIn("the archive is closed", result["message"])

    def test_save_target_never_raises(self):
        """A target that is not an EditTarget gives ok=False, not a crash."""
        result = edit_io.save_target(object(), Recipe(ops=[LEVELS]))
        self.assertFalse(result["ok"])
        self.assertEqual(sorted(result), ["backup", "message", "ok", "render", "sidecar"])


class ApplyPresetReplaceAllTests(unittest.TestCase):
    """apply_preset_to_files: the replace_all seam and its neutral default."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.src = make_tiff(self.dir / "a.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes, "source was modified")

    def test_replace_all_removes_ops_not_in_the_preset(self):
        """replace_all=True drops every op the preset does not carry."""
        save_sidecar(
            Recipe(ops=[LEVELS, GRAIN], output={"depth": "8", "icc": "srgb", "size": None}),
            self.src,
        )
        results = edit_io.apply_preset_to_files(
            [self.src], [LEVELS_OTHER], replace_all=True
        )
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results[0]["message"])
        self.assertEqual(results[0]["path"], str(self.src))
        reopened, note = edit_io.open_for_edit(self.src)
        self.assertIsNone(note)
        self.assertEqual(reopened.ops, [LEVELS_OTHER])

    def test_default_merge_still_adds_or_replaces_without_removing(self):
        """Behaviour-neutral: without replace_all nothing is ever removed."""
        save_sidecar(
            Recipe(ops=[LEVELS, GRAIN], output={"depth": "8", "icc": "srgb", "size": None}),
            self.src,
        )
        results = edit_io.apply_preset_to_files([self.src], [LEVELS_OTHER])
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results[0]["message"])
        reopened, note = edit_io.open_for_edit(self.src)
        self.assertIsNone(note)
        self.assertEqual(reopened.ops, [LEVELS_OTHER, GRAIN])


if __name__ == "__main__":
    unittest.main()
