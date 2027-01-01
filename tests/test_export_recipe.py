"""Issue #74 (PAR-04): export archives the recipe sidecar.

Headless and scanner-free: no GTK import, no converter tool runs.
Covers ``export_scan``'s sidecar handling:

- the sidecar beside the original is copied into the archive and the
  manifest's ``recipe`` entry records its schema, canonical recipe
  hash and file hash;
- the original scan and its sidecar stay byte-identical across an
  export (the standing "originals" requirement);
- an adjusted file's export finds the capture's sidecar;
- no sidecar records ``null``; an unreadable one is noted and NOT
  archived, and never fails the export.

Issue: https://github.com/NRC2021/densilume/issues/74

Run from the repo root:

    python3 -m unittest tests.test_export_recipe -v
"""

import hashlib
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
from studio.export import export_scan  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-export-recipe-", dir=_SCRATCH_BASE)).resolve()


class ExportRecipeTests(unittest.TestCase):
    """export_scan with recipe sidecars (issue #74)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan = self.tmp / "scan.tiff"
        Image.new("RGB", (8, 8), (120, 130, 140)).save(self.scan, format="TIFF")
        self.out = self.tmp / "archive"
        self.recipe = recipes.exposure_to_recipe(
            {"levels": (10, 1.2, 240)}, source=recipes.source_from_file(self.scan)
        )

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def save_sidecar(self):
        """The scan's sidecar, as a scan with adjustments would write it."""
        return recipes.save_sidecar(self.recipe, self.scan)

    def run_export(self, original=None):
        """export_scan for ``original`` (default: the scan); result + manifest."""
        result = export_scan(
            original_path=str(original or self.scan), output_dir=str(self.out)
        )
        manifest = None
        if result["manifest_path"]:
            manifest = json.loads(Path(result["manifest_path"]).read_text())
        return result, manifest

    def test_sidecar_archived_and_manifest_records_hash(self):
        self.save_sidecar()
        result, manifest = self.run_export()
        self.assertTrue(result["success"], result["errors"])
        archived = self.out / "scan.tiff.lumenosity.json"
        self.assertTrue(archived.is_file())
        self.assertEqual(manifest["recipe"]["sha256"], recipes.recipe_hash(self.recipe))
        self.assertEqual(manifest["recipe"]["schema"], "lumenosity.recipe/1")
        self.assertEqual(manifest["recipe"]["status"], "archived")
        self.assertEqual(
            manifest["recipe"]["file_sha256"],
            hashlib.sha256(archived.read_bytes()).hexdigest(),
        )
        self.assertEqual(result["recipe_path"], str(archived))

    def test_original_and_sidecar_byte_identical_after_export(self):
        sidecar = self.save_sidecar()
        scan_before = self.scan.read_bytes()
        sidecar_before = sidecar.read_bytes()
        result, _manifest = self.run_export()
        self.assertTrue(result["success"], result["errors"])
        self.assertEqual(self.scan.read_bytes(), scan_before)
        self.assertEqual(sidecar.read_bytes(), sidecar_before)

    def test_adjusted_original_finds_capture_sidecar(self):
        self.save_sidecar()
        adjusted = self.tmp / "scan_adjusted.tiff"
        shutil.copy2(self.scan, adjusted)
        result, manifest = self.run_export(original=adjusted)
        self.assertTrue(result["success"], result["errors"])
        self.assertEqual(manifest["recipe"]["status"], "archived")
        self.assertTrue((self.out / "scan.tiff.lumenosity.json").is_file())

    def test_no_sidecar_records_null(self):
        result, manifest = self.run_export()
        self.assertTrue(result["success"], result["errors"])
        self.assertIsNone(manifest["recipe"])
        self.assertIsNone(result["recipe_path"])
        self.assertEqual(list(self.out.glob("*.json")), [self.out / "export_manifest.json"])

    def test_corrupt_sidecar_noted_not_archived(self):
        sidecar = recipes.sidecar_path(self.scan)
        sidecar.write_text("{bad", encoding="utf-8")
        before = sidecar.read_bytes()
        result, manifest = self.run_export()
        self.assertTrue(result["success"], result["errors"])
        self.assertEqual(manifest["recipe"]["status"], "unreadable")
        self.assertEqual(list(self.out.glob("*.json")), [self.out / "export_manifest.json"])
        self.assertEqual(sidecar.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
