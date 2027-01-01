"""Named setting presets — ``studio/presets.py`` (issue #75, PAR-05).

Pure, headless tests for the preset file format and API: save/load
round trip, replacement, listing (sorted, corrupt files skipped),
delete, the ValueError contract matrix and name sanitising (traversal
can never survive). Every call gets a temp directory — the real
``~/.config`` is never touched. No scanner, no GTK.

Issue: https://github.com/NRC2021/densilume/issues/75
Issue #199 (``PresetCollisionTests``): two names that share one file
name never overwrite each other, and a failed save leaves no temp file.

Run from the repo root:

    python3 -m unittest tests.test_presets -v
"""

import errno
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import presets  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
GRAIN = {"op": "grain", "v": 1, "strength": 2}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-presets-tests-", dir=_SCRATCH_BASE)).resolve()


class PresetPathTests(unittest.TestCase):
    """default_presets_dir and preset_filename rules."""

    def test_default_dir_is_under_config(self):
        """The default is ~/.config/lumenosity/presets (never created here; #420)."""
        path = presets.default_presets_dir()
        self.assertTrue(str(path).endswith(".config/lumenosity/presets"))
        self.assertEqual(path, Path.home() / ".config" / "lumenosity" / "presets")

    def test_filename_sanitises(self):
        """A display name becomes one safe .json component."""
        self.assertEqual(presets.preset_filename("My Preset"), "My-Preset.json")
        self.assertEqual(presets.preset_filename("warm  look"), "warm-look.json")

    def test_traversal_never_survives(self):
        """"../x" sanitises to a plain file name inside the directory."""
        self.assertEqual(presets.preset_filename("../x"), "x.json")
        self.assertEqual(presets.preset_filename("/abs/path"), "abs-path.json")
        self.assertEqual(presets.preset_filename(".hidden"), "hidden.json")

    def test_unusable_names_raise(self):
        """Nothing usable as a file name (or a non-str) raises ValueError."""
        with self.assertRaises(ValueError):
            presets.preset_filename("..")
        with self.assertRaises(ValueError):
            presets.preset_filename("")
        with self.assertRaises(ValueError):
            presets.preset_filename(None)


class PresetRoundTripTests(unittest.TestCase):
    """save_preset / load_preset / list_presets / delete_preset."""

    def setUp(self):
        self.dir = make_scratch_dir()

    def test_save_then_load_round_trips(self):
        """Name and ops survive the round trip exactly."""
        path = presets.save_preset(self.dir, "My Preset", [LEVELS, GRAIN])
        self.assertTrue(path.is_file())
        self.assertEqual(path.parent, self.dir)
        loaded = presets.load_preset(self.dir, "My Preset")
        self.assertEqual(loaded["name"], "My Preset")
        self.assertEqual(loaded["ops"], [LEVELS, GRAIN])

    def test_save_the_same_name_twice_replaces(self):
        """One file, holding the new ops."""
        presets.save_preset(self.dir, "Same", [LEVELS])
        presets.save_preset(self.dir, "Same", [GRAIN])
        self.assertEqual(len(list(self.dir.glob("*.json"))), 1)
        self.assertEqual(presets.load_preset(self.dir, "Same")["ops"], [GRAIN])

    def test_list_is_sorted_and_skips_corrupt_files(self):
        """Case-insensitive sort; hand-written corrupt files are skipped."""
        for name in ("beta", "Alpha", "gamma"):
            presets.save_preset(self.dir, name, [LEVELS])
        (self.dir / "corrupt.json").write_text("{not json", encoding="utf-8")
        (self.dir / "wrong-schema.json").write_text(
            '{"schema": "densilume.preset/0", "name": "old", "ops": []}',
            encoding="utf-8",
        )
        self.assertEqual(presets.list_presets(self.dir), ["Alpha", "beta", "gamma"])

    def test_missing_directory_lists_empty(self):
        """A directory that does not exist gives []."""
        self.assertEqual(presets.list_presets(self.dir / "nope"), [])

    def test_delete_returns_true_then_false(self):
        """delete_preset reports whether a file was removed."""
        presets.save_preset(self.dir, "Gone", [LEVELS])
        self.assertTrue(presets.delete_preset(self.dir, "Gone"))
        self.assertFalse(presets.delete_preset(self.dir, "Gone"))
        self.assertEqual(presets.list_presets(self.dir), [])

    def test_traversal_save_stays_inside_the_directory(self):
        """"../x" writes and reads a plain file inside the directory."""
        path = presets.save_preset(self.dir, "../x", [LEVELS])
        self.assertEqual(path, self.dir / "x.json")
        self.assertEqual(presets.load_preset(self.dir, "../x")["ops"], [LEVELS])

    def test_load_missing_raises(self):
        """Loading a preset that is not there raises ValueError."""
        with self.assertRaises(ValueError):
            presets.load_preset(self.dir, "Nope")

    def test_load_bad_json_raises(self):
        """A hand-corrupted file raises ValueError when loaded."""
        (self.dir / "broken.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            presets.load_preset(self.dir, "broken")

    def test_load_wrong_schema_raises(self):
        """A foreign schema raises ValueError when loaded."""
        (self.dir / "old.json").write_text(
            '{"schema": 2, "name": "old", "ops": []}', encoding="utf-8"
        )
        with self.assertRaises(ValueError):
            presets.load_preset(self.dir, "old")


class PresetValidationTests(unittest.TestCase):
    """The ValueError contract for names and ops."""

    def setUp(self):
        self.dir = make_scratch_dir()

    def test_empty_name_raises(self):
        """An empty (or whitespace) name raises ValueError."""
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, "", [LEVELS])
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, "   ", [LEVELS])

    def test_too_long_name_raises(self):
        """A name longer than NAME_MAX raises ValueError."""
        self.assertEqual(presets.NAME_MAX, 64)
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, "x" * 65, [LEVELS])

    def test_empty_ops_raise(self):
        """A preset with no ops raises ValueError."""
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, "Empty", [])

    def test_unknown_op_raises(self):
        """An unknown op id raises ValueError."""
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, "Bad", [{"op": "banana", "v": 1}])

    def test_out_of_order_ops_raise(self):
        """Ops out of the canonical order raise ValueError."""
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, "Order", [GRAIN, LEVELS])

    def test_non_string_name_raises(self):
        """A non-str name raises ValueError."""
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, 7, [LEVELS])

    def test_real_ops_validate(self):
        """The ops used above are real issue #71 ops (sanity)."""
        self.assertEqual(
            Recipe(ops=[LEVELS, GRAIN]).ops, [LEVELS, GRAIN]
        )


class PresetCollisionTests(unittest.TestCase):
    """Issue #199: similar names never overwrite; failed saves clean up.

    Run: python3 -m unittest tests.test_presets.PresetCollisionTests -v
    """

    def setUp(self):
        self.dir = make_scratch_dir()

    def test_similar_name_is_refused_and_original_survives(self):
        """#199: "B/W punchy" after "B&W punchy" is refused; the first keeps its ops."""
        self.assertEqual(
            presets.preset_filename("B&W punchy"),
            presets.preset_filename("B/W punchy"),
        )
        presets.save_preset(self.dir, "B&W punchy", [LEVELS])
        with self.assertRaises(ValueError) as ctx:
            presets.save_preset(self.dir, "B/W punchy", [GRAIN])
        self.assertIn("A preset with a similar name already exists", str(ctx.exception))
        self.assertIn("B&W punchy", str(ctx.exception))
        loaded = presets.load_preset(self.dir, "B&W punchy")
        self.assertEqual(loaded["name"], "B&W punchy")
        self.assertEqual(loaded["ops"], [LEVELS])
        self.assertEqual(presets.list_presets(self.dir), ["B&W punchy"])
        self.assertEqual(list(self.dir.glob("*.tmp")), [])

    def test_spacing_variant_is_refused(self):
        """#199: names differing only in spaces share a file and are refused."""
        presets.save_preset(self.dir, "warm look", [LEVELS])
        with self.assertRaises(ValueError):
            presets.save_preset(self.dir, "warm  look", [GRAIN])
        self.assertEqual(presets.load_preset(self.dir, "warm look")["ops"], [LEVELS])

    def test_same_name_still_replaces(self):
        """#199: saving the same name again (even with outer spaces) still updates it."""
        presets.save_preset(self.dir, "B&W punchy", [LEVELS])
        presets.save_preset(self.dir, "  B&W punchy  ", [GRAIN])
        self.assertEqual(presets.load_preset(self.dir, "B&W punchy")["ops"], [GRAIN])
        self.assertEqual(presets.list_presets(self.dir), ["B&W punchy"])

    def test_corrupt_file_at_the_same_path_is_replaced(self):
        """#199: a corrupt file is not a preset the menu shows, so it may be replaced."""
        (self.dir / "B-W-punchy.json").write_text("{not json", encoding="utf-8")
        presets.save_preset(self.dir, "B/W punchy", [GRAIN])
        self.assertEqual(presets.load_preset(self.dir, "B/W punchy")["name"], "B/W punchy")

    def test_failed_write_leaves_no_temp_file(self):
        """#199: a save that fails while writing leaves no .json.tmp, and the old preset intact."""
        presets.save_preset(self.dir, "Keep", [LEVELS])
        real_write_text = Path.write_text

        def half_write(path, data, *args, **kwargs):
            real_write_text(path, data[: len(data) // 2], *args, **kwargs)
            raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch.object(Path, "write_text", autospec=True, side_effect=half_write):
            with self.assertRaises(OSError):
                presets.save_preset(self.dir, "Keep", [GRAIN])
            with self.assertRaises(OSError):
                presets.save_preset(self.dir, "New one", [GRAIN])
        self.assertEqual(list(self.dir.glob("*.tmp")), [])
        self.assertEqual(presets.load_preset(self.dir, "Keep")["ops"], [LEVELS])
        self.assertEqual(presets.list_presets(self.dir), ["Keep"])

    def test_failed_rename_leaves_no_temp_file(self):
        """#199: a save whose final rename fails leaves no .json.tmp either."""
        with mock.patch.object(
            presets.os, "replace", side_effect=OSError(errno.EIO, "I/O error")
        ):
            with self.assertRaises(OSError):
                presets.save_preset(self.dir, "Rename fails", [LEVELS])
        self.assertEqual(list(self.dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
