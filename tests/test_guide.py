"""The guided workflow UI — ``studio/ui/guide.py`` (issue #104, PAR-54).

GUI tests (skipped without a display, like
``tests/test_edit_page.py``). ``render_proxy`` is stubbed so no test
waits on rendering, and every test builds its own source TIFF and
asserts its bytes are unchanged afterwards — originals are never
modified. Settings go to a throwaway file, never the real user
settings. No scanner and no installed converter is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/104

Run from the repo root:

    python3 -m unittest tests.test_guide -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

from studio.guide_steps import STEPS  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

# The documented UI strings, pinned here so the wording cannot drift
# away from docs/USER_MANUAL.md without failing.
GUIDE_LABEL = "Guide"
BACK_LABEL = "Back"
SKIP_LABEL = "Skip"
NEXT_LABEL = "Next"
DISMISS_LABEL = "Don't show the guide again"
NO_TOOL_TEXT = "This step's tools aren't available yet — press Skip"


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-guide-", dir=_SCRATCH_BASE)).resolve()


class GuideTests(unittest.TestCase):
    """The guided workflow over one Edit page (skips without a display)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def setUp(self):
        from PIL import Image

        from studio.settings import Settings
        from studio.ui import guide as guide_module
        from studio.ui.edit_page import EditPage

        self.guide_module = guide_module
        self.tmp = make_scratch_dir()
        self.preset_dir = self.tmp / "presets"
        self.settings_path = self.tmp / "settings.json"
        self.settings = Settings(path=self.settings_path)
        self.src = self.tmp / "a.tiff"
        Image.new("RGB", (64, 48), (120, 90, 60)).save(self.src)
        self.bytes_before = {self.src: self.src.read_bytes()}
        patcher = mock.patch(
            "studio.render.render_proxy", side_effect=lambda image, recipe: image
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        # Opening a file loads it on a worker thread: let that land here,
        # never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.page = EditPage(settings=self.settings, presets_dir=self.preset_dir)
        self.guide = guide_module.attach_to_edit_page(self.page)

    def tearDown(self):
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    # --- the acceptance test: stepping changes nothing --------------------

    def test_stepping_every_step_never_changes_the_recipe(self):
        """Every step leaves the recipe and settings alone; no commit ever."""
        with mock.patch.object(self.page, "commit_recipe") as commit:
            self.page.open_files([str(self.src)])
            recipe_before = self.page.get_current_recipe().to_dict()
            settings_before = dict(self.settings.as_dict())
            for step in STEPS:
                self.assertEqual(self.guide._title_label.get_text(), step.title)
                self.assertEqual(self.guide._body_label.get_text(), step.body)
                self.guide._next_button.emit("clicked")
        self.assertEqual(self.page.get_current_recipe().to_dict(), recipe_before)
        self.assertEqual(self.settings.as_dict(), settings_before)
        commit.assert_not_called()

    # --- navigation ------------------------------------------------------

    def test_skip_works_and_advances(self):
        """Skip moves on to the next step and records the step it left."""
        self.page.open_files([str(self.src)])
        self.assertEqual(self.guide._title_label.get_text(), STEPS[0].title)
        self.guide._skip_button.emit("clicked")
        self.assertEqual(self.guide._title_label.get_text(), STEPS[1].title)
        self.assertEqual(self.guide._state.skipped, [STEPS[0]])

    # --- focus and the fallback line -------------------------------------

    def test_step_without_a_tool_shows_the_fallback_and_never_focuses(self):
        """A tool-less step shows the fallback line and calls no focus_tool."""
        with mock.patch.object(self.page, "focus_tool") as focus:
            self.page.open_files([str(self.src)])
            self.assertEqual(self.guide._title_label.get_text(), STEPS[0].title)
            self.assertTrue(self.guide._fallback_label.get_visible())
            self.assertEqual(self.guide._fallback_label.get_text(), NO_TOOL_TEXT)
            self.assertFalse(focus.called)
            self.guide._next_button.emit("clicked")
            self.assertEqual(self.guide._title_label.get_text(), STEPS[1].title)
            self.assertFalse(self.guide._fallback_label.get_visible())
            self.guide._next_button.emit("clicked")
            # The negative step has a tool since issue #88.
            self.assertEqual(self.guide._title_label.get_text(), STEPS[2].title)
            self.assertFalse(self.guide._fallback_label.get_visible())
            # The last step (Output) still has none: the fallback returns.
            for _ in range(len(STEPS) - 3):
                self.guide._next_button.emit("clicked")
            self.assertEqual(self.guide._title_label.get_text(), STEPS[-1].title)
            self.assertEqual(STEPS[-1].op_ids, ())
            self.assertTrue(self.guide._fallback_label.get_visible())
        self.assertEqual(
            [call.args[0] for call in focus.call_args_list][:2],
            ["defect_repair", "invert"],
        )

    def test_each_step_focuses_its_first_tool(self):
        """focus_tool gets each step's FIRST op that has a panel tool."""
        # The colour step has real tools since issue #82, local contrast
        # since issue #85, the negative step since issue #88.
        expected = [
            "defect_repair", "invert", "neutral", "levels", "color_balance",
            "adaptive_contrast", "grain", "sharpen",
        ]
        with mock.patch.object(self.page, "focus_tool") as focus:
            self.page.open_files([str(self.src)])
            for _step in STEPS:
                self.guide._next_button.emit("clicked")
        self.assertEqual([call.args[0] for call in focus.call_args_list], expected)

    # --- dismissal -------------------------------------------------------

    def test_dismissal_persists_across_an_edit_page_rebuild(self):
        """The check persists guide_dismissed; a rebuilt page stays quiet."""
        from studio.settings import Settings
        from studio.ui.edit_page import EditPage

        self.page.open_files([str(self.src)])
        self.assertTrue(self.guide._bar.get_visible())
        self.guide._dismiss_check.set_active(True)
        self.assertFalse(self.guide._bar.get_visible())
        self.assertTrue(self.settings.get("guide_dismissed"))

        settings2 = Settings(path=self.settings_path)
        page2 = EditPage(settings=settings2, presets_dir=self.preset_dir)
        guide2 = self.guide_module.attach_to_edit_page(page2)
        self.assertIsNot(guide2, self.guide)
        page2.open_files([str(self.src)])
        self.assertFalse(guide2._toggle.get_active())
        self.assertFalse(guide2._bar.get_visible())
        self.assertTrue(guide2._dismiss_check.get_active())

    # --- labels (docs/USER_MANUAL.md quotes these verbatim) --------------

    def test_labels_match_the_documented_strings(self):
        """The toggle, the buttons and the check carry their exact text."""
        self.page.open_files([str(self.src)])
        self.assertEqual(self.guide._toggle.get_label(), GUIDE_LABEL)
        self.assertEqual(self.guide._back_button.get_label(), BACK_LABEL)
        self.assertEqual(self.guide._skip_button.get_label(), SKIP_LABEL)
        self.assertEqual(self.guide._next_button.get_label(), NEXT_LABEL)
        self.assertEqual(self.guide._dismiss_check.get_label(), DISMISS_LABEL)
        self.assertEqual(self.guide._fallback_label.get_text(), NO_TOOL_TEXT)


if __name__ == "__main__":
    unittest.main()
