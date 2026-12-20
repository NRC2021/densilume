"""Open, save and batch-apply for the Edit pane — ``studio/edit_io.py``
(issue #75, PAR-05).

Pure, headless file-I/O tests. Every test builds its own source TIFF and
records the source's bytes; ``tearDown`` asserts they are unchanged, so
the "originals are never modified" rule is checked after EVERY test.
Acceptance 1 (edit an existing TIFF with no scanner present) and
acceptance 2 (a preset on 3 files gives 3 renders and 3 sidecars) run
with the real ``render_file`` — no scanner, no installed converter is
ever touched.

``OpenOnlyOwnSettingsTests`` covers issue #194: a file opens with only
the settings saved for its own pixels, never its capture's.

Issue: https://github.com/NRC2021/densilume/issues/75
Issue: https://github.com/NRC2021/densilume/issues/194

Run from the repo root:

    python3 -m unittest tests.test_edit_io -v
"""

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import edit_io, presets  # noqa: E402
from studio.recipe import (  # noqa: E402
    Recipe,
    load as load_recipe,
    load_sidecar,
    save_sidecar,
    sidecar_path,
    source_from_file,
)

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
SHARPEN = {"op": "sharpen", "v": 1, "amount": 1.5}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-edit-io-tests-", dir=_SCRATCH_BASE)).resolve()


def make_tiff(path) -> Path:
    """A small RGB TIFF fixture."""
    Image.new("RGB", (64, 48), (120, 90, 60)).save(path)
    return Path(path)


def stub_render(ok=True, error=None, raise_exc=None):
    """A render_file stand-in that reports without writing anything."""

    def _render(src, recipe, out, depth="8"):
        if raise_exc is not None:
            raise raise_exc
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


class EditedOutputPathTests(unittest.TestCase):
    """edited_output_path: the first free name, never an overwrite."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.src = make_tiff(self.dir / "a.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes, "source was modified")

    def test_first_free_name(self):
        """a.tiff gives a_edited.tiff, never the source itself."""
        out = edit_io.edited_output_path(self.src)
        self.assertEqual(out, self.dir / "a_edited.tiff")
        self.assertNotEqual(out, self.src)

    def test_existing_output_gets_the_next_number(self):
        """With a_edited.tiff present: a_edited-2.tiff, then -3."""
        make_tiff(self.dir / "a_edited.tiff")
        self.assertEqual(edit_io.edited_output_path(self.src), self.dir / "a_edited-2.tiff")
        make_tiff(self.dir / "a_edited-2.tiff")
        self.assertEqual(edit_io.edited_output_path(self.src), self.dir / "a_edited-3.tiff")

    def test_tif_suffix_accepted(self):
        """".tif" is accepted; the output is still .tiff."""
        other = make_tiff(self.dir / "b.tif")
        self.assertEqual(edit_io.edited_output_path(other), self.dir / "b_edited.tiff")

    def test_non_tiff_raises(self):
        """A .png path raises ValueError."""
        with self.assertRaises(ValueError):
            edit_io.edited_output_path(self.dir / "x.png")


class OpenForEditTests(unittest.TestCase):
    """open_for_edit: sidecar states, default recipe, the §3 note."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.src = make_tiff(self.dir / "a.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes, "source was modified")

    def test_no_sidecar_gives_defaults(self):
        """Missing sidecar: empty ops and the right sha256/size."""
        recipe, note = edit_io.open_for_edit(self.src)
        self.assertIsNone(note)
        self.assertEqual(recipe.ops, [])
        self.assertEqual(recipe.source["sha256"], hashlib.sha256(self.src_bytes).hexdigest())
        self.assertEqual(recipe.source["size"], [64, 48])

    def test_valid_sidecar_gives_its_recipe(self):
        """A saved sidecar round-trips into the opening recipe."""
        save_sidecar(Recipe(ops=[LEVELS, GRAIN], output={"depth": "8", "icc": "srgb", "size": None}), self.src)
        recipe, note = edit_io.open_for_edit(self.src)
        self.assertIsNone(note)
        self.assertEqual(recipe.ops, [LEVELS, GRAIN])
        self.assertEqual(recipe.output, {"depth": "8", "icc": "srgb", "size": None})

    def test_corrupt_sidecar_gives_defaults_and_the_note(self):
        """A broken sidecar: defaults plus the fixed §3 note."""
        sidecar = sidecar_path(self.src)
        sidecar.write_text("{not json", encoding="utf-8")
        before = sidecar.read_bytes()
        recipe, note = edit_io.open_for_edit(self.src)
        self.assertEqual(recipe.ops, [])
        self.assertEqual(
            note,
            "Saved settings for a.tiff could not be read — starting from defaults",
        )
        self.assertEqual(sidecar.read_bytes(), before, "sidecar was modified")


class SaveEditTests(unittest.TestCase):
    """save_edit: acceptance 1, never-overwrite, honest failures."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.src = make_tiff(self.dir / "a.tiff")
        self.src_bytes = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.src_bytes, "source was modified")

    def test_acceptance_edit_with_no_scanner(self):
        """REAL render_file: new TIFF + sidecar; reopen gives the recipe."""
        recipe = Recipe(
            ops=[LEVELS, GRAIN],
            output={"depth": "8", "icc": "srgb", "size": None},
            app="edit-io-test",
        )
        result = edit_io.save_edit(self.src, recipe)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["message"], "")
        self.assertEqual(result["render"], str(self.dir / "a_edited.tiff"))
        self.assertEqual(result["sidecar"], str(sidecar_path(self.src)))
        rendered = Path(result["render"])
        self.assertTrue(rendered.is_file())
        self.assertTrue(sidecar_path(self.src).is_file())
        with Image.open(rendered) as image:
            self.assertEqual(image.size, (64, 48))
        reopened, note = edit_io.open_for_edit(self.src)
        self.assertIsNone(note)
        self.assertEqual(reopened.ops, [LEVELS, GRAIN])
        self.assertEqual(reopened.output, recipe.output)
        self.assertEqual(reopened.app, "edit-io-test")

    def test_save_never_overwrites_a_render(self):
        """A second save takes the next free name; the first is untouched."""
        first = make_tiff(self.dir / "a_edited.tiff")
        first_bytes = first.read_bytes()
        result = edit_io.save_edit(self.src, Recipe(ops=[LEVELS]))
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(result["render"], str(self.dir / "a_edited-2.tiff"))
        self.assertEqual(first.read_bytes(), first_bytes, "existing render was overwritten")

    def test_render_failure_writes_no_sidecar(self):
        """A failed render gives ok=False and no sidecar."""
        result = edit_io.save_edit(
            self.src, Recipe(ops=[LEVELS]), render_file=stub_render(ok=False, error="boom")
        )
        self.assertFalse(result["ok"])
        self.assertIsNone(result["render"])
        self.assertIsNone(result["sidecar"])
        self.assertEqual(result["message"], "boom")
        self.assertFalse(sidecar_path(self.src).exists())

    def test_save_edit_never_raises(self):
        """A render_file that raises OSError gives ok=False, not a crash."""
        result = edit_io.save_edit(
            self.src,
            Recipe(ops=[LEVELS]),
            render_file=stub_render(raise_exc=OSError("disk gone")),
        )
        self.assertFalse(result["ok"])
        self.assertIsNone(result["sidecar"])
        self.assertIn("disk gone", result["message"])

    def test_bad_recipe_returns_a_failure_dict(self):
        """A non-Recipe parameter fails in the result dict, never raises."""
        result = edit_io.save_edit(self.src, {"ops": []}, render_file=stub_render())
        self.assertFalse(result["ok"])
        self.assertIn("Recipe", result["message"])

    def test_output_depth_is_passed_through(self):
        """The render is asked for recipe.output["depth"] (decision E8)."""
        seen = {}

        def _render(src, recipe, out, depth="8"):
            seen["depth"] = depth
            return {"success": True, "error": None}

        recipe = Recipe(ops=[LEVELS], output={"depth": "8", "icc": None, "size": None})
        result = edit_io.save_edit(self.src, recipe, render_file=_render)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(seen["depth"], "8")


class SaveEditDepthTests(unittest.TestCase):
    """save_edit renders every recipe depth the renderer can write (#156)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        # addCleanup, not tearDown: a failed byte check below must not leave
        # the scratch directory behind.
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.src = make_tiff(self.tmp / "scan.tiff")
        self.before = self.src.read_bytes()

    def tearDown(self):
        self.assertEqual(self.src.read_bytes(), self.before)

    def test_sixteen_and_forty_eight_bit_recipes_save(self):
        for depth in ("16-gray", "48-rgb"):
            with self.subTest(depth=depth):
                recipe = Recipe(ops=[LEVELS], output={"depth": depth, "icc": None, "size": None})
                result = edit_io.save_edit(self.src, recipe)
                self.assertTrue(result["ok"], result)
                self.assertTrue(Path(result["render"]).is_file())

    def test_sixty_four_bit_recipe_fails_honestly(self):
        recipe = Recipe(ops=[LEVELS], output={"depth": "64-rgba", "icc": None, "size": None})
        result = edit_io.save_edit(self.src, recipe)
        self.assertFalse(result["ok"])
        self.assertIn("64-rgba", result["message"])


class ApplyPresetTests(unittest.TestCase):
    """apply_preset_to_files: acceptance 2, honest stop, per-file failures."""

    def setUp(self):
        self.dir = make_scratch_dir()
        self.preset_dir = make_scratch_dir()
        self.sources = []
        self.bytes_before = {}
        for name in ("a.tiff", "b.tiff", "c.tiff"):
            path = make_tiff(self.dir / name)
            self.sources.append(path)
            self.bytes_before[str(path)] = path.read_bytes()

    def tearDown(self):
        for path in self.sources:
            self.assertEqual(
                path.read_bytes(),
                self.bytes_before[str(path)],
                f"source {path.name} was modified",
            )

    def test_acceptance_preset_on_three_files(self):
        """REAL renders: 3 results, 3 edited TIFFs, 3 sidecars."""
        presets.save_preset(self.preset_dir, "Warm", [LEVELS, GRAIN])
        loaded = presets.load_preset(self.preset_dir, "Warm")
        calls = []
        results = edit_io.apply_preset_to_files(
            self.sources,
            loaded["ops"],
            progress=lambda index, total, result: calls.append((index, total)),
        )
        self.assertEqual(len(results), 3)
        self.assertTrue(all(item["ok"] for item in results), results)
        self.assertEqual(calls, [(1, 3), (2, 3), (3, 3)])
        for source, result in zip(self.sources, results):
            self.assertEqual(result["path"], str(source))
            self.assertEqual(result["render"], str(source.with_name(f"{source.stem}_edited.tiff")))
            self.assertTrue(Path(result["render"]).is_file())
            self.assertTrue(sidecar_path(source).is_file())
            reopened, note = edit_io.open_for_edit(source)
            self.assertIsNone(note)
            self.assertEqual(reopened.ops, [LEVELS, GRAIN])

    def test_stop_between_files_is_honest(self):
        """stop_check True after the first file: 1 result, 1 render."""
        state = {"count": 0}

        def stop_after_first():
            state["count"] += 1
            return state["count"] > 1

        results = edit_io.apply_preset_to_files(
            self.sources, [LEVELS], stop_check=stop_after_first
        )
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0]["ok"], results[0]["message"])
        self.assertTrue(Path(results[0]["render"]).is_file())
        self.assertFalse((self.dir / "b_edited.tiff").exists())
        self.assertFalse((self.dir / "c_edited.tiff").exists())

    def test_one_failure_does_not_stop_the_others(self):
        """A failing file is reported; the batch still finishes."""

        def _render(src, recipe, out, depth="8"):
            if Path(src).name == "b.tiff":
                return {"success": False, "error": "stub says no"}
            return {"success": True, "error": None}

        results = edit_io.apply_preset_to_files(self.sources, [LEVELS], render_file=_render)
        self.assertEqual([item["ok"] for item in results], [True, False, True])
        self.assertEqual(results[1]["message"], "stub says no")
        self.assertFalse(sidecar_path(self.sources[1]).exists())
        self.assertTrue(sidecar_path(self.sources[0]).is_file())

    def test_bad_preset_ops_fail_per_file(self):
        """Invalid ops fail honestly per file and never raise."""
        results = edit_io.apply_preset_to_files(self.sources, [{"op": "banana", "v": 1}])
        self.assertEqual(len(results), 3)
        self.assertTrue(all(not item["ok"] for item in results))
        for item in results:
            self.assertIn("banana", item["message"])

    def test_recipes_merge_into_the_settings_the_caller_shows(self):
        """Issue #197: a path in ``recipes`` merges into THAT recipe.

        a.tiff's caller holds an unsaved Levels change (its sidecar has
        only Grain); b.tiff is not in ``recipes``, so its saved settings
        are used exactly as before.
        """
        save_sidecar(Recipe(ops=[GRAIN]), self.sources[0])
        save_sidecar(Recipe(ops=[GRAIN]), self.sources[1])
        shown = Recipe(ops=[LEVELS])
        results = edit_io.apply_preset_to_files(
            self.sources[:2],
            [SHARPEN],
            recipes={str(self.sources[0]): shown},
        )
        self.assertTrue(all(item["ok"] for item in results), results)
        reopened_a, _note = edit_io.open_for_edit(self.sources[0])
        reopened_b, _note = edit_io.open_for_edit(self.sources[1])
        self.assertEqual(reopened_a.ops, [LEVELS, SHARPEN])
        self.assertEqual(reopened_b.ops, [GRAIN, SHARPEN])
        self.assertEqual(shown.ops, [LEVELS], "the caller's recipe was mutated")


#: File-specific ops (decision D4): retouch strokes (#96) and, once
#: PR #164 lands, densitometer points. Each pair is (this file's op,
#: another file's op).
RETOUCH_OWN = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.9, 0.9]], "radius": 0.05, "hardness": 1.0}
    ],
}
RETOUCH_OTHER = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.1, 0.2]], "radius": 0.02, "hardness": 0.5}
    ],
}
DENSITOMETER_OWN = {"op": "densitometer", "v": 1, "points": [[0.9, 0.9, 1]]}
DENSITOMETER_OTHER = {"op": "densitometer", "v": 1, "points": [[0.1, 0.2, 3]]}


def _densitometer_registered() -> bool:
    """True once the densitometer op exists in this build (PR #164)."""
    from studio import ops

    return "densitometer" in ops.REGISTRY


def _ordered(*op_dicts) -> list:
    """The ops in canonical order (retouch sorts first, densitometer last)."""
    from studio import ops

    return sorted(op_dicts, key=lambda op: ops.CANONICAL_ORDER.index(op["op"]))


class ApplyPresetKeepsFileSpecificOpsTests(unittest.TestCase):
    """apply_preset_to_files never copies file-specific ops (issue #165).

    The ``Settings File…`` path (``replace_all=True``) and the
    ``Apply Preset`` path (a partial merge) both leave each target's own
    strokes/points in place and never apply the incoming ones (decision
    D4). Real renders; the sources, the settings file and the preset
    file are all byte-checked.

    Issue: https://github.com/NRC2021/densilume/issues/165

    Run: ``python3 -m unittest tests.test_edit_io.ApplyPresetKeepsFileSpecificOpsTests -v``
    """

    def setUp(self):
        self.dir = make_scratch_dir()
        self.preset_dir = make_scratch_dir()
        self.a = make_tiff(self.dir / "a.tiff")
        self.b = make_tiff(self.dir / "b.tiff")
        self.watched = [self.a, self.b]
        self._snapshot()

    def _snapshot(self):
        """Record every watched file's bytes (call after the fixtures exist)."""
        self.bytes_before = {str(path): path.read_bytes() for path in self.watched}

    def tearDown(self):
        for path in self.watched:
            self.assertEqual(
                path.read_bytes(),
                self.bytes_before[str(path)],
                f"{path.name} was modified",
            )

    def _check_settings_file(self, own, other):
        """The issue's steps: A's sidecar applied as a whole onto B."""
        save_sidecar(Recipe(ops=[own]), self.b)
        save_sidecar(Recipe(ops=_ordered(other, LEVELS)), self.a)
        settings_file = sidecar_path(self.a)
        self.watched.append(settings_file)
        self._snapshot()
        loaded, _note = edit_io.open_for_edit(self.a)
        results = edit_io.apply_preset_to_files(
            [self.b], loaded.ops, replace_all=True
        )
        self.assertTrue(results[0]["ok"], results[0]["message"])
        reopened, note = edit_io.open_for_edit(self.b)
        self.assertIsNone(note)
        ids = [op["op"] for op in reopened.ops]
        self.assertIn("levels", ids)
        self.assertEqual(ids.count(own["op"]), 1)
        self.assertIn(own, reopened.ops)
        self.assertNotIn(other, reopened.ops)

    def _check_preset(self, own, other):
        """A hand-written preset holding the op, merged onto a file."""
        save_sidecar(Recipe(ops=_ordered(own, GRAIN)), self.b)
        preset_file = presets.save_preset(
            self.preset_dir, "Hand", _ordered(other, LEVELS)
        )
        self.watched.append(preset_file)
        self._snapshot()
        ops = presets.load_preset(self.preset_dir, "Hand")["ops"]
        self.assertIn(other, ops, "the preset file must really hold the op")
        results = edit_io.apply_preset_to_files([self.b], ops)
        self.assertTrue(results[0]["ok"], results[0]["message"])
        reopened, note = edit_io.open_for_edit(self.b)
        self.assertIsNone(note)
        ids = [op["op"] for op in reopened.ops]
        self.assertIn("levels", ids)
        self.assertIn("grain", ids)
        self.assertIn(own, reopened.ops)
        self.assertNotIn(other, reopened.ops)

    def test_settings_file_keeps_the_targets_strokes(self):
        """Settings File…: B keeps its own strokes and gets A's levels."""
        self._check_settings_file(RETOUCH_OWN, RETOUCH_OTHER)

    def test_preset_keeps_the_targets_strokes(self):
        """Apply Preset: a preset's strokes are never applied."""
        self._check_preset(RETOUCH_OWN, RETOUCH_OTHER)

    def test_settings_file_gives_a_stroke_free_target_no_strokes(self):
        """A target without strokes gains none from a whole apply."""
        save_sidecar(Recipe(ops=[GRAIN]), self.b)
        self._snapshot()
        results = edit_io.apply_preset_to_files(
            [self.b], [RETOUCH_OTHER, LEVELS], replace_all=True
        )
        self.assertTrue(results[0]["ok"], results[0]["message"])
        reopened, _note = edit_io.open_for_edit(self.b)
        self.assertEqual(reopened.ops, [LEVELS])

    def _white_balance_after(self, ops, replace_all):
        """B's neutral op after ``ops`` are applied onto B, which has its own."""
        own = {
            "op": "neutral",
            "v": 1,
            "gains": [1.1, 1.0, 0.9],
            "points": [{"x": 0.25, "y": 0.75, "rgb": [120.0, 128.0, 140.0]}],
        }
        save_sidecar(Recipe(ops=_ordered(own, GRAIN)), self.b)
        self._snapshot()
        results = edit_io.apply_preset_to_files([self.b], ops, replace_all=replace_all)
        self.assertTrue(results[0]["ok"], results[0]["message"])
        reopened, _note = edit_io.open_for_edit(self.b)
        return [op for op in reopened.ops if op["op"] == "neutral"]

    def test_settings_file_brings_white_balance_without_neutral_points(self):
        """Issue #80: Settings File… brings A's gains, never A's markers."""
        other = {
            "op": "neutral",
            "v": 1,
            "gains": [0.9, 1.0, 1.2],
            "points": [{"x": 0.6, "y": 0.4, "rgb": [140.0, 128.0, 110.0]}],
        }
        save_sidecar(Recipe(ops=_ordered(other, LEVELS)), self.a)
        settings_file = sidecar_path(self.a)
        self.watched.append(settings_file)
        loaded, _note = edit_io.open_for_edit(self.a)
        self.assertEqual(
            self._white_balance_after(loaded.ops, replace_all=True),
            [{"op": "neutral", "v": 1, "gains": [0.9, 1.0, 1.2]}],
        )

    def test_preset_brings_white_balance_without_neutral_points(self):
        """Issue #80: a hand-written preset's markers are never applied."""
        other = {
            "op": "neutral",
            "v": 1,
            "gains": [0.9, 1.0, 1.2],
            "points": [{"x": 0.6, "y": 0.4, "rgb": [140.0, 128.0, 110.0]}],
        }
        preset_file = presets.save_preset(self.preset_dir, "Hand", _ordered(other, LEVELS))
        self.watched.append(preset_file)
        ops = presets.load_preset(self.preset_dir, "Hand")["ops"]
        self.assertIn("points", ops[0], "the preset file must really hold the markers")
        self.assertEqual(
            self._white_balance_after(ops, replace_all=False),
            [{"op": "neutral", "v": 1, "gains": [0.9, 1.0, 1.2]}],
        )

    @unittest.skipUnless(
        _densitometer_registered(), "densitometer op not in this build (PR #164)"
    )
    def test_settings_file_keeps_the_targets_points(self):
        """Settings File…: B keeps its own densitometer points (issue's steps)."""
        self._check_settings_file(DENSITOMETER_OWN, DENSITOMETER_OTHER)

    @unittest.skipUnless(
        _densitometer_registered(), "densitometer op not in this build (PR #164)"
    )
    def test_preset_keeps_the_targets_points(self):
        """Apply Preset: a preset's densitometer points are never applied."""
        self._check_preset(DENSITOMETER_OWN, DENSITOMETER_OTHER)


SCAN_EXPOSURE = {"levels": (40, 1.0, 200)}


def make_gradient(path) -> Path:
    """A gradient TIFF, so applying Levels twice changes its pixels."""
    Image.linear_gradient("L").resize((64, 64)).convert("RGB").save(path)
    return Path(path)


def pixels(path) -> tuple:
    with Image.open(path) as image:
        return image.mode, image.size, image.tobytes()


class OpenOnlyOwnSettingsTests(unittest.TestCase):
    """Issue #194: a file opens with only the settings saved for it.

    Uses the real scan-time writer (``jobs.write_adjusted_outputs``) and
    the real ``render_file``. Run from the repo root:

        python3 -m unittest tests.test_edit_io.OpenOnlyOwnSettingsTests -v
    """

    def setUp(self):
        from studio import jobs

        self.dir = make_scratch_dir()
        self.capture = make_gradient(self.dir / "roll_exposure01.tiff")
        self.adjusted = self.dir / "roll_exposure01_adjusted.tiff"
        with Image.open(self.capture) as image:
            image.load()
            adjusted, steps = jobs.apply_exposure_adjustments(image, SCAN_EXPOSURE)
        sidecar, error = jobs.write_adjusted_outputs(
            SCAN_EXPOSURE, str(self.capture), adjusted, str(self.adjusted), steps
        )
        self.assertIsNone(error)
        self.capture_sidecar = Path(sidecar)
        self.scan_ops = load_recipe(self.capture_sidecar).ops
        self.assertTrue(self.scan_ops)
        self.before = {
            path: path.read_bytes()
            for path in (self.capture, self.adjusted, self.capture_sidecar)
        }

    def tearDown(self):
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_adjusted_file_opens_empty_and_saves_unchanged_pixels(self):
        """_adjusted.tiff: empty recipe; a no-change save keeps its pixels."""
        recipe, note = edit_io.open_for_edit(self.adjusted)
        self.assertIsNone(note)
        self.assertEqual(recipe.ops, [])
        self.assertEqual(Path(recipe.source["path"]).name, self.adjusted.name)
        # Convert's read-only Saved settings row keeps the fallback.
        shown = load_sidecar(self.adjusted)
        self.assertEqual(shown["path"], self.capture_sidecar)
        self.assertEqual(shown["recipe"].ops, self.scan_ops)
        result = edit_io.save_edit(self.adjusted, recipe)
        self.assertTrue(result["ok"], result["message"])
        self.assertEqual(pixels(result["render"]), pixels(self.adjusted))

    def test_deep_file_ignores_the_capture8_settings(self):
        """A deep <name>.tiff never loads <name>_capture8.tiff's settings."""
        capture8 = make_gradient(self.dir / "deep_capture8.tiff")
        save_sidecar(
            Recipe(ops=[LEVELS], source=source_from_file(capture8)), capture8
        )
        deep = make_gradient(self.dir / "deep.tiff")
        recipe, note = edit_io.open_for_edit(deep)
        self.assertIsNone(note)
        self.assertEqual(recipe.ops, [])
        self.assertEqual(Path(recipe.source["path"]).name, "deep.tiff")
        # ...while the capture itself still opens with them.
        own, _note = edit_io.open_for_edit(capture8)
        self.assertEqual(own.ops, [LEVELS])

    def test_own_sidecar_naming_another_file_gives_defaults(self):
        """A file's own sidecar whose source is another file: no ops, no note."""
        # Other pixels than the capture's: a byte-identical copy would be
        # the renamed-capture case below.
        other = make_tiff(self.dir / "other.tiff")
        save_sidecar(
            Recipe(ops=[LEVELS], source=source_from_file(self.capture)), other
        )
        recipe, note = edit_io.open_for_edit(other)
        self.assertIsNone(note)
        self.assertEqual(recipe.ops, [])
        self.assertEqual(Path(recipe.source["path"]).name, "other.tiff")

    def test_renamed_capture_keeps_its_settings(self):
        """A capture renamed together with its sidecar opens with its settings.

        The sidecar's ``source.path`` keeps the old name, but its
        ``source.sha256`` matches the file, so they are still its own.
        """
        renamed = self.dir / "wedding_01.tiff"
        renamed_sidecar = sidecar_path(renamed)
        shutil.copy2(self.capture, renamed)
        shutil.copy2(self.capture_sidecar, renamed_sidecar)
        recipe, note = edit_io.open_for_edit(renamed)
        self.assertIsNone(note)
        self.assertEqual(recipe.ops, self.scan_ops)
        self.assertEqual(renamed_sidecar.read_bytes(), self.capture_sidecar.read_bytes())

    def test_capture_and_edit_pane_saves_still_reopen(self):
        """No regression: a capture's and an Edit-pane save's settings reload."""
        recipe, note = edit_io.open_for_edit(self.capture)
        self.assertIsNone(note)
        self.assertEqual(recipe.ops, self.scan_ops)
        # The _adjusted file's own settings, saved from the Edit pane.
        result = edit_io.save_edit(self.adjusted, Recipe(ops=[GRAIN]))
        self.assertTrue(result["ok"], result["message"])
        reopened, note = edit_io.open_for_edit(self.adjusted)
        self.assertIsNone(note)
        self.assertEqual(reopened.ops, [GRAIN])

    def test_moved_folder_still_reopens_its_settings(self):
        """Names, not folders, are compared (no re-hash, decision D9)."""
        moved = make_scratch_dir()
        try:
            shutil.copy2(self.capture, moved / self.capture.name)
            shutil.copy2(self.capture_sidecar, moved / self.capture_sidecar.name)
            recipe, note = edit_io.open_for_edit(moved / self.capture.name)
            self.assertIsNone(note)
            self.assertEqual(recipe.ops, self.scan_ops)
        finally:
            shutil.rmtree(moved, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
