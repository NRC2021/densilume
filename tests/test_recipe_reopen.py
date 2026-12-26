"""Issue #74 (PAR-04): reopening a capture restores its saved settings.

Display-gated (the ``GTK_AVAILABLE`` skip pattern from
``tests/test_preview_window.py``); adapter discovery is stubbed so no
installed converter tool is ever touched. Covers the Convert pane's
``Saved settings`` row — the "Open With" and Library double-click
paths both route through ``ConvertPage.set_input_path``:

- a sidecar beside the input shows its recipe summary in the row;
- a missing sidecar reads "None saved — defaults" with no toast;
- an unreadable sidecar toasts and falls back, and never crashes;
- an adjusted file finds the capture's sidecar;
- the input file's bytes are never changed.

Issue: https://github.com/NRC2021/densilume/issues/74

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_recipe_reopen -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import recipe as recipe_module  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-recipe-reopen-", dir=_SCRATCH_BASE)).resolve()


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Graphene", "1.0")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ConvertReopenTests(unittest.TestCase):
    """The Convert pane's Saved settings row (issue #74)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        import studio.ui.convert_page as convert_module
        from studio.settings import Settings
        from studio.ui.convert_page import ConvertPage

        # Stub adapter discovery: window construction touches no
        # installed converter tool (the standing rules).
        patcher = mock.patch.object(convert_module, "get_all_adapters", lambda: [])
        patcher.start()
        self.addCleanup(patcher.stop)
        notify_patcher = mock.patch("studio.ui.kit.show_toast")  # issue #255
        self.notify = notify_patcher.start()
        self.addCleanup(notify_patcher.stop)
        self.page = ConvertPage(settings=Settings(path=self.tmp / "settings.json"))

    def tearDown(self):
        self.page = None
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_tiff(self, name="scan.tiff"):
        """An 8x8 RGB TIFF in the scratch folder; returns its Path."""
        path = self.tmp / name
        Image.new("RGB", (8, 8), (10, 20, 30)).save(path, format="TIFF")
        return path

    def save_levels_sidecar(self, target):
        recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"levels": (10, 1.2, 240)}), target
        )

    def test_open_with_sidecar_shows_settings(self):
        tiff = self.make_tiff()
        self.save_levels_sidecar(tiff)
        self.page.set_input_path(str(tiff))
        subtitle = self.page._recipe_row.get_subtitle()
        self.assertTrue(subtitle.startswith("levels (recipe "), subtitle)

    def test_open_without_sidecar_says_none(self):
        tiff = self.make_tiff()
        self.page.set_input_path(str(tiff))
        self.assertEqual(self.page._recipe_row.get_subtitle(), "None saved — defaults")
        self.notify.assert_not_called()

    def test_open_corrupt_sidecar_toasts_and_never_crashes(self):
        tiff = self.make_tiff()
        recipe_module.sidecar_path(tiff).write_text("{bad", encoding="utf-8")
        self.page.set_input_path(str(tiff))
        self.assertEqual(self.page._recipe_row.get_subtitle(), "Unreadable — defaults")
        self.notify.assert_called_once()
        self.assertIn(
            "could not be read — using defaults", self.notify.call_args[0][1]
        )

    def test_open_adjusted_file_finds_capture_sidecar(self):
        scan = self.make_tiff("scan.tiff")
        self.save_levels_sidecar(scan)
        adjusted = self.tmp / "scan_adjusted.tiff"
        shutil.copy2(scan, adjusted)
        self.page.set_input_path(str(adjusted))
        subtitle = self.page._recipe_row.get_subtitle()
        self.assertTrue(subtitle.startswith("levels (recipe "), subtitle)

    def test_input_file_untouched(self):
        tiff = self.make_tiff()
        self.save_levels_sidecar(tiff)
        before = tiff.read_bytes()
        self.page.set_input_path(str(tiff))
        self.assertEqual(tiff.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
