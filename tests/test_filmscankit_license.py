"""Issue #7 — FilmScanKit license resolution.

Verifies that the local FilmScanKit project carries a canonical GPL-3.0
LICENSE, records its copyright holders, documents the bundled LaMa ONNX
model as Apache-2.0, and that this repo's compliance document reflects
the resolution.

Issue: https://github.com/NRC2021/pickle-negatives/issues/7
Plan: docs/plans/issue-7-filmscankit-license.md

Run from the repo root:

    python3 -m unittest discover -s tests -v

or directly:

    python3 tests/test_filmscankit_license.py

Uses only the standard library (no pytest, no pip — project constraint).
"""

import hashlib
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FILMSCANKIT_DIR = Path.home() / "Applications" / "FilmScanKit"
COMPLIANCE_DOC = REPO_ROOT / "docs" / "LEGAL_COMPLIANCE.md"

# md5 of the canonical, unmodified GNU GPL-3.0 text — byte-identical to
# this repo's LICENSE (see docs/LEGAL_COMPLIANCE.md, "Our license").
CANONICAL_GPL3_MD5 = "1ebbd3e34237af26da5dc08a4e440464"


@unittest.skipUnless(
    FILMSCANKIT_DIR.is_dir(),
    "FilmScanKit project is not present on this machine; "
    "issue #7 verified the license on the development host",
)
class FilmScanKitLicenseTests(unittest.TestCase):
    """GitHub issue #7: resolve the FilmScanKit license."""

    def test_license_file_is_canonical_gpl3(self):
        """A canonical GPL-3.0 LICENSE exists (issue #7, criterion 1)."""
        license_path = FILMSCANKIT_DIR / "LICENSE"
        self.assertTrue(
            license_path.is_file(), f"missing license file: {license_path}"
        )
        md5 = hashlib.md5(license_path.read_bytes()).hexdigest()
        self.assertEqual(
            md5,
            CANONICAL_GPL3_MD5,
            "LICENSE is not the canonical GPL-3.0 text",
        )

    def test_copyright_holders_recorded(self):
        """The approved copyright holders (Luz and River) are recorded."""
        for name in ("THIRD_PARTY.md", "README.md"):
            doc = (FILMSCANKIT_DIR / name).read_text()
            self.assertIn(
                "Luz and River",
                doc,
                f"{name} does not name the copyright holders",
            )

    def test_lama_model_notice(self):
        """The bundled LaMa ONNX model is marked Apache-2.0 with sources."""
        third_party = (FILMSCANKIT_DIR / "THIRD_PARTY.md").read_text()
        self.assertIn("inpainting_lama.onnx", third_party)
        self.assertIn("Apache", third_party)
        self.assertIn(
            "https://huggingface.co/opencv/inpainting_lama", third_party
        )
        self.assertIn("https://github.com/advimman/lama", third_party)

    def test_readme_license_section(self):
        """FilmScanKit's README links LICENSE and THIRD_PARTY.md."""
        readme = (FILMSCANKIT_DIR / "README.md").read_text()
        self.assertIn("## License", readme)
        self.assertIn("THIRD_PARTY.md", readme)

    def test_compliance_doc_updated(self):
        """docs/LEGAL_COMPLIANCE.md reflects the resolution (criterion 2)."""
        doc = COMPLIANCE_DOC.read_text()
        # The old "unlicensed / action required" wording must be gone.
        self.assertNotIn("**No license file**", doc)
        self.assertNotIn("Action required before public release", doc)
        self.assertNotIn("⚠️", doc)
        # The FilmScanKit table row now states both licenses.
        rows = [
            line
            for line in doc.splitlines()
            if line.startswith("| **FilmScanKit**")
        ]
        self.assertEqual(len(rows), 1, "expected one FilmScanKit table row")
        self.assertIn("GPL-3.0", rows[0])
        self.assertIn("Apache-2.0", rows[0])
        # The resolution is recorded with holders and issue reference.
        self.assertIn("Resolved 2026-11-29", doc)
        self.assertIn("Luz and River", doc)
        self.assertIn("THIRD_PARTY.md", doc)


if __name__ == "__main__":
    unittest.main()
