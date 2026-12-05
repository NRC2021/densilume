"""Issue #75 (seam) — AdjustmentPanel passthrough ops and tool focus.

``studio/ui/adjust_panel.py`` keeps a registered op that has no panel
tool instead of refusing it (the seam the ``retouch`` op of issue #96
needs), hands it back untouched from ``get_recipe``, and can put the
keyboard focus on one tool's rows. GUI tests (skipped without a
display, like ``tests/test_edit_page.py``). No scanner and no
installed converter is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_adjust_panel_seams -v
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}

#: The registered op no panel tool owns, slotted before "levels" so a
#: round trip can only come out unchanged if get_recipe sorts.
FAKE_OP_ID = "fake_op"


def fake_op():
    """A fresh recipe entry for the fake op (nested data included)."""
    return {"op": FAKE_OP_ID, "v": 1, "strokes": [{"x": 1, "y": 2}], "radius": 3}


def fake_op_module():
    """A minimal studio.ops module: id, version, verbatim validate."""
    return SimpleNamespace(
        ID=FAKE_OP_ID,
        VERSION=1,
        validate=lambda params: dict(params),
    )


class AdjustmentPanelSeamsTests(unittest.TestCase):
    """Passthrough ops, tool focus and the unchanged unknown-op error."""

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
        from studio import ops
        from studio.recipe import Recipe
        from studio.ui.adjust_panel import AdjustmentPanel

        self.ops = ops
        self.Recipe = Recipe
        self.panel = AdjustmentPanel()
        self.changes = []
        self.panel.connect("changed", lambda panel: self.changes.append(1))

    def _patches(self):
        """REGISTRY + CANONICAL_ORDER with the fake op slotted before levels."""
        order = list(self.ops.CANONICAL_ORDER)
        order.insert(order.index("levels"), FAKE_OP_ID)
        return (
            mock.patch.dict(self.ops.REGISTRY, {FAKE_OP_ID: fake_op_module()}),
            mock.patch.object(self.ops, "CANONICAL_ORDER", tuple(order)),
        )

    def test_registered_op_without_tool_round_trips(self):
        registry_patch, order_patch = self._patches()
        with registry_patch, order_patch:
            recipe = self.Recipe(ops=[fake_op(), dict(LEVELS)])
            self.panel.set_recipe(recipe)
            rebuilt = self.panel.get_recipe()
        self.assertEqual(rebuilt.to_dict()["ops"], recipe.to_dict()["ops"])
        # The tool's op is built first inside get_recipe; only a sort
        # into CANONICAL_ORDER can put the passthrough op back in front.
        self.assertEqual(
            [op["op"] for op in rebuilt.to_dict()["ops"]], [FAKE_OP_ID, "levels"]
        )
        self.assertEqual(self.changes, [])

    def test_passthrough_ops_are_deep_copies(self):
        registry_patch, order_patch = self._patches()
        with registry_patch, order_patch:
            self.panel.set_recipe(self.Recipe(ops=[fake_op()]))
            first = self.panel.passthrough_ops()
            self.assertEqual(first, [fake_op()])
            first[0]["strokes"][0]["x"] = 99
            self.assertEqual(self.panel.passthrough_ops(), [fake_op()])

    def test_unknown_op_still_raises(self):
        mystery = SimpleNamespace(
            ops=[{"op": "mystery", "v": 1}], source=None, output=None
        )
        with self.assertRaises(ValueError):
            self.panel.set_recipe(mystery)
        self.assertEqual(self.panel.get_recipe().ops, [])
        self.assertEqual(self.changes, [])

    def test_has_tool(self):
        self.assertTrue(self.panel.has_tool("levels"))
        # "curves" gained a panel tool with issue #78; retouch is the
        # registered op that stays without one (the passthrough seam).
        self.assertFalse(self.panel.has_tool("retouch"))
        self.assertFalse(self.panel.has_tool(FAKE_OP_ID))

    def test_focus_tool(self):
        self.assertTrue(self.panel.focus_tool("levels"))
        for row in self.panel.tools["levels"].rows:
            self.assertTrue(row.has_css_class("guide-focus"))
        self.assertTrue(self.panel.focus_tool("sharpen"))
        for row in self.panel.tools["levels"].rows:
            self.assertFalse(row.has_css_class("guide-focus"))
        for row in self.panel.tools["sharpen"].rows:
            self.assertTrue(row.has_css_class("guide-focus"))
        self.assertFalse(self.panel.focus_tool("retouch"))
        for row in self.panel.tools["sharpen"].rows:
            self.assertTrue(row.has_css_class("guide-focus"))


if __name__ == "__main__":
    unittest.main()
