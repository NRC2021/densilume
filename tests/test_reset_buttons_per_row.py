"""Issue #380 — every number field has one ``Reset to default`` button.

Selective colour's ``Hue shift``, ``Saturation`` and ``Lightness`` rows
edit whichever range ``Colour range`` shows, so each of them is the
numeric control of all eight ranges' param, and ``Custom hue`` of both
custom centres. Expert mode added a reset button once per (param, row)
pair, which left those rows with 8, 8, 8 and 2 identical buttons.

Acceptance: every row in a fully built Adjustments panel (Expert mode)
holds at most one ``Reset to default`` button — a plain panel, the Edit
pane's and the Preview window's. Buttons are counted the way the bug
hunt's ``count_resets.py`` does: walk each row of every tool and count
the ``Gtk.Button``s with that tooltip. What the one button does is
unchanged: it resets the range ``Colour range`` shows, and ``Custom
hue`` goes back to the shown custom range's own centre (30° / 210°).

GUI tests skip without a display; nothing touches the scanner or an
installed converter.

Issue: https://github.com/NRC2021/densilume/issues/380

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_reset_buttons_per_row -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    from gi.repository import Gtk

    from studio.settings import Settings
    from studio.ui import preview_window as preview_window_module
    from studio.ui.adjust_panel import AdjustmentPanel
    from studio.ui.edit_page import EditPage
    from studio.ui.tools._common import CONTROL_RESET_TOOLTIP

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def _walk(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


def _resets(row):
    """The ``Reset to default`` buttons inside ``row`` (shown or not)."""
    return [
        widget
        for widget in _walk(row)
        if isinstance(widget, Gtk.Button)
        and widget.get_tooltip_text() == CONTROL_RESET_TOOLTIP
    ]


def _title(row):
    return row.get_title() if hasattr(row, "get_title") else type(row).__name__


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class OneResetPerRowTests(unittest.TestCase):
    """No row in the Adjustments panel holds two ``Reset to default`` buttons."""

    @classmethod
    def setUpClass(cls):
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI tests: {exc}")

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.settings = Settings(path=self.tmp / "settings.json")

    def assert_one_reset_per_row(self, panel):
        panel.set_mode("expert", persist=False)
        crowded = {}
        found = 0
        registered = 0
        for op_id, tool in panel.tools.items():
            registered += len(tool.control_reset_buttons)
            for row in tool.rows:
                count = len(_resets(row))
                found += count
                if count > 1:
                    crowded[f"{op_id}: {_title(row)}"] = count
        self.assertEqual(crowded, {}, "rows with more than one reset button")
        # Not a vacuous pass: every field's reset was seen, and no row
        # carries a reset button the tool does not know about.
        self.assertGreater(registered, 0)
        self.assertEqual(found, registered)

    def test_a_plain_panel_has_one_reset_per_row(self):
        self.assert_one_reset_per_row(AdjustmentPanel(settings=self.settings))

    def test_the_edit_pane_panel_has_one_reset_per_row(self):
        page = EditPage(settings=self.settings, presets_dir=self.tmp / "presets")
        self.addCleanup(page._live.cancel)
        self.assert_one_reset_per_row(page._panel)

    def test_the_preview_window_panel_has_one_reset_per_row(self):
        from tests.test_preview_seam import stub_scanner_probes

        stub_scanner_probes(self)
        window = preview_window_module.PreviewWindow(settings=self.settings)
        self.addCleanup(window.destroy)
        self.addCleanup(window._live.cancel)
        self.assert_one_reset_per_row(window._adjust_panel)

    def test_selective_colour_resets_still_act_on_the_shown_range(self):
        """The one button per row resets only the range ``Colour range``
        shows, with one change; ``Custom hue`` goes back to that custom
        range's own centre.
        """
        panel = AdjustmentPanel(settings=self.settings)
        panel.set_mode("expert", persist=False)
        changes = []
        panel.connect("changed", lambda _panel: changes.append(1))
        tool = panel.tools["selective_color"]
        start = {
            "red_hue": 10.0,
            "blue_hue": -12.0,
            "blue_saturation": 0.4,
            "blue_lightness": -0.3,
            "custom1_center": 50.0,
            "custom2_center": 100.0,
        }
        cases = (
            (tool.hue_row, "blue_hue", 0.0),
            (tool.saturation_row, "blue_saturation", 0.0),
            (tool.lightness_row, "blue_lightness", 0.0),
            (tool.center_row, "custom1_center", 30.0),
            (tool.center_row, "custom2_center", 210.0),
        )
        for row, param, default in cases:
            with self.subTest(row=row.get_title(), param=param):
                buttons = _resets(row)
                self.assertEqual(len(buttons), 1)
                self.assertIs(buttons[0], tool.control_reset_buttons[row])
                tool.load_params(start)
                tool.show_param(param)
                changes.clear()
                buttons[0].emit("clicked")
                self.assertEqual(changes, [1])
                op = tool.get_op()
                self.assertEqual(op[param], default)
                self.assertEqual(op["red_hue"], 10.0)    # other ranges untouched
                expected = dict(start, **{param: default})
                for key, value in expected.items():
                    self.assertEqual(op[key], value, key)


if __name__ == "__main__":
    unittest.main()
