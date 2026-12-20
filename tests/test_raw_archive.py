"""Issue #112 (PAR-64): raw archive — the ACCEPTANCE tests.

Headless and scanner-free: no GTK import, no converter tool runs.
These are the acceptance tests for issue #112's raw-archive core
(``studio/raw_archive.py``): archive an untouched capture plus its
settings, verify it, open it, and prove that neither the archive nor
the original is ever written to (decision D9) — with the
"byte-identical re-render" criterion checked as a pixel fingerprint
over mode, size and raw 8-bit pixel bytes (decision D8).

``RenderReopenTests`` covers issue #194: a re-edit render's sidecar
names the archived capture, so the render reopens as itself.

Issue: https://github.com/NRC2021/densilume/issues/112
Issue: https://github.com/NRC2021/densilume/issues/194

Run from the repo root:

    python3 -m unittest tests.test_raw_archive -v
"""

import json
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

from studio import recipe as recipes  # noqa: E402
from studio.export import MANIFEST_NAME  # noqa: E402
from studio.raw_archive import (  # noqa: E402
    NO_SETTINGS_NOTE,
    OPENED_NOTE,
    export_raw_archive,
    open_archive,
    render_fingerprint,
    verify_archive,
)
from studio.render import render_file  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-raw-archive-", dir=_SCRATCH_BASE)).resolve()


def snapshot_tree(root: Path) -> dict:
    """``{relative path: file bytes}`` for every file under ``root``."""
    return {
        file_path.relative_to(root).as_posix(): file_path.read_bytes()
        for file_path in sorted(root.rglob("*"))
        if file_path.is_file()
    }


def recipe_with_source(recipe, path):
    """``recipe`` with a fresh source block for ``path`` (the D9 render)."""
    return recipes.Recipe(
        ops=list(recipe.ops),
        source=recipes.source_from_file(path),
        output=recipe.output,
        app=recipe.app,
    )


class RawArchiveAcceptanceTests(unittest.TestCase):
    """The acceptance tests for issue #112's raw archive."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan = self.tmp / "scan.tiff"
        pixels = Image.new("RGB", (16, 12))
        for y in range(12):
            for x in range(16):
                pixels.putpixel((x, y), (x * 12, y * 16, (x + y) * 6))
        pixels.save(self.scan, format="TIFF")
        self.out = self.tmp / "archive"
        self.recipe = recipes.exposure_to_recipe(
            {"levels": (10, 1.2, 240), "sharpen": 0.25},
            source=recipes.source_from_file(self.scan),
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def save_sidecar(self):
        """The scan's settings sidecar, as an adjusted capture writes it."""
        return recipes.save_sidecar(self.recipe, self.scan)

    def archive(self):
        return export_raw_archive(str(self.scan), str(self.out))

    def render_outside(self, capture, recipe):
        """The decision D9 re-edit: render beside the archive, never in it."""
        renders = self.tmp / "archive_renders"
        render_path = renders / "scan_edited.tiff"
        result = render_file(capture, recipe, str(render_path))
        self.assertTrue(result["success"], result.get("error"))
        saved = recipe_with_source(recipe, render_path)
        recipes.save_sidecar(saved, render_path)
        return render_path

    # -- acceptance: archive, verify, fingerprint (D8) ------------------

    def test_acceptance_archive_verifies_and_fingerprint_matches_manifest(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        self.assertEqual(manifest["mode"], "raw-archive")
        self.assertEqual(manifest["options"], {"mode": "raw-archive"})
        self.assertEqual(
            set(manifest["checksums"]), {"scan.tiff", "scan.tiff.densilume.json"}
        )
        self.assertNotIn(MANIFEST_NAME, manifest["checksums"])
        self.assertEqual(
            set(manifest["render_fingerprint"]),
            {"sha256", "mode", "size", "steps"},
        )

        verified = verify_archive(str(self.out))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertEqual(Path(verified["capture"]), self.out / "scan.tiff")

        # Decision D8: the "byte-identical re-render" criterion is the
        # pixel fingerprint — the same for the original and for the
        # byte-identical archived copy.
        self.assertEqual(
            manifest["render_fingerprint"],
            render_fingerprint(self.scan, self.recipe),
        )
        self.assertEqual(
            manifest["render_fingerprint"],
            render_fingerprint(self.out / "scan.tiff", self.recipe),
        )

    def test_acceptance_one_flipped_byte_fails_verification_with_clear_error(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture = self.out / "scan.tiff"
        data = bytearray(capture.read_bytes())
        data[len(data) // 2] ^= 0x01
        capture.write_bytes(bytes(data))

        verified = verify_archive(str(self.out))
        self.assertFalse(verified["ok"])
        self.assertEqual(len(verified["errors"]), 1, verified["errors"])
        error = verified["errors"][0]
        self.assertIn("Checksum mismatch", error)
        self.assertIn("scan.tiff", error)
        self.assertIn("expected", error)
        self.assertIn("got", error)

    def test_acceptance_open_archive_rejects_a_tampered_archive(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture = self.out / "scan.tiff"
        data = bytearray(capture.read_bytes())
        data[len(data) // 2] ^= 0x01
        capture.write_bytes(bytes(data))
        with self.assertRaises(ValueError) as caught:
            open_archive(str(self.out))
        self.assertIn("Checksum mismatch", str(caught.exception))

    # -- acceptance: the archive is never written to (D9) ---------------

    def test_acceptance_open_and_render_leave_the_archive_untouched(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        before = snapshot_tree(self.out)

        capture, recipe, _note = open_archive(str(self.out))
        self.render_outside(capture, recipe)

        self.assertEqual(snapshot_tree(self.out), before)
        self.assertFalse((self.out / "scan_edited.tiff").exists())

    def test_acceptance_archiving_never_writes_into_an_existing_archive(self):
        self.save_sidecar()
        first = self.archive()
        self.assertTrue(first["ok"], first["message"])
        before = snapshot_tree(self.out)

        second = self.archive()
        self.assertFalse(second["ok"])
        self.assertTrue(second["errors"])
        self.assertTrue(second["message"])
        self.assertEqual(snapshot_tree(self.out), before)
        verified = verify_archive(str(self.out))
        self.assertTrue(verified["ok"], verified["errors"])

    # -- acceptance: originals are never modified -----------------------

    def test_acceptance_original_source_stays_byte_identical(self):
        sidecar = self.save_sidecar()
        scan_before = self.scan.read_bytes()
        sidecar_before = sidecar.read_bytes()

        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture, recipe, _note = open_archive(str(self.out))
        self.render_outside(capture, recipe)

        self.assertEqual(self.scan.read_bytes(), scan_before)
        self.assertEqual(sidecar.read_bytes(), sidecar_before)

    def test_acceptance_archived_settings_keep_the_original_recipe_hash(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        manifest = json.loads((self.out / MANIFEST_NAME).read_text())
        # The hidden coupling: the archived settings are a byte copy, so
        # the recipe's source path is never rewritten to the archive and
        # the recorded hash stays the original recipe hash.
        self.assertEqual(
            manifest["recipe"]["sha256"], recipes.recipe_hash(self.recipe)
        )
        archived = json.loads(
            (self.out / "scan.tiff.densilume.json").read_text()
        )
        self.assertEqual(archived["source"]["path"], str(self.scan))
        self.assertEqual(
            self.out.joinpath("scan.tiff.densilume.json").read_bytes(),
            self.tmp.joinpath("scan.tiff.densilume.json").read_bytes(),
        )

    # -- acceptance: failures are reported, never raised ----------------

    def test_acceptance_unwritable_output_returns_ok_false_not_an_exception(self):
        self.save_sidecar()
        blocker = self.tmp / "not-a-directory"
        blocker.write_text("x", encoding="utf-8")
        result = export_raw_archive(str(self.scan), str(blocker))
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])
        self.assertTrue(result["message"])
        self.assertIsNone(result["manifest_path"])
        self.assertIsNone(result["render_fingerprint"])

        missing = export_raw_archive(str(self.tmp / "missing.tiff"), str(self.out))
        self.assertFalse(missing["ok"])
        self.assertTrue(missing["errors"])

        empty = export_raw_archive(str(self.scan), "")
        self.assertFalse(empty["ok"])
        self.assertTrue(empty["errors"])

    # -- acceptance: the open_archive contract for the UI block ---------

    def test_acceptance_open_archive_returns_capture_recipe_and_note(self):
        self.save_sidecar()
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        capture, recipe, note = open_archive(str(self.out))
        self.assertEqual(Path(capture), self.out / "scan.tiff")
        self.assertIsInstance(recipe, recipes.Recipe)
        self.assertEqual(
            recipes.recipe_hash(recipe), recipes.recipe_hash(self.recipe)
        )
        self.assertEqual(note, OPENED_NOTE)
        # The folder and its manifest open the same archive.
        verified = verify_archive(str(self.out / MANIFEST_NAME))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertIsNotNone(verified["recipe"])

    def test_acceptance_archive_without_settings_still_opens(self):
        result = self.archive()
        self.assertTrue(result["ok"], result["message"])
        self.assertIsNone(result["recipe_path"])
        verified = verify_archive(str(self.out))
        self.assertTrue(verified["ok"], verified["errors"])
        self.assertIsNone(verified["recipe"])
        capture, recipe, note = open_archive(str(self.out))
        self.assertEqual(Path(capture), self.out / "scan.tiff")
        self.assertEqual(list(recipe.ops), [])
        self.assertEqual(note, NO_SETTINGS_NOTE)


class _StubEditPage:
    """The two hooks ``attach_to_edit_page`` uses; no GTK."""

    def __init__(self):
        self.openers = []
        self.toasts = []

    def register_opener(self, opener, _patterns, _label):
        self.openers.append(opener)

    def _toast(self, message):
        self.toasts.append(message)


class RenderReopenTests(unittest.TestCase):
    """Issue #194: a saved re-edit reopens from ``_renders/`` as itself.

    Headless: the Edit pane's archive opener and save hook run against a
    stub page, with the real ``render_file``. Run from the repo root:

        python3 -m unittest tests.test_raw_archive.RenderReopenTests -v
    """

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan = self.tmp / "scan.tiff"
        Image.linear_gradient("L").resize((32, 32)).convert("RGB").save(self.scan)
        self.archive = self.tmp / "roll_01"
        result = export_raw_archive(str(self.scan), str(self.archive))
        self.assertTrue(result["ok"], result["message"])
        self.archive_bytes = snapshot_tree(self.archive)

    def tearDown(self):
        self.assertEqual(
            snapshot_tree(self.archive), self.archive_bytes, "the archive was written to"
        )
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_render_reopens_empty_and_its_sidecar_names_the_capture(self):
        """Saved render: empty recipe on reopen; sidecar source = the capture."""
        from studio import edit_io
        from studio.raw_archive import attach_to_edit_page

        page = _StubEditPage()
        attach_to_edit_page(page)
        target = page.openers[0](str(self.archive))
        capture = self.archive / "scan.tiff"
        self.assertEqual(target.image_path, str(capture))
        levels = {"op": "levels", "v": 1, "black": 40, "mid": 1.0, "white": 200}
        saved = edit_io.save_target(target, recipes.Recipe(ops=[levels]))
        self.assertTrue(saved["ok"], saved["message"])
        render = Path(saved["render"])
        self.assertEqual(render, self.tmp / "roll_01_renders" / "scan_edited.tiff")

        sidecar = recipes.load(saved["sidecar"])
        self.assertEqual(sidecar.source, recipes.source_from_file(str(capture)))
        self.assertEqual(sidecar.ops, [levels])

        reopened, note = edit_io.open_for_edit(render)
        self.assertIsNone(note)
        self.assertEqual(reopened.ops, [])
        self.assertEqual(Path(reopened.source["path"]), render)
        # The archive still verifies and opens as before.
        self.assertTrue(verify_archive(str(self.archive))["ok"])
        self.assertEqual(open_archive(str(self.archive))[0], str(capture))


if __name__ == "__main__":
    unittest.main()
