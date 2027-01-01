"""Issue #56 — the shared stylesheet stays valid and complete.

Two layers (mirrors tests/test_settings.py):

1. ``StyleSheetFileTests`` — headless checks that never import GTK:
   ``studio/ui/style.css`` exists, is non-empty, has balanced braces
   and defines every class the UI polish pass relies on.

2. ``CssProviderTests`` — loads the file with a real ``Gtk.CssProvider``
   and asserts GTK reports zero parsing errors. Skips politely where
   PyGObject is missing (e.g. under the filmscan venv).

Issue: https://github.com/NRC2021/densilume/issues/56

Run from the repo root:

    python3 -m unittest tests.test_style -v
"""

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

STYLE_CSS = REPO_ROOT / "studio" / "ui" / "style.css"

#: Classes the pages add in code — the stylesheet must define them all.
REQUIRED_CLASSES = (
    ".page-title",
    ".page-title-icon",
    ".card",
    ".tool-button",
    ".active-tool",
    ".preview-canvas",
    ".preview-toolbar",
    ".preview-sidebar",
    ".status-bar",
    ".main-status-bar",
    ".workspace-switcher-bottom",
    ".levels-card",
    ".compare-card-selected",
    ".loading-scrim",
    ".loading-card",
    ".loading-message",
    ".loading-message-failed",
)


class StyleSheetFileTests(unittest.TestCase):
    """The stylesheet on disk: present, well-formed, complete."""

    def setUp(self):
        self.text = STYLE_CSS.read_text(encoding="utf-8")

    def test_file_exists_and_is_non_empty(self):
        self.assertTrue(STYLE_CSS.is_file())
        self.assertTrue(self.text.strip(), "style.css must not be empty")

    def test_braces_are_balanced(self):
        self.assertEqual(
            self.text.count("{"), self.text.count("}"), "unbalanced braces"
        )

    def test_every_class_used_by_the_ui_is_defined(self):
        for name in REQUIRED_CLASSES:
            self.assertIn(name, self.text, f"style.css missing {name}")

    def test_header_typography_is_defined(self):
        """.page-title carries the shared header look."""
        block = self.text.split(".page-title {", 1)
        self.assertEqual(len(block), 2, ".page-title rule missing")
        self.assertIn("font-size", block[1])
        self.assertIn("font-weight", block[1])


class CssProviderTests(unittest.TestCase):
    """GTK parses the stylesheet with zero errors (needs PyGObject)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK unavailable: {exc}")
        cls.Gtk = Gtk

    def test_provider_loads_without_parsing_errors(self):
        errors = []
        provider = self.Gtk.CssProvider()
        provider.connect(
            "parsing-error",
            lambda _p, _section, error: errors.append(str(error)),
        )
        data = STYLE_CSS.read_bytes()
        try:
            provider.load_from_string(data.decode("utf-8"))
        except AttributeError:  # GTK < 4.12
            provider.load_from_data(data)
        self.assertEqual(errors, [], f"style.css parse errors: {errors}")


if __name__ == "__main__":
    unittest.main()
