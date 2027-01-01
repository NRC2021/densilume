"""Issue #91 — film profile files: format, folder, import and export.

Headless and scanner-free; every folder is a scratch one, never the real
``~/.config``. Covers the issue's checks: a user profile round-trips,
schema errors raise ``ValueError``, every shipped profile carries the
honesty note, and (with ``tests/test_filmprofiles.py``) the eight looks
render as before. Also: a recipe with a photographer's own look needs no
profile file, an import never replaces anything, and pictures and
imported files are never changed.

Issue: https://github.com/NRC2021/densilume/issues/91

Run from the repo root:

    python3 -m unittest tests.test_profile_files -v
"""

import copy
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

from studio import filmprofiles, jobs, ops, presets, profile_files, profile_schema  # noqa: E402
from studio import recipe as recipes  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from studio.render import render  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LOOK = {
    "schema": "lumenosity.profile/1",
    "id": "user-evening",
    "name": "Evening",
    "kind": "look",
    "version": 3,
    "contributor": "A. Photographer",
    "note": "matched by eye to one roll — not manufacturer data",
    "settings": {
        "film": "color", "base_rgb": [240, 210, 180], "contrast": 1.2, "warmth": 0.6,
    },
}
INVERSION = {
    "schema": "lumenosity.profile/1",
    "id": "user-lab-roll",
    "name": "Lab roll",
    "kind": "inversion",
    "version": 1,
    "contributor": "",
    "note": "measured from my own rebate — not manufacturer data",
    "settings": {
        "film": "negative-color",
        "base_rgb": [221.5, 141.0, 98.3],
        "density_min": [0.05, 0.06, 0.07],
        "density_max": [1.31, 1.42, 1.53],
        "gamma": 1.15,
        "curves": {
            "master": [[0, 0], [96, 110], [255, 255]],
            "r": [[0, 0], [255, 255]],
            "g": [[0, 0], [255, 255]],
            "b": [[0, 0], [128, 120], [255, 255]],
        },
    },
}
INVERT = {
    "op": "invert", "v": 1, "base_rgb": [221.5, 141.0, 98.3],
    "density_min": [0.05, 0.06, 0.07], "density_max": [1.31, 1.42, 1.53],
    "gamma": 1.15, "auto_clip_pct": 0.5,
}
CURVES = {"op": "curves", "v": 1, "master": [[0, 0], [96, 110], [255, 255]]}
LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
PORTRA = {"op": "film_look", "v": 1, "profile": "portra-400", "strength": 0.6}


def make_picture():
    """An RGB picture with every channel value in it."""
    picture = Image.new("RGB", (256, 3))
    picture.putdata(
        [(x, 255 - x, (x * 7) % 256) for x in range(256)]
        + [(x, x, x) for x in range(256)]
        + [((x * 3) % 256, x, 255 - x) for x in range(256)]
    )
    return picture


def changed(document, **changes):
    """A copy of ``document`` with top-level keys replaced."""
    return {**copy.deepcopy(document), **changes}


def changed_settings(document, **changes):
    result = copy.deepcopy(document)
    result["settings"].update(changes)
    return result


def without(document, key):
    result = copy.deepcopy(document)
    del result[key]
    return result


class ProfileFolderCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-profile-files-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.folder = self.tmp / "profiles"

    def write(self, document, name="shared.json"):
        path = self.tmp / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def list_own(self):
        return [profile for _path, profile in profile_files.list_profiles(self.folder)]

    def read_folder(self):
        return {path.name: path.read_bytes() for path in self.folder.iterdir()}


class ShippedProfilesTests(unittest.TestCase):
    def test_every_shipped_profile_carries_the_honesty_note(self):
        files = sorted(profile_schema.shipped_profiles_dir().iterdir())
        self.assertTrue(files)
        for path in files:
            with self.subTest(file=path.name):
                profile = profile_files.load_profile(path)
                self.assertIn("not manufacturer data", profile["note"])

    def test_shipped_files_are_credited_normalised_and_never_use_a_user_id(self):
        profiles = profile_files.load_shipped_profiles()
        for profile in profiles:
            with self.subTest(profile=profile["id"]):
                self.assertTrue(profile["contributor"])
                self.assertFalse(profile_schema.is_user_id(profile["id"]))
                self.assertEqual(profile_files.check_profile(profile), profile)
        ids = [profile["id"] for profile in profiles]
        names = [profile["name"].casefold() for profile in profiles]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual(len(set(names)), len(names))

    def test_shipped_text_names_no_competitor_and_claims_no_hardware(self):
        for path in profile_schema.shipped_profiles_dir().iterdir():
            text = path.read_text(encoding="utf-8").casefold()
            for word in ("negafix", "silverfast", "infrared", "official"):
                with self.subTest(file=path.name, word=word):
                    self.assertNotIn(word, text)


class SchemaTests(ProfileFolderCase):
    def test_both_kinds_are_accepted_and_normalised_once(self):
        for document in (LOOK, INVERSION):
            with self.subTest(kind=document["kind"]):
                before = copy.deepcopy(document)
                checked = profile_files.check_profile(document)
                self.assertEqual(checked, document)
                self.assertEqual(profile_files.check_profile(checked), checked)
                self.assertEqual(document, before)

    def test_schema_errors_raise_value_error(self):
        look, inversion = LOOK, INVERSION
        cases = {
            "not an object": [],
            "no schema": without(look, "schema"),
            "another schema": changed(look, schema="densilume.preset/1"),
            "an odd schema version": changed(look, schema="lumenosity.profile/x"),
            "an odd old schema version": changed(look, schema="densilume.profile/x"),
            "a schema that is no string": changed(look, schema=1),
            "an unknown key": changed(look, stock="Portra"),
            "an unknown kind": changed(look, kind="film"),
            "a kind that is no string": changed(look, kind=["look"]),
            "no note": without(look, "note"),
            "an empty note": changed(look, note="  "),
            "a note that is no string": changed(look, note=None),
            "a very long note": changed(look, note="x" * 501),
            "no contributor": without(look, "contributor"),
            "no version": without(look, "version"),
            "version zero": changed(look, version=0),
            "a fractional version": changed(look, version=1.5),
            "a boolean version": changed(look, version=True),
            "an empty name": changed(look, name=""),
            "a very long name": changed(look, name="x" * 65),
            "a control character": changed(look, name="Eve\x00ning"),
            "half a character": changed(look, name="Eve\ud800"),
            "an id with a path": changed(look, id="../evening"),
            "an id with a line break": changed(look, id="user-evening\n"),
            "settings that are no object": changed(look, settings=[1]),
            "an inversion's settings on a look": changed(look, settings=inversion["settings"]),
            "a look's settings on an inversion": changed(inversion, settings=look["settings"]),
            "an unknown look setting": changed_settings(look, glow=1),
            "an unknown look film": changed_settings(look, film="slide"),
            "two base values": changed_settings(look, base_rgb=[1, 2]),
            "a zero base": changed_settings(look, base_rgb=[0, 10, 10]),
            "contrast out of range": changed_settings(look, contrast=2.1),
            "endless warmth": changed_settings(look, warmth=float("nan")),
            "strength out of range": changed_settings(look, strength=1.1),
            "an unknown inversion film": changed_settings(inversion, film="polaroid"),
            "a film that is no string": changed_settings(inversion, film=["negative-bw"]),
            "white below black": changed_settings(inversion, density_max=[0.05, 1, 1]),
            "gamma out of range": changed_settings(inversion, gamma=9),
            "a falling curve": changed_settings(
                inversion, curves={"master": [[0, 0], [100, 90], [200, 80], [255, 255]]}
            ),
            "an unknown curve": changed_settings(inversion, curves={"luma": [[0, 0], [255, 255]]}),
        }
        for name, document in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    profile_files.check_profile(document)

    def test_files_that_are_not_profiles_raise_value_error_naming_the_file(self):
        (self.tmp / "folder.json").mkdir()
        contents = {
            "broken.json": b"{",
            "deep.json": b"[" * 200_000,
            "latin.json": '{"name": "é"}'.encode("latin-1"),
            "huge.json": b" " * 1_000_001,
        }
        for name, data in contents.items():
            (self.tmp / name).write_bytes(data)
        for name in [*contents, "folder.json", "missing.json"]:
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, name):
                    profile_files.load_profile(self.tmp / name)

    def test_a_file_from_a_newer_version_says_so(self):
        path = self.write(changed(LOOK, schema="lumenosity.profile/2", extra=1))
        with self.assertRaisesRegex(ValueError, "newer version of Lumenosity"):
            profile_files.load_profile(path)


class FolderTests(ProfileFolderCase):
    def test_a_saved_conversion_round_trips_and_renders_the_same(self):
        recipe = Recipe(ops=[INVERT, LEVELS, CURVES])
        saved = profile_files.save_profile(
            self.folder, recipe, "inversion", "Lab roll", "Me", "from my own rebate"
        )
        self.assertEqual(self.list_own(), [saved])
        self.assertEqual(
            (saved["name"], saved["contributor"], saved["note"], saved["version"]),
            ("Lab roll", "Me", "from my own rebate", 1),
        )
        used = Recipe(ops=profile_files.get_profile_ops(self.list_own()[0]))
        picture = make_picture()
        self.assertEqual(
            render(picture, used)[0].tobytes(),
            render(picture, Recipe(ops=[INVERT, CURVES]))[0].tobytes(),
        )

    def test_every_film_round_trips(self):
        for film in ops.invert.KINDS:
            with self.subTest(film=film):
                step = {**INVERT, "kind": film}
                saved = profile_files.save_profile(
                    self.folder, Recipe(ops=[step]), "inversion", f"Film {film}"
                )
                self.assertEqual(saved["settings"]["film"], film)
                self.assertNotIn("curves", saved["settings"])
                (used,) = profile_files.get_profile_ops(saved)
                self.assertEqual(ops.invert.kind_of(used), film)
                self.assertEqual(used["base_rgb"], INVERT["base_rgb"])

    def test_a_look_saved_below_full_strength_looks_the_same_when_chosen(self):
        picture = make_picture()
        saved = profile_files.save_profile(
            self.folder, Recipe(ops=[PORTRA]), "look", "Soft Portra"
        )
        (used,) = profile_files.get_profile_ops(saved)
        self.assertEqual(used["strength"], 1.0)
        expected = render(picture, Recipe(ops=[PORTRA]))[0].tobytes()
        self.assertEqual(render(picture, Recipe(ops=[used]))[0].tobytes(), expected)
        # And again from the photographer's own look, at half of it.
        again = profile_files.save_profile(
            self.folder, Recipe(ops=[{**used, "strength": 0.5}]), "look", "Softer"
        )
        self.assertAlmostEqual(again["settings"]["strength"], 0.3)

    def test_saving_again_under_the_same_name_replaces_and_counts_up(self):
        first = profile_files.save_profile(
            self.folder, Recipe(ops=[INVERT]), "inversion", "Lab roll"
        )
        second = profile_files.save_profile(
            self.folder, Recipe(ops=[{**INVERT, "gamma": 2.0}]), "inversion", " Lab  roll "
        )
        self.assertEqual((second["id"], second["version"]), (first["id"], 2))
        self.assertEqual(self.list_own(), [second])

    def test_a_name_that_is_taken_is_refused_and_nothing_is_written(self):
        profile_files.save_profile(self.folder, Recipe(ops=[INVERT]), "inversion", "Mine")
        before = self.read_folder()
        both = Recipe(ops=[INVERT, PORTRA])
        for kind, name in (("look", "Mine"), ("look", "portra 400"), ("inversion", "HP5 Plus")):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    profile_files.save_profile(self.folder, both, kind, name)
        self.assertEqual(self.read_folder(), before)

    def test_capitals_do_not_make_another_name(self):
        first = profile_files.save_profile(self.folder, Recipe(ops=[INVERT]), "inversion", "Moody")
        second = profile_files.save_profile(self.folder, Recipe(ops=[INVERT]), "inversion", "moody")
        self.assertEqual(
            (second["id"], second["name"], second["version"]), (first["id"], "moody", 2)
        )
        self.assertEqual(self.list_own(), [second])

    def test_only_an_own_profile_of_that_kind_would_be_replaced(self):
        def find(kind, name):
            return profile_files.find_replaced_profile(self.folder, kind, name)

        self.assertIsNone(find("inversion", "Mine"))
        saved = profile_files.save_profile(self.folder, Recipe(ops=[INVERT]), "inversion", "Mine")
        for name in ("Mine", " MINE ", "Mi\u200bne"):
            with self.subTest(name=name):
                self.assertEqual(find("inversion", name), saved)
        for kind, name in (("look", "Mine"), ("inversion", "Mine 2"), ("look", "Portra 400"),
                           ("inversion", ""), ("inversion", "Mine (2)")):
            with self.subTest(kind=kind, name=name):
                self.assertIsNone(find(kind, name))

    def test_a_name_with_something_invisible_in_it_is_not_another_name(self):
        for name in ("Portra\u200b 400", "\ufeffPortra 400", "Ｐortra 400", "Portra\u3164 400"):
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, "comes with"):
                    profile_files.save_profile(self.folder, Recipe(ops=[PORTRA]), "look", name)
                imported, _is_new = profile_files.import_profile(
                    self.folder, self.write(changed(LOOK, name=name, version=len(name)))
                )
                self.assertRegex(imported["name"], r" \(\d\)$")
        for name in ("\u200b", " \u200d\u2060 ", "\u3164"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "empty"):
                profile_files.save_profile(self.folder, Recipe(ops=[PORTRA]), "look", name)
        astronaut = "\U0001f469\u200d\U0001f680 roll"
        saved = profile_files.save_profile(self.folder, Recipe(ops=[PORTRA]), "look", astronaut)
        self.assertEqual(saved["name"], astronaut)

    def test_a_name_that_makes_a_long_id_can_be_saved_twice_over(self):
        recipe = Recipe(ops=[INVERT])
        for name in ("Ⅷ" * 30, "Ⅷ" * 30 + "!", "Ⅷ" * 30 + "?"):
            profile_files.save_profile(self.folder, recipe, "inversion", name)
        ids = [profile["id"] for profile in self.list_own()]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(max(map(len, ids)), profile_schema.ID_MAX)

    def test_nothing_to_save_is_refused(self):
        off = {**PORTRA, "strength": 0.0}
        self.assertEqual(profile_files.list_savable_kinds(Recipe(ops=[LEVELS])), ())
        self.assertEqual(profile_files.list_savable_kinds(Recipe(ops=[off])), ())
        self.assertEqual(
            profile_files.list_savable_kinds(Recipe(ops=[INVERT, PORTRA])),
            ("look", "inversion"),
        )
        for kind in ("look", "inversion", "film"):
            with self.subTest(kind=kind):
                with self.assertRaises(ValueError):
                    profile_files.save_profile(self.folder, Recipe(ops=[off]), kind, "X")
        self.assertFalse(self.folder.exists())

    def test_names_that_make_the_same_file_name_get_files_of_their_own(self):
        for name in ("B&W soft", "B/W soft", "カラー", "日本", "user-x"):
            profile_files.save_profile(self.folder, Recipe(ops=[INVERT]), "inversion", name)
        self.assertEqual(len(self.list_own()), 5)
        self.assertEqual(
            sorted(path.name for path in self.folder.iterdir()),
            sorted(
                f"user-{slug}.json"
                for slug in ("b-w-soft", "b-w-soft-2", "profile", "profile-2", "x")
            ),
        )

    def test_a_file_this_version_cannot_read_is_never_written_over(self):
        self.folder.mkdir()
        newer = self.folder / "user-lab-roll.json"
        newer.write_text('{"schema": "densilume.profile/2"}')
        saved = profile_files.save_profile(
            self.folder, Recipe(ops=[INVERT]), "inversion", "Lab roll"
        )
        self.assertEqual(newer.read_text(), '{"schema": "densilume.profile/2"}')
        self.assertEqual(saved["id"], "user-lab-roll-2")

    def test_the_list_skips_what_is_not_an_own_profile(self):
        self.assertEqual(self.list_own(), [])
        self.folder.mkdir()
        (self.folder / "broken.json").write_text("{")
        (self.folder / "other.json").write_text(json.dumps(changed(LOOK, id="portra-400")))
        (self.folder / "mine.json").write_text(json.dumps(LOOK))
        self.assertEqual(self.list_own(), [LOOK])

    def test_delete_removes_one_file_inside_the_folder_only(self):
        profile_files.save_profile(self.folder, Recipe(ops=[INVERT]), "inversion", "One")
        profile_files.save_profile(self.folder, Recipe(ops=[INVERT]), "inversion", "Two")
        (path, _profile), _two = profile_files.list_profiles(self.folder)
        self.assertTrue(profile_files.delete_profile(self.folder, path))
        self.assertFalse(profile_files.delete_profile(self.folder, path))
        self.assertEqual([profile["name"] for profile in self.list_own()], ["Two"])
        outside = self.write(LOOK)
        with self.assertRaises(ValueError):
            profile_files.delete_profile(self.folder, outside)
        self.assertTrue(outside.exists())


class SharingTests(ProfileFolderCase):
    def test_an_exported_profile_imports_the_same_elsewhere(self):
        for document in (LOOK, INVERSION):
            with self.subTest(kind=document["kind"]):
                target = self.tmp / f"{document['kind']}.json"
                profile_files.export_profile(document, target)
                sent = target.read_bytes()
                imported, is_new = profile_files.import_profile(self.folder, target)
                self.assertTrue(is_new)
                self.assertEqual(imported, document)
                self.assertIn(document, self.list_own())
                self.assertEqual(target.read_bytes(), sent)

    def test_importing_the_same_profile_twice_adds_nothing(self):
        path = self.write(LOOK)
        profile_files.import_profile(self.folder, path)
        before = self.read_folder()
        self.assertEqual(profile_files.import_profile(self.folder, path), (LOOK, False))
        shipped = next(profile_schema.shipped_profiles_dir().glob("*.json"))
        self.assertFalse(profile_files.import_profile(self.folder, shipped)[1])
        self.assertEqual(self.read_folder(), before)

    def test_a_renamed_import_is_known_when_its_file_comes_again(self):
        profile_files.import_profile(self.folder, self.write(LOOK))
        long = changed(LOOK, name="x" * 63 + "y")
        profile_files.import_profile(self.folder, self.write(long))
        shipped = profile_files.load_shipped_profiles()[0]
        for document, name in (
            (changed(LOOK, version=9), "Evening (2)"),
            (changed(LOOK, version=10), "Evening (3)"),
            (changed(long, version=9), "x" * 60 + " (2)"),
            (changed_settings(shipped, contrast=1.7), f"{shipped['name']} (2)"),
        ):
            with self.subTest(name=name):
                path = self.write(document)
                imported, is_new = profile_files.import_profile(self.folder, path)
                self.assertEqual((imported["name"], is_new), (name, True))
                before = self.read_folder()
                for _again in range(2):
                    self.assertEqual(
                        profile_files.import_profile(self.folder, path), (imported, False)
                    )
                self.assertEqual(self.read_folder(), before)

    def test_the_same_values_under_another_name_are_another_profile(self):
        profile_files.import_profile(self.folder, self.write(LOOK))
        for name in ("Dusk", "Evening light", "Evening (0)", "Evening 2"):
            with self.subTest(name=name):
                imported, is_new = profile_files.import_profile(
                    self.folder, self.write(changed(LOOK, name=name))
                )
                self.assertEqual((imported["name"], is_new), (name, True))

    def test_an_import_never_replaces_a_profile_with_the_same_name(self):
        profile_files.import_profile(self.folder, self.write(LOOK))
        before = self.read_folder()
        other = changed_settings(changed(LOOK, version=9), warmth=-0.5)
        imported, is_new = profile_files.import_profile(self.folder, self.write(other))
        self.assertTrue(is_new)
        self.assertEqual((imported["name"], imported["version"]), ("Evening (2)", 9))
        after = self.read_folder()
        self.assertEqual(len(after), 2)
        for name, data in before.items():
            self.assertEqual(after[name], data)

    def test_an_edited_copy_of_a_shipped_look_gets_an_id_and_name_of_its_own(self):
        shipped = profile_files.load_shipped_profiles()[0]
        edited = self.write(changed_settings(shipped, contrast=1.7))
        imported, _is_new = profile_files.import_profile(self.folder, edited)
        self.assertEqual(imported["name"], f"{shipped['name']} (2)")
        self.assertTrue(profile_schema.is_user_id(imported["id"]))
        self.assertEqual(self.list_own(), [imported])

    def test_a_very_long_name_still_gets_its_number(self):
        long = changed(LOOK, name="x" * 64)
        profile_files.import_profile(self.folder, self.write(long))
        second, _is_new = profile_files.import_profile(
            self.folder, self.write(changed(long, version=4))
        )
        self.assertEqual(second["name"], "x" * 60 + " (2)")

    def test_a_bad_file_is_refused_and_nothing_is_written(self):
        with self.assertRaises(ValueError):
            profile_files.import_profile(self.folder, self.write(without(LOOK, "note")))
        self.assertFalse(self.folder.exists())

    def test_a_failed_export_leaves_nothing_behind(self):
        with self.assertRaises(ValueError):
            profile_files.export_profile(LOOK, self.tmp / "look.txt")
        with self.assertRaises(OSError):
            profile_files.export_profile(LOOK, self.tmp / "nowhere" / "look.json")
        occupied = self.tmp / "taken.json"
        occupied.mkdir()
        with self.assertRaises(OSError):
            profile_files.export_profile(LOOK, occupied)
        self.assertEqual([path.name for path in self.tmp.iterdir()], ["taken.json"])


class OwnLookInRecipeTests(ProfileFolderCase):
    """A recipe with a photographer's own look needs no profile file."""

    def setUp(self):
        super().setUp()
        (self.step,) = profile_files.get_profile_ops(LOOK)
        self.recipe = Recipe(ops=[self.step])

    def test_it_renders_from_the_recipe_alone(self):
        picture = make_picture()
        before = picture.tobytes()
        rendered = render(picture, self.recipe)[0]
        self.assertEqual(
            rendered.tobytes(),
            filmprofiles.apply_look(picture, LOOK["settings"]).tobytes(),
        )
        self.assertNotEqual(rendered.tobytes(), before)
        self.assertEqual(picture.tobytes(), before)

    def test_it_survives_a_settings_file_and_a_preset(self):
        path = self.tmp / "settings.json"
        recipes.save(self.recipe, path)
        loaded = recipes.load(path)
        self.assertEqual(loaded.ops, self.recipe.ops)
        self.assertEqual(recipes.recipe_hash(loaded), recipes.recipe_hash(self.recipe))
        presets.save_preset(self.tmp / "presets", "Mine", self.recipe.ops)
        self.assertEqual(
            presets.load_preset(self.tmp / "presets", "Mine")["ops"], self.recipe.ops
        )

    def test_a_scan_applies_it(self):
        for to_exposure in (
            recipes.recipe_to_exposure, recipes.exposure_settings_from_recipe
        ):
            with self.subTest(to_exposure.__name__):
                exposure = to_exposure(self.recipe)
                self.assertEqual(
                    recipes.exposure_full_recipe(exposure).ops, self.recipe.ops
                )
                scanned, steps = jobs.apply_exposure_adjustments(make_picture(), exposure)
                self.assertEqual(steps, ["film profile"])
                self.assertEqual(
                    scanned.tobytes(), render(make_picture(), self.recipe)[0].tobytes()
                )

    def test_a_look_that_comes_with_the_app_is_stored_as_before(self):
        portra = Recipe(ops=[{**PORTRA, "strength": 1.0}])
        self.assertEqual(
            portra.to_dict()["ops"],
            [{"op": "film_look", "v": 1, "profile": "portra-400", "strength": 1.0}],
        )
        self.assertEqual(recipes.recipe_to_exposure(portra)["profile"], "portra-400")

    def test_a_malformed_own_look_raises_value_error(self):
        look = self.step["look"]
        cases = {
            "an own id without its look": without(self.step, "look"),
            "a look under the app's id": {**self.step, "profile": "portra-400"},
            "a look without an id": without(self.step, "profile"),
            "a look that is no object": {**self.step, "look": "evening"},
            "no name": {**self.step, "look": without(look, "name")},
            "an unknown value": {**self.step, "look": {**look, "glow": 1}},
            "a value out of range": {**self.step, "look": {**look, "contrast": 9}},
            "an unknown setting": {**self.step, "tint": 1},
            "strength out of range": {**self.step, "strength": 2},
        }
        for name, step in cases.items():
            with self.subTest(name):
                with self.assertRaisesRegex(ValueError, "film_look"):
                    ops.validate_op(step)


if __name__ == "__main__":
    unittest.main()
