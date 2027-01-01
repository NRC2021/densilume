"""Issue #196 — 16-bit greyscale files open with their real tones.

Pillow's ``convert("L")`` / ``convert("RGB")`` clip a 16-bit grey
(``I;16``) image at 255, so the app's own "16-gray" upconversion opened
white in the Edit pane, saved an all-white copy, and gave frame
detection a blank strip. ``studio.depth.narrow_to_8bit`` scales those
values by 1/257 instead, and every place that turns such a file into
8-bit pixels uses it.

Every test builds its 16-bit file with ``studio.depth.convert_depth``
(the app's own upconversion) and checks the source bytes are unchanged
afterwards. The deep-render test stubs the venv worker; the Edit pane
tests skip without a display. No scanner and no installed tool is ever
touched.

Issue: https://github.com/NRC2021/densilume/issues/196

Run from the repo root:

    python3 -m unittest tests.test_sixteen_bit_grey -v
"""

import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.3, "white": 240}


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-16bit-grey-", dir=_SCRATCH_BASE)).resolve()


def write_grey_source(path) -> Path:
    """An 8-bit "L" TIFF holding every tone 0..255 plus seeded noise."""
    rng = random.Random(196)
    image = Image.new("L", (64, 48))
    image.putdata([(i if i < 256 else rng.randrange(256)) for i in range(64 * 48)])
    image.save(path, format="TIFF")
    return Path(path)


def upconvert(source, target) -> Path:
    """The app's own "16-gray" upconversion of ``source``."""
    from studio import depth

    result = depth.convert_depth(str(source), str(target), "16-gray")
    assert result["success"], result
    with Image.open(target) as check:
        assert check.mode.startswith("I;16"), check.mode
    return Path(target)


def pixels(image):
    return list(image.tobytes())


class NarrowTo8BitTests(unittest.TestCase):
    """``studio.depth.narrow_to_8bit`` — the one shared helper."""

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_upconverted_file_comes_back_exactly(self):
        """An upconverted file narrows to the 8-bit source, not white."""
        from studio.depth import narrow_to_8bit

        source = write_grey_source(self.tmp / "grey.tiff")
        wide = upconvert(source, self.tmp / "grey16.tiff")
        with Image.open(source) as eight, Image.open(wide) as sixteen:
            narrowed = narrow_to_8bit(sixteen)
            self.assertEqual(narrowed.mode, "L")
            self.assertEqual(pixels(narrowed), pixels(eight))
            self.assertTrue(sixteen.mode.startswith("I;16"), "input mutated")

    def test_other_modes_pass_through_unchanged(self):
        """8-bit images come back as the same object."""
        from studio.depth import narrow_to_8bit

        for mode in ("L", "RGB", "RGBA", "1"):
            image = Image.new(mode, (2, 2))
            self.assertIs(narrow_to_8bit(image), image)

    def test_big_endian_and_32_bit_values_scale_and_clamp(self):
        """I;16B scales like I;16; "I" values outside 0..65535 clamp."""
        from studio.depth import narrow_to_8bit

        wide = Image.new("I", (5, 1))
        wide.putdata([-500, 0, 128 * 257, 65535, 70000])
        self.assertEqual(pixels(narrow_to_8bit(wide)), [0, 0, 128, 255, 255])

        big = Image.new("I", (3, 1))
        big.putdata([0, 100 * 257, 65535])
        big = big.convert("I;16B")
        self.assertEqual(big.mode, "I;16B")
        self.assertEqual(pixels(narrow_to_8bit(big)), [0, 100, 255])


class SixteenBitRenderTests(unittest.TestCase):
    """Save Edited Copy of a 16-bit grey file (``studio.edit_io``)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.source8 = write_grey_source(self.tmp / "grey.tiff")
        self.source16 = upconvert(self.source8, self.tmp / "grey16.tiff")
        self.before = self.source16.read_bytes()

    def tearDown(self):
        try:
            self.assertEqual(
                self.source16.read_bytes(), self.before, "16-bit source was modified"
            )
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def _assert_close(self, got, expected):
        self.assertEqual(len(got), len(expected))
        worst = max(abs(a - b) for a, b in zip(got, expected))
        self.assertLessEqual(worst, 1, f"differs by up to {worst} levels")

    def test_saved_copy_matches_the_8bit_source_with_the_same_levels(self):
        """Acceptance: the saved copy equals Levels on the 8-bit source (±1)."""
        from studio.edit_io import save_edit
        from studio.recipe import Recipe
        from studio.render import render

        recipe = Recipe(ops=[dict(LEVELS)])
        result = save_edit(str(self.source16), recipe)
        self.assertTrue(result["ok"], result["message"])
        with Image.open(self.source8) as eight:
            expected, _ = render(eight, recipe)
        with Image.open(result["render"]) as saved:
            self.assertEqual(saved.mode, "L")
            got = pixels(saved)
        self.assertNotEqual(set(got), {255}, "the saved copy is all white")
        self._assert_close(got, pixels(expected))

    def test_deep_grey_render_stages_the_real_tones(self):
        """A depth-16 render hands the worker the 8-bit tones, not white."""
        from studio import venv_worker
        from studio.recipe import Recipe
        from studio.render import render_file

        staged = {}

        def fake_request(command, **kwargs):
            with Image.open(kwargs["input"]) as image:
                staged["mode"] = image.mode
                staged["pixels"] = pixels(image)
            staged["luts"] = kwargs["luts"]
            return {"bits_per_sample": 16}

        recipe = Recipe(ops=[dict(LEVELS)])
        with mock.patch.object(venv_worker, "request", side_effect=fake_request):
            result = render_file(
                str(self.source16), recipe, str(self.tmp / "deep.tiff"), depth="16"
            )
        self.assertTrue(result["success"], result["error"])
        self.assertEqual(result["backend"], "venv")
        self.assertEqual(staged["mode"], "L")
        self.assertEqual(len(staged["luts"]), 1, "a grey source renders single-band")
        with Image.open(self.source8) as eight:
            self.assertEqual(staged["pixels"], pixels(eight))


class SixteenBitFrameDetectionTests(unittest.TestCase):
    """Frame detection on the app's own 16-gray output (#196 comment)."""

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_sixteen_gray_strip_finds_the_same_four_frames(self):
        """Acceptance: the 16-gray strip finds the 8-bit strip's 4 frames."""
        from studio.framedetect import detect_frames
        from tests.test_framedetect import build_v3_realistic_strip

        strip = build_v3_realistic_strip(self.tmp / "strip.tiff")
        wide = upconvert(strip, self.tmp / "strip16.tiff")
        before = wide.read_bytes()
        options = {"dpi": (400.0, 400.0)}

        expected = detect_frames(str(strip), options)
        got = detect_frames(str(wide), options)

        self.assertEqual(expected["count"], 4)
        self.assertIsNone(got["error"])
        self.assertEqual(got["count"], 4, got.get("note"))
        self.assertEqual(got["frames"], expected["frames"])
        self.assertEqual(wide.read_bytes(), before)


class SixteenBitEditPaneTests(unittest.TestCase):
    """Opening a 16-bit grey file in the Edit pane (skips without a display)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")

    def setUp(self):
        from studio.ui.edit_page import EditPage

        self.tmp = make_scratch_dir()
        self.source8 = write_grey_source(self.tmp / "grey.tiff")
        self.source16 = upconvert(self.source8, self.tmp / "grey16.tiff")
        self.before = self.source16.read_bytes()
        self.patches = [
            mock.patch(
                "studio.render.render_proxy", side_effect=lambda image, recipe: image
            ),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        # The pane's live render is still due when a test ends: let it
        # land while render_proxy is stubbed, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = EditPage(presets_dir=self.tmp / "presets")

    def tearDown(self):
        try:
            self.assertEqual(
                self.source16.read_bytes(), self.before, "16-bit source was modified"
            )
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def _open_synchronously(self, path):
        """``open_files`` with the base load run inline (no thread, no idle)."""
        import studio.ui.edit_page as edit_page

        class InlineThread:
            def __init__(self, target, daemon=None):
                self._target = target

            def start(self):
                self._target()

        def call_now(callback, *args):
            callback(*args)
            return 0

        with mock.patch.object(edit_page.threading, "Thread", InlineThread), \
                mock.patch.object(edit_page.GLib, "idle_add", side_effect=call_now):
            self.page.open_files([str(path)])
        return self.page._docs[str(path)]

    def test_sixteen_bit_grey_opens_with_its_real_tones(self):
        """Acceptance: the Edit pane shows the 8-bit source's tones (±1)."""
        doc = self._open_synchronously(self.source16)
        base = doc["base"]
        self.assertIsNotNone(base, "the file did not load")
        self.assertEqual(base.mode, "RGB")
        with Image.open(self.source8) as eight:
            expected = pixels(eight.convert("RGB"))
        got = pixels(base)
        self.assertNotEqual(set(got), {255}, "the preview is all white")
        worst = max(abs(a - b) for a, b in zip(got, expected))
        self.assertLessEqual(worst, 1)
        self.assertTrue(doc["single_band"], "a grey file renders single-band")

    def test_save_edited_copy_from_the_pane_is_not_white(self):
        """Acceptance: Save Edited Copy with Levels matches the 8-bit source (±1)."""
        from studio.recipe import Recipe
        from studio.render import render

        self._open_synchronously(self.source16)
        recipe = Recipe(ops=[dict(LEVELS)])
        self.page.commit_recipe(recipe)
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        with Image.open(self.source8) as eight:
            expected = pixels(render(eight, recipe)[0])
        with Image.open(result["render"]) as saved:
            got = pixels(saved)
        self.assertNotEqual(set(got), {255}, "the saved copy is all white")
        worst = max(abs(a - b) for a, b in zip(got, expected))
        self.assertLessEqual(worst, 1)


if __name__ == "__main__":
    unittest.main()
