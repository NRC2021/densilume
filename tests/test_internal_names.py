"""Issue #420 — the internal names say Lumenosity, and what was saved before still opens.

River chose a full rename (ADR-0013, 2026-12-27) and Luz agreed the design
on 2026-12-30. What the app writes now carries the new name; what it
wrote before the rename still opens, forever, and is never written:

- the settings, cache and data folders are ``~/.config/lumenosity/``,
  ``~/.cache/lumenosity/`` and ``$XDG_DATA_HOME/lumenosity/``;
- the settings file beside a picture is ``<picture>.lumenosity.json``.
  At each place it is looked for, the new name is read first and then
  the old one, so a new file shadows an old one beside the same capture,
  and a picture's own old file still beats its capture's new one. A save
  writes only the new name and leaves an old file byte-identical (with
  no backup: it is not replaced);
- recipes and presets are written as ``lumenosity.recipe/1`` and
  ``lumenosity.preset/1``; the old ids still load. A recipe's hash is
  still worked out with the old id, so it is the value the build before
  the rename gave (pinned below);
- film profiles (issue #91) live in ``~/.config/lumenosity/profiles/`` and
  are written as ``lumenosity.profile/1``, the eight looks that come with
  the app included; a ``densilume.profile/1`` file, built in or the
  photographer's own, still loads;
- an export archives an old settings file under the new name with its
  bytes unchanged, and the manifest records the id the file carries; a
  raw archive made before the rename still verifies, opens and renders
  to the same pixels;
- converter tools are looked up path by path in ``~/.local/opt/lumenosity/``
  and then in the old folder; new tool files go to the new folder, and
  the old folder is never copied or moved;
- ``install.sh`` puts the program in ``~/.local/share/lumenosity/studio/``
  and removes the program copy from before the rename, never the archive
  beside it; ``uninstall.sh`` knows both names; ``scripts/install_ruff.sh``
  installs to ``lumenosity-dev`` and keeps using a pinned copy under the
  old name;
- nothing under ``studio/`` or in ``studio_entry.py`` spells the old name
  except ``studio/legacy_names.py`` (and the repository address).

Every test points ``HOME`` and the XDG folders at a temporary home, or
works in a scratch folder; none reads or writes the real home, runs a
real converter or touches the network. The installer tests run the real
scripts in a temporary home and skip where GTK 4 + libadwaita are
missing, as the #419 tests do.

Issue: https://github.com/NRC2021/densilume/issues/420

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_internal_names -v
"""

import ast
import hashlib
import importlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import edit_io, export, jobs, metadata, presets  # noqa: E402
from studio import raw_archive  # noqa: E402
from studio import recipe as recipes  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from tests.test_install_scripts import INSTALLER_CAN_RUN  # noqa: E402
from tests.test_lumenosity_name import home_env, make_home, run_script  # noqa: E402

#: The ids and the settings-file ending as written before the rename.
OLD_RECIPE_ID = "densilume.recipe/1"
OLD_PRESET_ID = "densilume.preset/1"
OLD_SUFFIX = ".densilume.json"
NEW_SUFFIX = ".lumenosity.json"

LEVELS = {"op": "levels", "v": 1, "black": 12, "mid": 1.25, "white": 240}
SHARPEN = {"op": "sharpen", "v": 1, "amount": 1.5}

#: A recipe as a file holds it. ``PINNED_HASH`` is ``recipe_hash`` of it as
#: the build before the rename (b797328) computed it, with the same code
#: path: ``Recipe.from_dict`` of this dict with the old id, then
#: ``recipe_hash``. A hash recorded before the rename must still match.
PINNED_RECIPE = {
    "source": {
        "path": "roll01/frame07.tiff",
        "sha256": "ab" * 32,
        "size": [640, 480],
        "kind": "negative-color",
    },
    "ops": [LEVELS, SHARPEN],
    "output": {"depth": "8", "icc": None, "size": None},
}
PINNED_HASH = "a7b780e84576f28ae1712c02c6076102fa7a0059db3e7fd00f68919a29e37a20"

#: A settings file this build cannot read (an op id it lacks).
UNREADABLE_OLD = {
    "schema": OLD_RECIPE_ID,
    "source": None,
    "ops": [LEVELS, {"op": "film_grain_v9", "v": 1, "amount": 3}],
    "output": {"depth": "8", "icc": None, "size": None},
}


def scratch_parent():
    return "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch(test_case):
    """A scratch folder, removed after the test."""
    path = Path(tempfile.mkdtemp(prefix="lumenosity-names-", dir=scratch_parent())).resolve()
    test_case.addCleanup(shutil.rmtree, path, ignore_errors=True)
    return path


def use_home(test_case, home):
    """Point HOME and the XDG folders at ``home`` for the rest of the test."""
    patcher = mock.patch.dict(os.environ, home_env(home))
    patcher.start()
    test_case.addCleanup(patcher.stop)
    return home


def studio_module(name):
    """``studio.<name>``, imported when a test needs it (a module this issue
    adds is missing on a tree from before it, and only that test fails)."""
    return importlib.import_module(f"studio.{name}")


def write_tiff(path, colour=(120, 130, 140), size=(16, 12)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, colour).save(path, format="TIFF")
    return path


def write_old_sidecar(capture, recipe=None, data=None):
    """``<capture>.densilume.json`` as the app wrote it before the rename.

    ``recipe`` is written with the old id (the format is otherwise the
    same); ``data`` is written as it is. Returns ``(path, bytes)``.
    """
    if data is None:
        data = (recipe or Recipe(ops=[LEVELS])).to_dict()
        data["schema"] = OLD_RECIPE_ID
    path = Path(str(capture) + OLD_SUFFIX)
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path, path.read_bytes()


def tree_bytes(root):
    """``{relative path: bytes}`` of every file under ``root``."""
    root = Path(root)
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


def put_file(path, text="", mode=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if mode is not None:
        path.chmod(mode)
    return path


# ---------------------------------------------------------------------------
# the code itself
# ---------------------------------------------------------------------------


class NoOldNameInCodeTests(unittest.TestCase):
    """Nothing under ``studio/`` or in ``studio_entry.py`` spells the old
    name, in any case, except ``studio/legacy_names.py`` and the repository
    address ``NRC2021/densilume``. Files are read as bytes, so the stylesheet
    and any data file count."""

    OLD = re.compile(rb"densilume", re.IGNORECASE)
    REPO_ADDRESS = b"NRC2021/densilume"

    def test_only_the_legacy_names_module_spells_the_old_name(self):
        legacy = REPO_ROOT / "studio" / "legacy_names.py"
        self.assertTrue(legacy.is_file(), "studio/legacy_names.py keeps the old names")
        files = [
            path for path in sorted((REPO_ROOT / "studio").rglob("*"))
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
        ] + [REPO_ROOT / "studio_entry.py"]
        hits = []
        for path in files:
            if path == legacy:
                continue
            for number, line in enumerate(path.read_bytes().splitlines(), 1):
                if self.OLD.search(line.replace(self.REPO_ADDRESS, b"")):
                    text = line.decode("utf-8", "replace").strip()
                    hits.append(f"  {path.relative_to(REPO_ROOT)}:{number}: {text}")
        if hits:
            self.fail(
                f"{len(hits)} line(s) spell the old name outside studio/legacy_names.py "
                "(use studio.app_dirs or studio.legacy_names):\n" + "\n".join(hits)
            )

    def test_the_app_id_is_the_new_one(self):
        tree = ast.parse((REPO_ROOT / "studio" / "main.py").read_text(encoding="utf-8"))
        ids = [
            node.value.value for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "APP_ID" for t in node.targets)
        ]
        self.assertEqual(ids, ["io.github.nrc2021.Lumenosity"])
        self.assertEqual(studio_module("legacy_names").APP_ID, "org.densilume.Studio")


# ---------------------------------------------------------------------------
# folders
# ---------------------------------------------------------------------------


class FolderTests(unittest.TestCase):
    """The app's own folders carry the new name, worked out from HOME and
    XDG_DATA_HOME when they are asked for."""

    def setUp(self):
        self.home = use_home(self, make_home(self))

    def test_settings_presets_and_layouts_are_in_the_new_config_folder(self):
        from studio import layouts, settings

        config = self.home / ".config" / "lumenosity"
        self.assertEqual(settings.default_settings_path(), config / "settings.json")
        self.assertEqual(presets.default_presets_dir(), config / "presets")
        self.assertEqual(layouts.default_layouts_dir(), config / "layouts")
        app_dirs = studio_module("app_dirs")
        self.assertEqual(app_dirs.config_dir(), config)
        self.assertEqual(app_dirs.legacy_config_dir(), self.home / ".config" / "densilume")

    def test_the_archive_is_in_the_new_data_folder(self):
        from studio import archive_db

        self.assertEqual(
            archive_db.default_path(),
            self.home / ".local" / "share" / "lumenosity" / "archive.db",
        )
        elsewhere = self.home / "data"
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(elsewhere)}):
            self.assertEqual(archive_db.default_path(), elsewhere / "lumenosity" / "archive.db")
            app_dirs = studio_module("app_dirs")
            self.assertEqual(app_dirs.legacy_archive_path(), elsewhere / "densilume" / "archive.db")

    def test_the_cache_and_darktable_staging_folders_carry_the_new_name(self):
        from studio.adapters import darktable

        app_dirs = studio_module("app_dirs")
        self.assertEqual(app_dirs.cache_dir(), self.home / ".cache" / "lumenosity")
        self.assertEqual(darktable.STAGING_ROOT.name, "lumenosity-staging")

    def test_messages_name_the_folders_the_app_uses(self):
        app_dirs = studio_module("app_dirs")
        self.assertEqual(app_dirs.display_dir(app_dirs.config_dir()), "~/.config/lumenosity/")
        self.assertEqual(app_dirs.display_dir(app_dirs.cache_dir()), "~/.cache/lumenosity/")
        self.assertEqual(app_dirs.display_dir(Path("/srv/films")), "/srv/films/")


# ---------------------------------------------------------------------------
# converter tools
# ---------------------------------------------------------------------------


class ToolFolderTests(unittest.TestCase):
    """Tools are looked up path by path: the new folder, then the old one."""

    def setUp(self):
        self.home = use_home(self, make_home(self))
        self.new = self.home / ".local" / "opt" / "lumenosity"
        self.old = self.home / ".local" / "opt" / "densilume"

    def assertInsideHome(self, path):
        # Never let a default reach the real tools folder.
        self.assertTrue(
            str(path).startswith(str(self.home) + os.sep),
            f"{path} is outside the temporary home",
        )

    def test_a_tool_is_found_in_the_new_folder_first_then_the_old_one(self):
        app_dirs = studio_module("app_dirs")
        self.assertEqual(app_dirs.tools_dirs(), (self.new, self.old))
        self.assertEqual(app_dirs.find_tool("bin/minilab"), self.new / "bin" / "minilab")
        put_file(self.old / "bin" / "minilab", "#!/bin/sh\n", 0o755)
        self.assertEqual(app_dirs.find_tool("bin/minilab"), self.old / "bin" / "minilab")
        put_file(self.new / "bin" / "minilab", "#!/bin/sh\n", 0o755)
        self.assertEqual(app_dirs.find_tool("bin/minilab"), self.new / "bin" / "minilab")
        for bad in ("/usr/bin/minilab", "../densilume/bin/minilab"):
            with self.assertRaises(ValueError):
                app_dirs.find_tool(bad)

    def test_adapters_default_to_the_tool_they_find(self):
        from studio.adapters.minilab import MinilabAdapter
        from studio.adapters.negative_vibes import NegativeVibesAdapter

        put_file(self.old / "bin" / "minilab", "#!/bin/sh\n", 0o755)
        put_file(self.old / "bin" / "nv-cli", "#!/bin/sh\n", 0o755)
        self.assertEqual(MinilabAdapter().tool_path, str(self.old / "bin" / "minilab"))
        self.assertEqual(NegativeVibesAdapter().tool_path, str(self.old / "bin" / "nv-cli"))
        put_file(self.new / "bin" / "minilab", "#!/bin/sh\n", 0o755)
        self.assertEqual(MinilabAdapter().tool_path, str(self.new / "bin" / "minilab"))

    def test_negpy_uses_an_unpack_made_under_the_old_name(self):
        from studio.adapters.negpy import NegPyAdapter

        put_file(self.old / "negpy-squashfs" / "AppRun", "#!/bin/sh\n", 0o755)
        adapter = NegPyAdapter()
        self.assertEqual(adapter.squashfs_dir, str(self.old / "negpy-squashfs"))
        self.assertTrue(adapter.is_available())

    def test_negpy_unpacks_afresh_into_the_new_folder(self):
        """Only the AppImage, in the old folder: the unpack goes to the new
        folder (made on the spot) and the old folder is left as it was."""
        from studio.adapters.negpy import NegPyAdapter

        apprun = (
            "#!/bin/sh\n"
            "input=''; outdir=''; prev=''\n"
            "for arg in \"$@\"; do\n"
            "  case \"$prev\" in --render) input=\"$arg\" ;; --output-dir) outdir=\"$arg\" ;; esac\n"
            "  prev=\"$arg\"\n"
            "done\n"
            "cp \"$input\" \"$outdir/negpy_stub.tif\"\n"
        )
        appimage = put_file(
            self.old / "bin" / "NegPy-0.71.1-x86_64.AppImage",
            "#!/bin/sh\n"
            "[ \"$1\" = --appimage-extract ] || exit 2\n"
            "mkdir -p squashfs-root\n"
            "cat > squashfs-root/AppRun <<'APPRUN'\n" + apprun + "APPRUN\n"
            "chmod 755 squashfs-root/AppRun\n",
            0o755,
        )
        old_before = tree_bytes(self.old)
        scan = write_tiff(self.home / "scans" / "scan.tiff")
        adapter = NegPyAdapter()
        self.assertEqual(adapter.tool_path, str(appimage))
        self.assertEqual(adapter.squashfs_dir, str(self.new / "negpy-squashfs"))
        self.assertInsideHome(adapter.tool_path)
        self.assertInsideHome(adapter.squashfs_dir)

        result = adapter.convert(str(scan), str(self.home / "out"))

        self.assertEqual(result.exit_code, 0, result.warnings)
        self.assertTrue((self.new / "negpy-squashfs" / "AppRun").is_file())
        self.assertEqual(tree_bytes(self.old), old_before)

    def test_darktable_reads_each_preset_from_either_folder(self):
        from studio.adapters.darktable import DarktableAdapter

        old_xmp = put_file(self.old / "share" / "xmp" / "negadoctor_color.xmp", "<old/>")
        adapter = DarktableAdapter()
        self.assertEqual(
            adapter.xmp_dirs,
            [str(self.new / "share" / "xmp"), str(self.old / "share" / "xmp")],
        )
        self.assertEqual(adapter.preset_path("color"), old_xmp)
        new_xmp = put_file(self.new / "share" / "xmp" / "negadoctor_color.xmp", "<new/>")
        self.assertEqual(DarktableAdapter().preset_path("color"), new_xmp)
        # A preset found in neither is named in the new folder.
        self.assertEqual(
            DarktableAdapter().preset_path("bw"),
            self.new / "share" / "xmp" / "negadoctor_bw.xmp",
        )

    def test_the_tools_manifest_is_read_from_the_new_folder_first(self):
        from studio.adapters._common import manifest_tool_version

        def manifest(folder, version):
            put_file(
                folder / "tools_manifest.json",
                json.dumps({"tools": {"negpy": {"version": version}}}),
            )

        manifest(self.old, "0.71.1-old")
        self.assertEqual(manifest_tool_version("negpy"), "0.71.1-old")
        manifest(self.new, "0.71.1-new")
        self.assertEqual(manifest_tool_version("negpy"), "0.71.1-new")

    def test_colour_profiles_are_searched_in_the_new_tools_folder_first(self):
        from studio import icc

        self.assertEqual(
            icc.profile_search_dirs()[:2],
            [self.new / "share" / "icc", self.old / "share" / "icc"],
        )


# ---------------------------------------------------------------------------
# the settings file beside a picture
# ---------------------------------------------------------------------------


class SidecarNameTests(unittest.TestCase):
    """Read the old name, write the new one."""

    def setUp(self):
        self.tmp = make_scratch(self)

    def test_old_files_load_at_each_place_and_a_save_beside_them_writes_the_new_name(self):
        image = write_tiff(self.tmp / "roll_exposure01_adjusted.tiff")
        places = (
            image,
            write_tiff(self.tmp / "roll_exposure01.tiff"),
            write_tiff(self.tmp / "roll_exposure01_capture8.tiff"),
        )
        for capture in reversed(places):
            with self.subTest(capture=capture.name):
                old, old_bytes = write_old_sidecar(capture, Recipe(ops=[LEVELS]))
                loaded = recipes.load_sidecar(image)
                self.assertEqual(loaded["status"], "loaded")
                self.assertEqual(loaded["path"], old)
                self.assertEqual(loaded["recipe"].ops, [LEVELS])

                written = recipes.save_sidecar(Recipe(ops=[SHARPEN]), capture)

                self.assertEqual(written, Path(str(capture) + NEW_SUFFIX))
                self.assertEqual(old.read_bytes(), old_bytes)
                # The new file now shadows the old one at that place.
                self.assertEqual(recipes.load_sidecar(image)["path"], written)
                self.assertEqual(recipes.find_sidecar(image), written)

    def test_a_pictures_own_old_file_beats_its_captures_new_one(self):
        image = write_tiff(self.tmp / "roll_adjusted.tiff")
        capture = write_tiff(self.tmp / "roll.tiff")
        own_old, _ = write_old_sidecar(image, Recipe(ops=[SHARPEN]))
        capture_new = recipes.save_sidecar(Recipe(ops=[LEVELS]), capture)

        self.assertEqual(recipes.find_sidecar(image), own_old)
        self.assertEqual(recipes.load_sidecar(image)["recipe"].ops, [SHARPEN])
        self.assertEqual(
            [p.name for p in recipes.sidecar_candidates(image)],
            [
                "roll_adjusted.tiff" + NEW_SUFFIX, "roll_adjusted.tiff" + OLD_SUFFIX,
                "roll.tiff" + NEW_SUFFIX, "roll.tiff" + OLD_SUFFIX,
                "roll_capture8.tiff" + NEW_SUFFIX, "roll_capture8.tiff" + OLD_SUFFIX,
            ],
        )
        self.assertEqual(capture_new.name, "roll.tiff" + NEW_SUFFIX)

    def test_an_old_file_this_build_cannot_read_is_shadowed_with_no_backup(self):
        capture = write_tiff(self.tmp / "roll.tiff")
        old, old_bytes = write_old_sidecar(capture, data=UNREADABLE_OLD)

        written, backup = recipes.save_sidecar_with_backup(Recipe(ops=[SHARPEN]), capture)

        self.assertEqual(written, Path(str(capture) + NEW_SUFFIX))
        self.assertIsNone(backup)
        self.assertEqual(old.read_bytes(), old_bytes)
        self.assertEqual(list(self.tmp.glob("*unreadable*")), [])
        self.assertEqual(recipes.load(written).ops, [SHARPEN])

    def test_the_edit_pane_opens_an_old_file_and_saves_the_new_name(self):
        src = write_tiff(self.tmp / "frame.tiff")
        old, old_bytes = write_old_sidecar(src, Recipe(ops=[LEVELS]))
        src_bytes = src.read_bytes()

        opened, note = edit_io.open_for_edit(src)
        self.assertIsNone(note)
        self.assertEqual(opened.ops, [LEVELS])

        saved = edit_io.save_edit(src, Recipe(ops=[LEVELS, SHARPEN]))

        self.assertTrue(saved["ok"], saved["message"])
        self.assertEqual(Path(saved["sidecar"]), Path(str(src) + NEW_SUFFIX))
        self.assertEqual(old.read_bytes(), old_bytes)
        self.assertEqual(src.read_bytes(), src_bytes)
        reopened, _note = edit_io.open_for_edit(src)
        self.assertEqual(reopened.ops, [LEVELS, SHARPEN])

    def test_a_rescan_never_leaves_an_old_file_describing_the_previous_capture(self):
        """A capture with only an old settings file, scanned again with no
        software settings: the new file describes the new capture."""
        capture = write_tiff(self.tmp / "roll_exposure01.tiff", colour=(10, 20, 30))
        old, old_bytes = write_old_sidecar(
            capture, Recipe(ops=[LEVELS], source=recipes.source_from_file(capture))
        )
        write_tiff(capture, colour=(200, 180, 160))  # the new capture, same name
        with Image.open(capture) as im:
            im.load()
            image, steps = jobs.apply_exposure_adjustments(im, {})
        self.assertEqual(steps, [])

        sidecar, error = jobs.write_adjusted_outputs(
            {}, str(capture), image, str(self.tmp / "roll_exposure01_adjusted.tiff"), steps
        )

        self.assertIsNone(error)
        self.assertEqual(Path(sidecar), Path(str(capture) + NEW_SUFFIX))
        written = recipes.load(sidecar)
        self.assertEqual(written.ops, [])
        self.assertEqual(written.source, recipes.source_from_file(capture))
        self.assertEqual(old.read_bytes(), old_bytes)
        self.assertEqual(recipes.find_sidecar(capture), Path(sidecar))

    def test_a_picture_record_is_looked_up_once_per_capture(self):
        """Settings files have two names; the picture record has only ever
        had its Lumenosity one, so it is looked for once at each place."""
        image = self.tmp / "roll_adjusted.tiff"
        self.assertEqual(
            metadata.meta_candidates(image),
            [Path(str(c) + ".lumenosity.meta.json") for c in recipes.sidecar_captures(image)],
        )
        self.assertEqual(
            [p.name for p in metadata.meta_candidates(image)],
            [
                "roll_adjusted.tiff.lumenosity.meta.json",
                "roll.tiff.lumenosity.meta.json",
                "roll_capture8.tiff.lumenosity.meta.json",
            ],
        )


# ---------------------------------------------------------------------------
# format ids and the recipe hash
# ---------------------------------------------------------------------------


class FormatIdTests(unittest.TestCase):
    """New ids are written, old ids are read, unknown ids are refused."""

    def setUp(self):
        self.tmp = make_scratch(self)

    def test_recipes_are_written_with_the_new_id_and_old_ones_still_load(self):
        path = recipes.save(Recipe(ops=[LEVELS]), self.tmp / "new.json")
        self.assertEqual(json.loads(path.read_text())["schema"], "lumenosity.recipe/1")
        old = self.tmp / "old.json"
        old.write_text(json.dumps(dict(PINNED_RECIPE, schema=OLD_RECIPE_ID)))
        self.assertEqual(recipes.load(old).ops, [LEVELS, SHARPEN])
        for unknown in ("densilume.recipe/2", "lumenosity.recipe/2", "lumenosity.preset/1"):
            with self.subTest(schema=unknown), self.assertRaises(ValueError):
                recipes.Recipe.from_dict(dict(PINNED_RECIPE, schema=unknown))

    def test_presets_are_written_with_the_new_id_and_old_ones_still_load(self):
        folder = self.tmp / "presets"
        path = presets.save_preset(folder, "Warm print", [LEVELS])
        self.assertEqual(json.loads(path.read_text())["schema"], "lumenosity.preset/1")
        old = folder / "Old-look.json"
        old.write_text(json.dumps({"schema": OLD_PRESET_ID, "name": "Old look", "ops": [SHARPEN]}))
        self.assertEqual(presets.load_preset(folder, "Old look")["ops"], [SHARPEN])
        bad = folder / "Bad-look.json"
        bad.write_text(json.dumps({"schema": "lumenosity.preset/2", "name": "Bad look", "ops": [SHARPEN]}))
        with self.assertRaises(ValueError):
            presets.load_preset(folder, "Bad look")

    def test_the_recipe_hash_is_the_one_the_build_before_the_rename_gave(self):
        old = recipes.Recipe.from_dict(dict(PINNED_RECIPE, schema=OLD_RECIPE_ID))
        self.assertEqual(recipes.recipe_hash(old), PINNED_HASH)
        new = recipes.Recipe.from_dict(dict(PINNED_RECIPE, schema="lumenosity.recipe/1"))
        self.assertEqual(recipes.recipe_hash(new), PINNED_HASH)
        saved = recipes.load(recipes.save(new, self.tmp / "saved.json"))
        self.assertEqual(recipes.recipe_hash(saved), PINNED_HASH)


class ProfileNameTests(unittest.TestCase):
    """Film profiles (issue #91, merged after the rename began): the folder,
    the format id and the eight looks that come with the app say Lumenosity;
    a profile saved before still loads, built in or the photographer's own."""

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

    def setUp(self):
        self.tmp = make_scratch(self)

    def write(self, name, data):
        path = self.tmp / name
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path

    def test_the_profiles_folder_is_in_the_new_config_folder(self):
        from studio import profile_files

        home = use_home(self, make_home(self))
        self.assertEqual(
            profile_files.default_profiles_dir(), home / ".config" / "lumenosity" / "profiles"
        )

    def test_the_looks_that_come_with_the_app_carry_the_new_id(self):
        from studio import profile_schema

        files = sorted(profile_schema.shipped_profiles_dir().glob("*.json"))
        self.assertEqual(len(files), 8)
        for path in files:
            with self.subTest(file=path.name):
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(raw["schema"], "lumenosity.profile/1")

    def test_a_profile_saved_before_the_rename_still_loads(self):
        from studio import profile_files

        old = self.write("evening.json", dict(self.LOOK, schema="densilume.profile/1"))
        old_bytes = old.read_bytes()
        self.assertEqual(profile_files.load_profile(old), self.LOOK)
        self.assertEqual(old.read_bytes(), old_bytes)

    def test_a_built_in_look_with_the_old_id_still_loads(self):
        from studio import profile_files, profile_schema

        shipped = sorted(profile_schema.shipped_profiles_dir().glob("*.json"))[0]
        raw = json.loads(shipped.read_text(encoding="utf-8"))
        old = self.write(shipped.name, dict(raw, schema="densilume.profile/1"))
        loaded = profile_files.load_profile(old)
        self.assertEqual(loaded, profile_files.load_profile(shipped))
        self.assertEqual(loaded["schema"], "lumenosity.profile/1")

    def test_a_profile_from_a_newer_version_says_so_under_either_name(self):
        from studio import profile_files

        for schema in ("lumenosity.profile/2", "densilume.profile/2"):
            with self.subTest(schema=schema):
                newer = self.write("newer.json", dict(self.LOOK, schema=schema))
                with self.assertRaisesRegex(ValueError, "newer version of Lumenosity"):
                    profile_files.load_profile(newer)

    def test_a_profile_is_saved_and_imported_with_the_new_id(self):
        from studio import profile_files

        folder = self.tmp / "profiles"
        old = self.write("evening.json", dict(self.LOOK, schema="densilume.profile/1"))
        profile, added = profile_files.import_profile(folder, old)
        self.assertTrue(added)
        [stored] = sorted(folder.glob("*.json"))
        self.assertEqual(json.loads(stored.read_text(encoding="utf-8"))["schema"], "lumenosity.profile/1")
        self.assertEqual(profile["schema"], "lumenosity.profile/1")


# ---------------------------------------------------------------------------
# export and raw archives
# ---------------------------------------------------------------------------


class ExportTests(unittest.TestCase):
    """An old settings file is archived under the new name, bytes unchanged."""

    def setUp(self):
        self.tmp = make_scratch(self)

    def test_an_old_settings_file_is_archived_under_the_new_name_byte_for_byte(self):
        scan = write_tiff(self.tmp / "scan.tiff")
        recipe = Recipe(ops=[LEVELS], source=recipes.source_from_file(scan))
        old, old_bytes = write_old_sidecar(scan, recipe)
        scan_bytes = scan.read_bytes()
        out = self.tmp / "archive"

        result = export.export_scan(original_path=str(scan), output_dir=str(out))

        self.assertTrue(result["success"], result["errors"])
        archived = out / ("scan.tiff" + NEW_SUFFIX)
        self.assertEqual(archived.read_bytes(), old_bytes)
        self.assertEqual(list(out.glob("*" + OLD_SUFFIX)), [])
        entry = json.loads(Path(result["manifest_path"]).read_text())["recipe"]
        self.assertEqual(entry["schema"], OLD_RECIPE_ID)
        self.assertEqual(entry["archived_as"], archived.name)
        self.assertEqual(entry["sha256"], recipes.recipe_hash(recipes.load(old)))
        self.assertEqual(entry["file_sha256"], hashlib.sha256(old_bytes).hexdigest())
        self.assertEqual(old.read_bytes(), old_bytes)
        self.assertEqual(scan.read_bytes(), scan_bytes)


class EditPageStub:
    """The two hooks ``raw_archive.attach_to_edit_page`` uses; no GTK."""

    def __init__(self):
        self.openers = []
        self.toasts = []

    def register_opener(self, opener, patterns, label):
        self.openers.append(opener)

    def _toast(self, message):
        self.toasts.append(message)


def make_pre_change_archive(scan, archive):
    """A raw archive exactly as the build before the rename wrote it.

    That build archived the settings file under its own (old) name and
    recorded the old id. The archive is made by today's export from an old
    settings file (so the archived bytes carry the old id), then the
    archived file is given back its old name, with the manifest's
    ``recipe.archived_as`` and ``checksums`` to match.
    """
    result = raw_archive.export_raw_archive(str(scan), str(archive))
    if not result["ok"]:
        raise AssertionError(result["message"])
    manifest_path = Path(result["manifest_path"])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    name = manifest["recipe"]["archived_as"]
    old_name = name[: -len(NEW_SUFFIX)] + OLD_SUFFIX if name.endswith(NEW_SUFFIX) else name
    if old_name != name:
        (archive / name).rename(archive / old_name)
        manifest["recipe"]["archived_as"] = old_name
        manifest["checksums"][old_name] = manifest["checksums"].pop(name)
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return archive / old_name, manifest


class PreChangeRawArchiveTests(unittest.TestCase):
    """A raw archive made before the rename verifies, opens, renders to the
    same pixels, and re-edits beside itself; it is never written to."""

    def setUp(self):
        self.tmp = make_scratch(self)
        self.scan = self.tmp / "scan.tiff"
        Image.linear_gradient("L").resize((32, 32)).convert("RGB").save(self.scan)
        recipe = Recipe(ops=[LEVELS], source=recipes.source_from_file(self.scan))
        write_old_sidecar(self.scan, recipe)
        self.archive = self.tmp / "roll_01"
        self.sidecar, self.manifest = make_pre_change_archive(self.scan, self.archive)
        self.archive_bytes = tree_bytes(self.archive)

    def tearDown(self):
        self.assertEqual(tree_bytes(self.archive), self.archive_bytes, "the archive was written to")

    def test_an_archive_from_before_the_rename_still_opens_and_renders_the_same(self):
        self.assertEqual(self.sidecar.name, "scan.tiff" + OLD_SUFFIX)
        self.assertEqual(self.manifest["recipe"]["schema"], OLD_RECIPE_ID)

        verified = raw_archive.verify_archive(str(self.archive))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertEqual(verified["recipe_status"], "loaded")
        capture, recipe, note = raw_archive.open_archive(str(self.archive))
        self.assertEqual(note, raw_archive.OPENED_NOTE)
        self.assertEqual(recipe.ops, [LEVELS])
        self.assertEqual(
            raw_archive.render_fingerprint(capture, recipe), self.manifest["render_fingerprint"]
        )

        page = EditPageStub()
        raw_archive.attach_to_edit_page(page)
        target = page.openers[0](str(self.archive))
        self.assertEqual(target.image_path, capture)
        saved = edit_io.save_target(target, recipe)

        self.assertTrue(saved["ok"], saved["message"])
        render = Path(saved["render"])
        self.assertEqual(render.parent, self.tmp / "roll_01_renders")
        self.assertEqual(Path(saved["sidecar"]), Path(str(render) + NEW_SUFFIX))
        self.assertEqual(list(render.parent.glob("*" + OLD_SUFFIX)), [])


# ---------------------------------------------------------------------------
# installers
# ---------------------------------------------------------------------------


@unittest.skipUnless(INSTALLER_CAN_RUN, "install.sh needs bash, GTK 4 and libadwaita")
class InstallerTests(unittest.TestCase):
    """install.sh moves the program; uninstall.sh knows both names."""

    ARCHIVE = {"archive.db": b"SQLite format 3\x00 rolls", "archive.db-wal": b"wal",
               "archive.db-shm": b"shm"}

    def setUp(self):
        self.home = make_home(self)
        self.share = self.home / ".local" / "share"
        self.old_root = self.share / "densilume"
        self.new_root = self.share / "lumenosity"

    def put_old_program(self, with_archive=True):
        """What an install from before #420 left in the old data folder."""
        for name in ("studio", ".studio.new", ".studio.old"):
            put_file(self.old_root / name / "__init__.py", "# old program\n")
        if with_archive:
            for name, data in self.ARCHIVE.items():
                (self.old_root / name).write_bytes(data)

    def test_install_moves_the_program_and_never_touches_the_archive(self):
        self.put_old_program()

        output = run_script(self, self.home, "install.sh")

        self.assertTrue((self.new_root / "studio" / "__main__.py").is_file())
        launcher = (self.home / ".local" / "bin" / "lumenosity").read_text()
        self.assertIn('APP_ROOT="$HOME/.local/share/lumenosity"', launcher)
        for name in ("studio", ".studio.new", ".studio.old"):
            self.assertFalse(os.path.lexists(self.old_root / name), f"{name} was left behind")
        self.assertEqual(tree_bytes(self.old_root), self.ARCHIVE)
        self.assertIn(f"left {self.old_root} in place", output)
        self.assertFalse((self.new_root / "archive.db").exists(), "install.sh copied the archive")

    def test_an_old_folder_holding_only_the_program_goes(self):
        self.put_old_program(with_archive=False)

        output = run_script(self, self.home, "install.sh")

        self.assertFalse(self.old_root.exists())
        self.assertIn(f"removed the empty folder {self.old_root}", output)
        self.assertTrue((self.new_root / "studio" / "__main__.py").is_file())

    def test_uninstall_removes_the_program_under_both_names_and_names_both_settings_folders(self):
        run_script(self, self.home, "install.sh")
        self.put_old_program()
        (self.new_root / "archive.db").write_bytes(b"SQLite format 3\x00 new rolls")
        for name in ("lumenosity", "densilume"):
            put_file(self.home / ".config" / name / "settings.json", "{}\n")

        output = run_script(self, self.home, "uninstall.sh")

        for root in (self.new_root, self.old_root):
            for name in ("studio", ".studio.new", ".studio.old"):
                self.assertFalse(os.path.lexists(root / name), f"{root / name} was left behind")
            self.assertIn(f"      {root} (delete that directory manually", output)
        self.assertEqual(tree_bytes(self.old_root), self.ARCHIVE)
        self.assertEqual((self.new_root / "archive.db").read_bytes(), b"SQLite format 3\x00 new rolls")
        for name in ("lumenosity", "densilume"):
            folder = self.home / ".config" / name
            self.assertIn(f"user settings were left in place at {folder}", output)
            self.assertEqual((folder / "settings.json").read_text(), "{}\n")


def ruff_version():
    text = (REPO_ROOT / "scripts" / "install_ruff.sh").read_text(encoding="utf-8")
    return re.search(r'^RUFF_VERSION="([^"]+)"', text, re.MULTILINE).group(1)


@unittest.skipUnless(
    sys.platform.startswith("linux") and platform.machine() == "x86_64" and shutil.which("bash"),
    "install_ruff.sh pins Linux x86_64 only",
)
class RuffInstallerTests(unittest.TestCase):
    """scripts/install_ruff.sh installs to lumenosity-dev, and a pinned copy
    installed before the rename keeps working. A stand-in ruff and a curl
    that always fails stand in for the real ones: nothing is downloaded."""

    def setUp(self):
        self.home = make_home(self)
        self.version = ruff_version()
        self.stubs = self.home / "stubs"
        self.curl_log = self.home / "curl-called"
        put_file(self.stubs / "curl", f"#!/bin/sh\necho called >> '{self.curl_log}'\nexit 22\n", 0o755)

    def put_ruff(self, folder):
        ruff = folder / f"ruff-{self.version}" / "ruff"
        put_file(ruff, f"#!/bin/sh\necho 'ruff {self.version}'\n", 0o755)
        return ruff

    def run_installer(self):
        env = home_env(self.home)
        env["PATH"] = f"{self.stubs}{os.pathsep}{env.get('PATH', '')}"
        return subprocess.run(
            ["bash", str(REPO_ROOT / "scripts" / "install_ruff.sh")],
            env=env, cwd=str(self.home), capture_output=True, text=True, timeout=60,
        )

    def assertUsed(self, ruff, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        link = self.home / ".local" / "bin" / "ruff"
        self.assertEqual(os.readlink(link), str(ruff))
        self.assertIn(f"(-> {ruff})", result.stdout)
        self.assertFalse(self.curl_log.exists(), "install_ruff.sh tried to download")

    def test_a_pinned_ruff_in_the_new_folder_is_used(self):
        ruff = self.put_ruff(self.home / ".local" / "opt" / "lumenosity-dev")
        self.assertUsed(ruff, self.run_installer())

    def test_a_pinned_ruff_from_before_the_rename_is_used_as_it_is(self):
        old = self.home / ".local" / "opt" / "densilume-dev"
        ruff = self.put_ruff(old)
        before = tree_bytes(old)
        self.assertUsed(ruff, self.run_installer())
        self.assertEqual(tree_bytes(old), before)
        self.assertFalse((self.home / ".local" / "opt" / "lumenosity-dev").exists())


if __name__ == "__main__":
    unittest.main()
