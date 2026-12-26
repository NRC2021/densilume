"""The Edit pane never shows another file's picture (issue #203).

Selecting a file clears the picture area and cancels any adjusted
preview still being made for the previous file, until the new file's
picture is ready; a file that fails to load (a truncated TIFF) leaves
the area empty. The real loader thread and live-preview controller run
and the GLib main context is iterated until they land; ``render_proxy``
is stubbed so no test waits on rendering. GUI tests skip without a
display. Originals are never modified, and no scanner or installed
converter is touched.

Issue: https://github.com/NRC2021/densilume/issues/203

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_edit_page_failed_load -v
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk

    GTK_AVAILABLE = bool(Gtk.init_check())
    if GTK_AVAILABLE:
        Gtk.Window()  # canary: some setups pass init_check but fail here
except Exception:  # pragma: no cover - env dependent
    GTK_AVAILABLE = False


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-edit-failed-load-", dir=_SCRATCH_BASE)
    ).resolve()


@unittest.skipUnless(GTK_AVAILABLE, "GTK4/libadwaita with a display required")
class FailedLoadShowsNoOtherPictureTests(unittest.TestCase):
    """Issue #203: the canvas only ever shows the selected file."""

    def setUp(self):
        from PIL import Image

        from studio.recipe import Recipe
        from studio.ui.edit_page import EditPage

        self.Recipe = Recipe
        self.tmp = make_scratch_dir()
        self.good = self.tmp / "a.tiff"
        self.good2 = self.tmp / "c.tiff"
        self.bad = self.tmp / "b.tiff"
        Image.new("RGB", (64, 48), (120, 90, 60)).save(self.good)
        Image.new("RGB", (40, 30), (10, 20, 30)).save(self.good2)
        # A truncated TIFF: the header opens, the pixel data does not.
        big = self.tmp / "big.tiff"
        Image.effect_noise((400, 300), 64).convert("RGB").save(big)
        data = big.read_bytes()
        self.bad.write_bytes(data[: len(data) // 3])
        big.unlink()
        self.bytes_before = {
            path: path.read_bytes() for path in (self.good, self.good2, self.bad)
        }
        self.patches = [
            mock.patch(
                "studio.render.render_proxy", side_effect=lambda image, recipe: image
            ),
        ]
        for patch in self.patches:
            patch.start()
        self.page = EditPage(presets_dir=self.tmp / "presets")
        self.canvas = self.page.canvas

    def tearDown(self):
        # Let any worker result still queued land while the stub is active.
        self._spin(lambda: False, timeout=0.2)
        for patch in self.patches:
            patch.stop()
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def _spin(self, done, timeout=5.0):
        """Iterate the main context until ``done()`` or the timeout."""
        context = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if done():
                return True
            if not context.iteration(False):
                time.sleep(0.005)
        return done()

    def _open_good_with_overlay(self):
        """Open A, wait for its picture, then for its adjusted overlay."""
        self.assertEqual(self.page.open_files([str(self.good)]), 1)
        self.assertTrue(
            self._spin(lambda: self.page.get_current_base() is not None),
            "the good file never loaded",
        )
        self.assertTrue(self.page.commit_recipe(self.Recipe(ops=[LEVELS])))
        self.assertTrue(
            self._spin(lambda: self.canvas.get_overlay() is not None),
            "the good file's adjusted preview never arrived",
        )
        self.assertEqual(self.canvas.get_preview_px_size(), (64, 48))
        self.assertIsNotNone(self.canvas._texture)

    def _assert_canvas_empty(self):
        self.assertIsNone(self.canvas._texture, "a picture is still shown")
        self.assertIsNone(self.canvas.get_preview_px_size())
        self.assertIsNone(self.canvas.get_overlay(), "an adjusted overlay is shown")

    def test_truncated_file_after_good_file_shows_no_picture(self):
        """Open A (good), select B (truncated): no picture and no overlay from A."""
        self._open_good_with_overlay()

        self.assertEqual(self.page.open_files([str(self.bad)]), 1)
        self.assertEqual(self.page.get_current_path(), str(self.bad))
        # While B loads, nothing of A is on the canvas.
        self._assert_canvas_empty()

        self.assertTrue(
            self._spin(lambda: any("Could not open" in t for t in harness.banner_texts(self.page))),
            "the failed load was never reported",
        )
        self._assert_canvas_empty()
        self.assertIsNone(self.page.get_current_base())
        # Nothing of A arrives later either.
        self._spin(lambda: False, timeout=0.3)
        self._assert_canvas_empty()

    def test_selecting_a_file_cancels_the_previous_files_render(self):
        """An adjusted preview still being made for A never lands on B."""
        self._open_good_with_overlay()
        renders = []
        self.page._live._start_worker = renders.append  # hold A's render
        self.page.commit_recipe(self.Recipe(ops=[dict(LEVELS, black=30)]))
        self.assertTrue(self._spin(lambda: bool(renders)), "A's render never started")

        self.page.open_files([str(self.bad)])
        renders.pop()()  # A's render finishes only now, after the switch
        self._spin(lambda: any("Could not open" in t for t in harness.banner_texts(self.page)))
        self._spin(lambda: False, timeout=0.3)
        self._assert_canvas_empty()

    def test_good_file_after_failed_file_shows_normally(self):
        """Selecting a good file after the failed one shows that file."""
        self._open_good_with_overlay()
        self.page.open_files([str(self.bad)])
        self.assertTrue(
            self._spin(lambda: any("Could not open" in t for t in harness.banner_texts(self.page)))
        )

        self.assertEqual(self.page.open_files([str(self.good2)]), 1)
        self.assertTrue(
            self._spin(lambda: self.page.get_current_base() is not None),
            "the second good file never loaded",
        )
        self.assertEqual(self.canvas.get_preview_px_size(), (40, 30))
        self.assertIsNotNone(self.canvas._texture)

        # Back to A: its picture and adjusted preview come straight back.
        self.page._select_path(str(self.good))
        self.assertEqual(self.canvas.get_preview_px_size(), (64, 48))
        self.assertTrue(self._spin(lambda: self.canvas.get_overlay() is not None))


if __name__ == "__main__":
    unittest.main()
