"""Issue #71 (PAR-01): edit recipe schema v1 (studio/recipe).

Headless and scanner-free. Covers:

- the JSON round trip (dict, JSON text and file) preserving every field;
- malformed recipes raising ValueError, at every level;
- ops out of the canonical order being rejected;
- ``exposure_to_recipe`` mapping each preview-window setting to its op;
- originals: ``source_from_file`` only reads, and ``save`` refuses any
  path that is not ``.json``, so it can never overwrite an image.

Issue: https://github.com/NRC2021/densilume/issues/71

Run from the repo root:

    python3 -m unittest tests.test_recipe -v
"""

import copy
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.ops as ops
import studio.recipe as recipe

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

SHA = "0123456789abcdef" * 4

#: Every field set, every op away from its defaults, in canonical order.
FULL = {
    "schema": "densilume.recipe/1",
    "source": {
        "path": "scans/roll01_exposure01.tiff",
        "sha256": SHA,
        "size": [1200, 800],
        "kind": "negative-color",
    },
    "ops": [
        {"op": "defect_repair", "v": 1, "sensitivity": 62.5},
        {"op": "neutral", "v": 1, "gains": [1.15, 0.95, 0.9]},
        {"op": "film_look", "v": 1, "profile": "hp5-plus", "strength": 0.75},
        {"op": "levels", "v": 1, "black": 12, "mid": 1.4, "white": 240},
        {"op": "grain", "v": 1, "strength": 5},
        {"op": "sharpen", "v": 1, "amount": 2.5},
    ],
    "output": {"depth": "16-gray", "icc": "srgb", "size": [1200, 800]},
    "app": "Densilume Studio 1.1.2",
}


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-recipe-tests-", dir=_SCRATCH_BASE)).resolve()


def default_exposure(**overrides):
    """An exposure dict exactly as PreviewCanvas.make_exposure builds it
    (copied from tests/test_preview_window.py, which needs GTK)."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
    }
    exposure.update(overrides)
    return exposure


def with_change(path, value):
    """A deep copy of FULL with ``path`` (a key tuple) set, or deleted
    when ``value`` is ``DELETE``."""
    data = copy.deepcopy(FULL)
    target = data
    for key in path[:-1]:
        target = target[key]
    if value is DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return data


DELETE = object()


class RoundTripTests(unittest.TestCase):
    def test_dict_round_trip_preserves_every_field(self):
        self.assertEqual(recipe.Recipe.from_dict(FULL).to_dict(), FULL)

    def test_to_dict_key_order(self):
        self.assertEqual(
            list(recipe.Recipe.from_dict(FULL).to_dict()),
            ["schema", "source", "ops", "output", "app"],
        )

    def test_json_text_round_trip(self):
        original = recipe.Recipe.from_dict(FULL)
        text = json.dumps(original.to_dict())
        again = recipe.Recipe.from_dict(json.loads(text))
        self.assertEqual(again, original)
        self.assertEqual(again.to_dict(), FULL)

    def test_file_round_trip(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "roll01_exposure01.recipe.json"
        original = recipe.Recipe.from_dict(FULL)
        written = recipe.save(original, path)
        self.assertEqual(written, path)
        raw = path.read_bytes()
        self.assertTrue(raw.endswith(b"\n"))
        self.assertEqual(json.loads(raw.decode("utf-8")), FULL)
        self.assertEqual(recipe.load(path), original)
        self.assertEqual(sorted(p.name for p in scratch.iterdir()), [path.name])

    def test_save_overwrites_an_earlier_recipe(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        path = scratch / "edit.json"
        recipe.save(recipe.Recipe.from_dict(FULL), path)
        recipe.save(recipe.Recipe(), path)
        self.assertEqual(recipe.load(path), recipe.Recipe())

    def test_minimal_recipe_fills_defaults(self):
        built = recipe.Recipe.from_dict({"schema": recipe.SCHEMA, "ops": []})
        self.assertEqual(
            built.to_dict(),
            {
                "schema": "densilume.recipe/1",
                "source": None,
                "ops": [],
                "output": {"depth": "8", "icc": None, "size": None},
            },
        )
        self.assertEqual(built, recipe.Recipe())

    def test_missing_op_params_and_output_keys_take_defaults(self):
        built = recipe.Recipe.from_dict(
            {
                "schema": recipe.SCHEMA,
                "ops": [{"op": "levels", "v": 1, "white": 200}],
                "output": {"depth": "48-rgb"},
            }
        )
        self.assertEqual(built.ops, [{"op": "levels", "v": 1, "black": 0, "mid": 1.0, "white": 200}])
        self.assertEqual(built.output, {"depth": "48-rgb", "icc": None, "size": None})

    def test_values_are_normalised_to_json_types(self):
        built = recipe.Recipe(
            ops=({"op": "neutral", "v": 1, "gains": (1, 2, 0.5)},),
            source={"path": "a.tif", "sha256": SHA, "size": (10, 20), "kind": "positive"},
            output={"size": (5, 6)},
        )
        data = built.to_dict()
        self.assertEqual(data["ops"], [{"op": "neutral", "v": 1, "gains": [1.0, 2.0, 0.5]}])
        self.assertEqual(data["source"]["size"], [10, 20])
        self.assertEqual(data["output"]["size"], [5, 6])
        self.assertEqual(json.loads(json.dumps(data)), data)

    def test_to_dict_is_a_copy(self):
        built = recipe.Recipe.from_dict(FULL)
        data = built.to_dict()
        data["ops"][1]["gains"][0] = 9.0
        data["source"]["size"][0] = 1
        self.assertEqual(built.to_dict(), FULL)

    def test_from_dict_does_not_mutate_its_input(self):
        data = copy.deepcopy(FULL)
        recipe.Recipe.from_dict(data)
        self.assertEqual(data, FULL)


class MalformedTests(unittest.TestCase):
    def test_malformed_recipes_raise_value_error(self):
        cases = {
            "not a dict": [],
            "None": None,
            "schema missing": with_change(("schema",), DELETE),
            "schema wrong": with_change(("schema",), "densilume.recipe/2"),
            "schema not a string": with_change(("schema",), 1),
            "ops missing": with_change(("ops",), DELETE),
            "ops not a list": with_change(("ops",), {"op": "grain", "v": 1}),
            "op not a dict": with_change(("ops",), ["grain"]),
            "op id missing": with_change(("ops",), [{"v": 1}]),
            "op unknown": with_change(("ops",), [{"op": "nope", "v": 1}]),
            "op reserved": with_change(("ops",), [{"op": "curves", "v": 1}]),
            "v missing": with_change(("ops",), [{"op": "grain"}]),
            "v future": with_change(("ops",), [{"op": "grain", "v": 2}]),
            "v bool": with_change(("ops",), [{"op": "grain", "v": True}]),
            "v string": with_change(("ops",), [{"op": "grain", "v": "1"}]),
            "param out of range": with_change(("ops",), [{"op": "grain", "v": 1, "strength": 8}]),
            "param wrong type": with_change(("ops",), [{"op": "sharpen", "v": 1, "amount": "1"}]),
            "param unknown": with_change(("ops",), [{"op": "sharpen", "v": 1, "radius": 2.0}]),
            "levels black >= white": with_change(
                ("ops",), [{"op": "levels", "v": 1, "black": 200, "white": 100}]
            ),
            "unknown profile": with_change(
                ("ops",), [{"op": "film_look", "v": 1, "profile": "nope"}]
            ),
            "unknown top-level key": with_change(("extra",), 1),
            "source not a dict": with_change(("source",), "a.tif"),
            "source key missing": with_change(("source", "kind"), DELETE),
            "source key extra": with_change(("source", "mtime"), 0),
            "source path empty": with_change(("source", "path"), ""),
            "source path not a string": with_change(("source", "path"), 5),
            "sha 63 chars": with_change(("source", "sha256"), SHA[:63]),
            "sha uppercase": with_change(("source", "sha256"), SHA.upper()),
            "sha not hex": with_change(("source", "sha256"), "g" * 64),
            "sha not a string": with_change(("source", "sha256"), 7),
            "source size short": with_change(("source", "size"), [1200]),
            "source size zero": with_change(("source", "size"), [0, 800]),
            "source size float": with_change(("source", "size"), [1200.0, 800]),
            "source size bool": with_change(("source", "size"), [True, 800]),
            "source kind unknown": with_change(("source", "kind"), "slide"),
            "output not a dict": with_change(("output",), None),
            "output key extra": with_change(("output", "dpi"), 300),
            "output depth bad": with_change(("output", "depth"), "16"),
            "output depth int": with_change(("output", "depth"), 8),
            "output icc bad": with_change(("output", "icc"), "display-p3"),
            "output size bad": with_change(("output", "size"), [-1, 5]),
            "app not a string": with_change(("app",), 2),
        }
        for label, data in cases.items():
            with self.subTest(case=label), self.assertRaises(ValueError):
                recipe.Recipe.from_dict(data)

    def test_constructor_validates_too(self):
        with self.assertRaises(ValueError):
            recipe.Recipe(ops=[{"op": "grain", "v": 1, "strength": 9}])
        with self.assertRaises(ValueError):
            recipe.Recipe(source={"path": "a"})
        with self.assertRaises(ValueError):
            recipe.Recipe(app=3)

    def test_load_rejects_bad_files(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        cases = {
            "broken.json": "{not json",
            "list.json": "[]",
            "empty.json": "",
            "wrong-schema.json": json.dumps({"schema": "other/1", "ops": []}),
        }
        for name, text in cases.items():
            path = scratch / name
            path.write_text(text, encoding="utf-8")
            with self.subTest(file=name), self.assertRaises(ValueError):
                recipe.load(path)

    def test_save_rejects_a_non_recipe(self):
        scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, scratch, True)
        with self.assertRaises(ValueError):
            recipe.save(FULL, scratch / "x.json")
        self.assertFalse((scratch / "x.json").exists())


class CanonicalOrderTests(unittest.TestCase):
    def test_full_canonical_order_is_accepted(self):
        built = recipe.Recipe.from_dict(FULL)
        self.assertEqual(
            [op["op"] for op in built.ops],
            [op_id for op_id in ops.CANONICAL_ORDER if op_id in ops.REGISTRY],
        )

    def test_every_swapped_adjacent_pair_is_rejected(self):
        for i in range(len(FULL["ops"]) - 1):
            swapped = copy.deepcopy(FULL["ops"])
            swapped[i], swapped[i + 1] = swapped[i + 1], swapped[i]
            with self.subTest(pair=(swapped[i]["op"], swapped[i + 1]["op"])):
                with self.assertRaises(ValueError):
                    recipe.Recipe(ops=swapped)

    def test_film_look_position_is_pinned(self):
        """Owner decision 2026-11-30: after neutral, before levels."""
        neutral = {"op": "neutral", "v": 1}
        look = {"op": "film_look", "v": 1}
        levels = {"op": "levels", "v": 1, "black": 5}
        recipe.Recipe(ops=[neutral, look, levels])
        for bad in ([look, neutral], [levels, look], [look, neutral, levels]):
            with self.subTest(order=[op["op"] for op in bad]), self.assertRaises(ValueError):
                recipe.Recipe(ops=bad)

    def test_duplicates_are_rejected(self):
        for bad in (
            [{"op": "grain", "v": 1}, {"op": "grain", "v": 1}],
            [{"op": "neutral", "v": 1}, {"op": "levels", "v": 1}, {"op": "neutral", "v": 1}],
        ):
            with self.subTest(ops=[op["op"] for op in bad]), self.assertRaises(ValueError):
                recipe.Recipe(ops=bad)


class ExposureToRecipeTests(unittest.TestCase):
    def test_default_exposure_has_no_ops(self):
        built = recipe.exposure_to_recipe(default_exposure())
        self.assertEqual(built.ops, [])
        self.assertIsNone(built.source)

    def test_each_setting_maps_to_its_op(self):
        cases = [
            (dict(heal=True, heal_sensitivity=80), [{"op": "defect_repair", "v": 1, "sensitivity": 80.0}]),
            (
                dict(wb_gains=(1.2, 1.0, 0.8)),
                [{"op": "neutral", "v": 1, "gains": [1.2, 1.0, 0.8]}],
            ),
            (
                dict(profile="hp5-plus"),
                [{"op": "film_look", "v": 1, "profile": "hp5-plus", "strength": 1.0}],
            ),
            (
                dict(levels=(10, 1.4, 240)),
                [{"op": "levels", "v": 1, "black": 10, "mid": 1.4, "white": 240}],
            ),
            (dict(grain=3), [{"op": "grain", "v": 1, "strength": 3}]),
            (dict(sharpen=1.5), [{"op": "sharpen", "v": 1, "amount": 1.5}]),
        ]
        for overrides, expected in cases:
            with self.subTest(overrides=overrides):
                self.assertEqual(recipe.exposure_to_recipe(default_exposure(**overrides)).ops, expected)

    def test_legacy_coercions_are_kept(self):
        exposure = default_exposure(heal=True, grain=3.7, levels=(-20, 2.5, 300))
        del exposure["heal_sensitivity"]
        built = recipe.exposure_to_recipe(exposure)
        self.assertEqual(
            built.ops,
            [
                {"op": "defect_repair", "v": 1, "sensitivity": 50.0},
                {"op": "levels", "v": 1, "black": 0, "mid": 2.5, "white": 255},
                {"op": "grain", "v": 1, "strength": 3},
            ],
        )

    def test_off_values_produce_no_op(self):
        for overrides in (
            dict(heal=False, heal_sensitivity=90),
            dict(wb_gains=()),
            dict(wb_gains=None),
            dict(profile=""),
            dict(levels=None),
            dict(levels=(0, 1.0, 255)),
            dict(grain=0),
            dict(grain=0.9),
            dict(grain=None),
            dict(sharpen=0),
            dict(sharpen=None),
        ):
            with self.subTest(overrides=overrides):
                self.assertEqual(recipe.exposure_to_recipe(default_exposure(**overrides)).ops, [])

    def test_identity_values_still_produce_an_op(self):
        """Pre-recipe behaviour: wb_gains (1, 1, 1) is still a step."""
        built = recipe.exposure_to_recipe(default_exposure(wb_gains=(1, 1, 1)))
        self.assertEqual(built.ops, [{"op": "neutral", "v": 1, "gains": [1.0, 1.0, 1.0]}])

    def test_full_exposure_is_in_canonical_order(self):
        built = recipe.exposure_to_recipe(
            default_exposure(
                heal=True,
                wb_gains=(1.15, 0.95, 0.9),
                profile="portra-400",
                levels=(5, 1.2, 250),
                grain=3,
                sharpen=1.0,
            )
        )
        self.assertEqual(
            [op["op"] for op in built.ops],
            ["defect_repair", "neutral", "film_look", "levels", "grain", "sharpen"],
        )
        self.assertEqual(recipe.Recipe.from_dict(built.to_dict()), built)

    def test_source_passes_through(self):
        source = {"path": "a.tiff", "sha256": SHA, "size": [4, 3], "kind": "positive"}
        built = recipe.exposure_to_recipe(default_exposure(grain=2), source=source)
        self.assertEqual(built.source, source)

    def test_invalid_settings_raise_value_error(self):
        for overrides in (
            dict(grain=9),
            dict(sharpen=10.5),
            dict(heal=True, heal_sensitivity=101),
            dict(heal=True, heal_sensitivity=True),
            dict(profile="nope"),
            dict(wb_gains=(1, 1)),
            dict(wb_gains=(-1, 1, 1)),
            dict(levels=("a", 1.0, 255)),
        ):
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                recipe.exposure_to_recipe(default_exposure(**overrides))

    def test_exposure_is_not_mutated(self):
        exposure = default_exposure(heal=True, wb_gains=[1.1, 1.0, 0.9], levels=[1, 1.0, 200])
        snapshot = copy.deepcopy(exposure)
        recipe.exposure_to_recipe(exposure)
        self.assertEqual(exposure, snapshot)


class OriginalsTests(unittest.TestCase):
    def setUp(self):
        self.scratch = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.scratch, True)
        self.tiff = self.scratch / "capture.tiff"
        Image.new("RGB", (40, 30), (100, 120, 140)).save(self.tiff, format="TIFF")
        self.before = self.tiff.read_bytes()

    def test_source_from_file_reads_only(self):
        source = recipe.source_from_file(self.tiff, kind="negative-bw")
        self.assertEqual(
            source,
            {
                "path": str(self.tiff),
                "sha256": hashlib.sha256(self.before).hexdigest(),
                "size": [40, 30],
                "kind": "negative-bw",
            },
        )
        self.assertEqual(self.tiff.read_bytes(), self.before)
        self.assertEqual(recipe.Recipe(source=source).source, source)

    def test_source_from_file_rejects_a_bad_kind(self):
        with self.assertRaises(ValueError):
            recipe.source_from_file(self.tiff, kind="slide")
        self.assertEqual(self.tiff.read_bytes(), self.before)

    def test_save_refuses_to_write_over_an_image(self):
        built = recipe.Recipe(source=recipe.source_from_file(self.tiff))
        for target in (self.tiff, self.scratch / "capture.TIFF", self.scratch / "edit.txt"):
            with self.subTest(target=target.name), self.assertRaises(ValueError):
                recipe.save(built, target)
        self.assertEqual(self.tiff.read_bytes(), self.before)
        self.assertEqual(sorted(p.name for p in self.scratch.iterdir()), ["capture.tiff"])


if __name__ == "__main__":
    unittest.main()
