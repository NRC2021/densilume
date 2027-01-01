"""Issues #71 (PAR-01) and #74 (PAR-04): edit recipe schema v1 (studio/recipe).

Headless and scanner-free. Covers:

- the JSON round trip (dict, JSON text and file) preserving every field;
- malformed recipes raising ValueError, at every level;
- ops out of the canonical order being rejected;
- ``exposure_to_recipe`` mapping each preview-window setting to its op;
- originals: ``source_from_file`` only reads, and ``save`` refuses any
  path that is not ``.json``, so it can never overwrite an image;
- issue #74: recipe sidecars (``<capture>.lumenosity.json`` since issue
  #420) — paths, save/load round trips, the recipe hash, and the exposure
  mapping.

Issues: https://github.com/NRC2021/densilume/issues/71
        https://github.com/NRC2021/densilume/issues/74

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

import studio.filmprofiles as filmprofiles
import studio.ops as ops
import studio.recipe as recipe

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

SHA = "0123456789abcdef" * 4

#: Every field set, every exposure op away from its defaults, in
#: canonical order. The ``retouch`` op (issue #96) is not an exposure
#: op: strokes are file-specific and never live on an exposure.
FULL = {
    "schema": "lumenosity.recipe/1",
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
                "schema": "lumenosity.recipe/1",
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
            "schema wrong version": with_change(("schema",), "lumenosity.recipe/2"),
            "schema not a string": with_change(("schema",), 1),
            "ops missing": with_change(("ops",), DELETE),
            "ops not a list": with_change(("ops",), {"op": "grain", "v": 1}),
            "op not a dict": with_change(("ops",), ["grain"]),
            "op id missing": with_change(("ops",), [{"v": 1}]),
            "op unknown": with_change(("ops",), [{"op": "nope", "v": 1}]),
            "v missing": with_change(("ops",), [{"op": "grain"}]),
            "v future": with_change(("ops",), [{"op": "grain", "v": 2}]),
            "v bool": with_change(("ops",), [{"op": "grain", "v": True}]),
            "v string": with_change(("ops",), [{"op": "grain", "v": "1"}]),
            "param out of range": with_change(("ops",), [{"op": "grain", "v": 1, "strength": 8}]),
            "param wrong type": with_change(("ops",), [{"op": "sharpen", "v": 1, "amount": "1"}]),
            "param unknown": with_change(("ops",), [{"op": "sharpen", "v": 1, "sharpness": 2.0}]),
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
        # Reserved-but-unimplemented ids are rejected too; pick one at
        # run time so this stays valid as the round registers ops.
        reserved = sorted(set(ops.CANONICAL_ORDER) - set(ops.REGISTRY))
        if reserved:
            with self.subTest(case="op reserved"), self.assertRaises(ValueError):
                recipe.Recipe.from_dict(
                    with_change(("ops",), [{"op": reserved[0], "v": 1}])
                )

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
        # The six exposure ops (issue #96 adds ``retouch`` to
        # CANONICAL_ORDER/REGISTRY, but it is never an exposure op).
        # Compare against the ids the fixture itself carries, not the
        # live registry: the parity round (PAR-10..36) registers more
        # ops and this pin is about ordering, not membership.
        ids = {op["op"] for op in FULL["ops"]}
        self.assertNotIn("retouch", ids)
        self.assertEqual(
            [op["op"] for op in built.ops],
            [op_id for op_id in ops.CANONICAL_ORDER if op_id in ids],
        )

    def test_retouch_is_accepted_right_after_defect_repair(self):
        """Decision D1 (issue #96): strokes act on raw scan pixels."""
        strokes = {
            "op": "retouch",
            "v": 1,
            "strokes": [
                {
                    "mode": "clone",
                    "points": [[0.25, 0.75]],
                    "radius": 0.05,
                    "hardness": 0.5,
                    "offset": [0.1, -0.1],
                }
            ],
        }
        built = recipe.Recipe.from_dict(
            {"schema": recipe.SCHEMA, "ops": [{"op": "defect_repair", "v": 1}, strokes]}
        )
        self.assertEqual([op["op"] for op in built.ops], ["defect_repair", "retouch"])
        self.assertEqual(built.to_dict()["ops"][1], strokes)
        with self.assertRaises(ValueError):
            recipe.Recipe.from_dict(
                {"schema": recipe.SCHEMA, "ops": [strokes, {"op": "defect_repair", "v": 1}]}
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


class ExposureSettingsFromRecipeTests(unittest.TestCase):
    """Issue #73 (PAR-03): exposure-dict inverse used by the live panel."""

    def test_round_trip_over_the_exposure_matrix(self):
        profile_ids = [profile["id"] for profile in filmprofiles.PROFILES[:2]]
        exposures = [
            default_exposure(),
            default_exposure(heal=True, heal_sensitivity=62.5),
            default_exposure(wb_gains=(1.15, 0.95, 0.9)),
            default_exposure(profile=profile_ids[0]),
            default_exposure(levels=(10, 2.0, 200)),
            default_exposure(grain=3),
            default_exposure(sharpen=2.5),
            default_exposure(
                heal=True,
                heal_sensitivity=62.5,
                wb_gains=(1.15, 0.95, 0.9),
                profile=profile_ids[0],
                levels=(10, 2.0, 200),
                grain=3,
                sharpen=2.5,
            ),
        ]
        exposures.extend(
            default_exposure(heal=True, heal_sensitivity=value) for value in (0, 100)
        )
        exposures.extend(default_exposure(sharpen=value) for value in (0.5, 10))
        exposures.extend(default_exposure(grain=value) for value in (1, 7))
        exposures.extend(default_exposure(profile=value) for value in profile_ids)

        for exposure in exposures:
            with self.subTest(exposure=exposure):
                built = recipe.exposure_to_recipe(exposure)
                restored = {
                    **exposure,
                    **recipe.exposure_settings_from_recipe(built),
                }
                self.assertEqual(
                    recipe.exposure_to_recipe(restored).to_dict(), built.to_dict()
                )

    def test_absent_ops_give_off_values(self):
        self.assertEqual(
            recipe.exposure_settings_from_recipe(recipe.Recipe()),
            {
                "heal": False,
                "wb_gains": None,
                "profile": None,
                "levels": (0, 1.0, 255),
                "grain": 0,
                "sharpen": 0.0,
            },
        )

    def test_heal_sensitivity_only_with_defect_repair(self):
        without_heal = recipe.exposure_settings_from_recipe(
            recipe.exposure_to_recipe(default_exposure(sharpen=1.0))
        )
        self.assertNotIn("heal_sensitivity", without_heal)
        with_heal = recipe.exposure_settings_from_recipe(
            recipe.exposure_to_recipe(
                default_exposure(heal=True, heal_sensitivity=72.5)
            )
        )
        self.assertEqual(with_heal["heal_sensitivity"], 72.5)

    def test_film_look_strength_other_than_one_raises(self):
        partial = recipe.Recipe(
            ops=[
                {
                    "op": "film_look",
                    "v": 1,
                    "profile": filmprofiles.PROFILES[0]["id"],
                    "strength": 0.5,
                }
            ]
        )
        with self.assertRaisesRegex(ValueError, "only 1.0"):
            recipe.exposure_settings_from_recipe(partial)

    def test_recipe_is_not_mutated(self):
        built = recipe.exposure_to_recipe(
            default_exposure(
                heal=True,
                wb_gains=(1.1, 1.0, 0.9),
                profile=filmprofiles.PROFILES[0]["id"],
                levels=(10, 2.0, 200),
                grain=3,
                sharpen=2.5,
            )
        )
        before = built.to_dict()
        recipe.exposure_settings_from_recipe(built)
        self.assertEqual(built.to_dict(), before)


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


class SidecarTests(unittest.TestCase):
    """Issue #74 (PAR-04): recipe sidecars beside captures."""

    def setUp(self):
        self.scratch = Path(tempfile.mkdtemp(prefix="pn-recipe-sidecar-", dir=_SCRATCH_BASE))

    def tearDown(self):
        shutil.rmtree(self.scratch, ignore_errors=True)

    def make_tiff(self, name="cap.tiff"):
        """An 8x8 RGB TIFF in the scratch folder; returns its Path."""
        path = self.scratch / name
        Image.new("RGB", (8, 8), (120, 130, 140)).save(path, format="TIFF")
        return path

    def test_sidecar_path_appends_suffix(self):
        self.assertEqual(
            recipe.sidecar_path("/x/a.tiff"), Path("/x/a.tiff.lumenosity.json")
        )

    def test_sidecar_path_rejects_empty_and_sidecar(self):
        for bad in ("", None, "a.tiff.lumenosity.json", "a.tiff.densilume.json"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                recipe.sidecar_path(bad)

    def test_candidates_for_adjusted_and_deep(self):
        candidates = recipe.sidecar_candidates("/d/r_exposure01_adjusted.tiff")
        self.assertEqual(
            [candidate.name for candidate in candidates],
            [
                "r_exposure01_adjusted.tiff.lumenosity.json",
                "r_exposure01_adjusted.tiff.densilume.json",
                "r_exposure01.tiff.lumenosity.json",
                "r_exposure01.tiff.densilume.json",
                "r_exposure01_capture8.tiff.lumenosity.json",
                "r_exposure01_capture8.tiff.densilume.json",
            ],
        )

    def test_save_load_round_trip_equal_recipe(self):
        cap = self.make_tiff()
        built = recipe.exposure_to_recipe(
            {"levels": (10, 1.4, 240), "sharpen": 1.0, "heal": True},
            source=recipe.source_from_file(cap),
        )
        recipe.save_sidecar(built, cap)
        got = recipe.load_sidecar(cap)
        self.assertEqual(got["status"], "loaded")
        self.assertEqual(got["recipe"].to_dict(), built.to_dict())
        self.assertEqual(got["hash"], recipe.recipe_hash(built))

    def test_capture_bytes_unchanged_by_save(self):
        cap = self.make_tiff()
        before = cap.read_bytes()
        built = recipe.exposure_to_recipe(
            {"levels": (10, 1.4, 240)}, source=recipe.source_from_file(cap)
        )
        recipe.save_sidecar(built, cap)
        self.assertEqual(cap.read_bytes(), before)

    def test_adjusted_name_finds_capture_sidecar(self):
        cap = self.make_tiff()
        built = recipe.exposure_to_recipe({"levels": (10, 1.4, 240)})
        recipe.save_sidecar(built, cap)
        got = recipe.load_sidecar(self.scratch / "cap_adjusted.tiff")
        self.assertEqual(got["status"], "loaded")

    def test_missing_sidecar_gives_defaults(self):
        cap = self.make_tiff()
        got = recipe.load_sidecar(cap)
        self.assertEqual(got["status"], "missing")
        self.assertEqual(got["recipe"].ops, [])
        self.assertIsNone(got["path"])

    def test_corrupt_sidecar_gives_defaults(self):
        cap = self.make_tiff()
        sidecar = recipe.sidecar_path(cap)
        for text in ("{not json", '{"schema":"other/9","ops":[]}', b"\xff\xfe"):
            with self.subTest(text=text):
                sidecar.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
                got = recipe.load_sidecar(cap)
                self.assertEqual(got["status"], "corrupt")
                self.assertEqual(got["recipe"].ops, [])
                self.assertTrue(got["message"])

    def test_hash_stable_and_sensitive(self):
        cap = self.make_tiff()
        built = recipe.exposure_to_recipe({"levels": (10, 1.4, 240), "sharpen": 1.0})
        recipe.save_sidecar(built, cap)
        loaded_hash = recipe.load_sidecar(cap)["hash"]
        self.assertEqual(loaded_hash, recipe.recipe_hash(built))
        self.assertRegex(loaded_hash, r"^[0-9a-f]{64}$")
        changed = recipe.exposure_to_recipe({"levels": (10, 1.4, 240), "sharpen": 1.1})
        self.assertNotEqual(recipe.recipe_hash(changed), recipe.recipe_hash(built))

    def test_recipe_to_exposure_round_trip_matrix(self):
        cases = [
            {},
            {"heal": True, "heal_sensitivity": 62.5},
            {"wb_gains": (1.15, 0.95, 0.9)},
            {"profile": "hp5-plus"},
            {"levels": (10, 1.4, 240)},
            {"grain": 3},
            {"sharpen": 1.0},
            {
                "heal": True,
                "wb_gains": (1.15, 0.95, 0.9),
                "profile": "portra-400",
                "levels": (5, 1.2, 250),
                "grain": 3,
                "sharpen": 1.0,
            },
        ]
        for exposure in cases:
            with self.subTest(exposure=exposure):
                built = recipe.exposure_to_recipe(exposure)
                again = recipe.exposure_to_recipe(recipe.recipe_to_exposure(built))
                self.assertEqual(again.to_dict(), built.to_dict())

    def test_recipe_to_exposure_defaults(self):
        self.assertEqual(recipe.recipe_to_exposure(recipe.Recipe()), recipe.EXPOSURE_DEFAULTS)

    def test_recipe_to_exposure_rejects_partial_film_look(self):
        partial = recipe.Recipe(
            ops=[
                {
                    "op": "film_look",
                    "v": 1,
                    "profile": filmprofiles.PROFILES[0]["id"],
                    "strength": 0.5,
                }
            ]
        )
        with self.assertRaises(ValueError):
            recipe.recipe_to_exposure(partial)

    def test_describe_and_image_description(self):
        built = recipe.exposure_to_recipe({"levels": (10, 1.4, 240), "sharpen": 1.0})
        self.assertEqual(recipe.describe(built), "levels, sharpen")
        self.assertEqual(recipe.describe(recipe.Recipe()), "no adjustments")
        self.assertIn("sha256:" + recipe.recipe_hash(built), recipe.image_description(built))


if __name__ == "__main__":
    unittest.main()
