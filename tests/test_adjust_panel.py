"""Issue #73 (PAR-03) — the reusable AdjustmentPanel.

Drives the panel's controls directly and asserts the ``changed``
signal, the recipe round trip and the honest-label rules. The scanner
is never involved (a hard project constraint — no test may ever touch
the real V550), and the ``_DisplayTestCase`` canary skips cleanly when
no display is available.

Run from the repo root:

    python3 -m unittest tests.test_adjust_panel -v
"""

import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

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
    from studio import filmprofiles
    from studio import recipe as recipe_module
    from studio.ops import CANONICAL_ORDER
    from studio.ui.adjust_panel import AdjustmentPanel
    from studio.ui.tools.heal_tool import HEAL_PROXY_NOTE


def default_exposure(**overrides):
    """An exposure dict exactly as PreviewCanvas.make_exposure builds it."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
    }
    exposure.update(overrides)
    return exposure


def full_exposure():
    """The all-six-on exposure from Block A's round-trip matrix."""
    return default_exposure(
        heal=True,
        heal_sensitivity=62.5,
        wb_gains=(1.15, 0.95, 0.9),
        profile=filmprofiles.PROFILES[0]["id"] if GTK_AVAILABLE else None,
        levels=(10, 2.0, 200),
        grain=3,
        sharpen=2.5,
    )


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for widget-building test classes."""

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
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AdjustmentPanelTests(_DisplayTestCase):
    """The panel's recipe I/O, signals and honest labels."""

    def setUp(self):
        self.panel = AdjustmentPanel()
        self.changes = []
        self.panel.connect("changed", lambda panel: self.changes.append(1))

    # --- recipe I/O -------------------------------------------------------

    def test_set_recipe_round_trips_every_op(self):
        built = recipe_module.exposure_to_recipe(full_exposure())
        self.panel.set_recipe(built)
        self.assertEqual(
            self.panel.get_recipe().to_dict()["ops"], built.to_dict()["ops"]
        )

    def test_set_recipe_emits_nothing(self):
        self.panel.set_recipe(recipe_module.Recipe())
        self.panel.set_recipe(recipe_module.exposure_to_recipe(full_exposure()))
        self.assertEqual(self.changes, [])

    def test_set_recipe_raises_for_an_op_with_no_tool(self):
        # A future registry op without a panel tool must be refused
        # before any widget is touched (plan §2.6).
        with self.assertRaises(ValueError):
            self.panel.set_recipe(
                SimpleNamespace(ops=[{"op": "mystery", "v": 1}], source=None, output=None)
            )
        self.assertEqual(self.changes, [])

    def test_partial_film_look_strength_round_trips(self):
        """#202: a look loaded at strength 0.5 comes back at 0.5.

        The tool has no strength control: it keeps what it was given
        when another control moves. A look the user picks is at full
        strength (option B, River 2026-12-21).
        """
        tool = self.panel.tools["film_look"]
        look = {
            "op": "film_look",
            "v": 1,
            "profile": filmprofiles.PROFILES[0]["id"],
            "strength": 0.5,
        }
        self.panel.set_recipe(recipe_module.Recipe(ops=[look]))
        self.assertEqual(self.panel.get_recipe().ops, [look])
        self.panel.tools["sharpen"].row.set_value(2.5)
        self.assertIn(look, self.panel.get_recipe().ops)
        tool.dropdown.set_selected(2)
        self.assertEqual(tool.get_op()["strength"], 1.0)

        self.panel.set_recipe(recipe_module.Recipe())
        tool.dropdown.set_selected(1)
        self.assertEqual(tool.get_op()["strength"], 1.0)

    def test_look_chosen_after_none_is_at_full_strength(self):
        """#202: None, then a look, in one session gives full strength.

        A look picked while the dropdown shows None starts at full
        strength, and so does every other look the user picks (option B).
        """
        tool = self.panel.tools["film_look"]
        look = {
            "op": "film_look",
            "v": 1,
            "profile": filmprofiles.PROFILES[0]["id"],
            "strength": 0.5,
        }
        self.panel.set_recipe(recipe_module.Recipe(ops=[look]))
        tool.dropdown.set_selected(0)
        self.assertIsNone(tool.get_op())
        tool.dropdown.set_selected(2)
        self.assertEqual(tool.get_op()["strength"], 1.0)
        tool.dropdown.set_selected(3)
        self.assertEqual(tool.get_op()["strength"], 1.0)
        # Loading a partial look again restores its strength ...
        self.panel.set_recipe(recipe_module.Recipe(ops=[look]))
        self.assertEqual(tool.get_op()["strength"], 0.5)
        # ... and picking another look from it starts at full strength.
        tool.dropdown.set_selected(3)
        self.assertEqual(tool.get_op()["strength"], 1.0)

    def test_switching_from_a_partial_look_gives_full_strength(self):
        """#202 option B (River, 2026-12-21): no hidden carried-over strength.

        Portra at 0.5, then UltraMax picked straight from it: UltraMax is
        at full strength, and picking Portra again is at full strength
        too. Only loading a recipe sets a partial strength.
        """
        tool = self.panel.tools["film_look"]
        look = {
            "op": "film_look",
            "v": 1,
            "profile": filmprofiles.PROFILES[0]["id"],
            "strength": 0.5,
        }
        self.panel.set_recipe(recipe_module.Recipe(ops=[look]))
        self.changes.clear()
        tool.dropdown.set_selected(4)
        self.assertEqual(
            tool.get_op(),
            {"op": "film_look", "v": 1,
             "profile": tool.profile_ids[4], "strength": 1.0},
        )
        tool.dropdown.set_selected(1)
        self.assertEqual(tool.get_op()["strength"], 1.0)
        self.assertTrue(self.changes)

    def test_identity_controls_leave_no_ops(self):
        self.assertEqual(self.panel.get_recipe().ops, [])
        # ... and turning every control of a full recipe back off
        # leaves no ops either.
        self.panel.set_recipe(recipe_module.exposure_to_recipe(full_exposure()))
        tools = self.panel.tools
        tools["sharpen"].row.set_value(0)
        tools["grain"].row.set_value(0)
        tools["film_look"].dropdown.set_selected(0)
        tools["defect_repair"].switch.set_active(False)
        tools["levels"].histogram.set_levels(0, 1.0, 255)
        tools["neutral"].reset()
        self.assertEqual(self.panel.get_recipe().ops, [])

    def test_ops_come_out_in_canonical_order(self):
        # Drive the controls in DISPLAY order (levels first, white
        # balance last); get_recipe must re-sort into CANONICAL_ORDER.
        tools = self.panel.tools
        histogram = tools["levels"].histogram
        histogram.set_levels(10, 2.0, 200)
        histogram.on_levels_changed(10, 2.0, 200)
        tools["film_look"].dropdown.set_selected(1)
        tools["sharpen"].row.set_value(2.5)
        tools["grain"].row.set_value(3)
        tools["defect_repair"].switch.set_active(True)
        tools["neutral"].set_gains([1.1, 1.0, 0.9])

        op_ids = [op["op"] for op in self.panel.get_recipe().ops]
        self.assertEqual(
            op_ids,
            ["defect_repair", "neutral", "film_look", "levels", "grain", "sharpen"],
        )
        self.assertEqual(
            op_ids, [op_id for op_id in CANONICAL_ORDER if op_id in set(op_ids)]
        )

    # --- signals ----------------------------------------------------------

    def test_each_control_emits_exactly_one_change(self):
        tools = self.panel.tools
        self.panel.set_recipe(recipe_module.exposure_to_recipe(default_exposure()))
        self.assertEqual(self.changes, [])

        tools["sharpen"].row.set_value(2.5)
        self.assertEqual(len(self.changes), 1)
        # A new edit in this panel sharpens brightness only (issue #98).
        self.assertIn(
            {"op": "sharpen", "v": 1, "amount": 2.5, "mode": "luminance"},
            self.panel.get_recipe().ops,
        )

        tools["grain"].row.set_value(3)
        self.assertEqual(len(self.changes), 2)
        self.assertIn(
            {"op": "grain", "v": 1, "strength": 3}, self.panel.get_recipe().ops
        )

        tools["film_look"].dropdown.set_selected(1)
        self.assertEqual(len(self.changes), 3)
        self.assertIn(
            {
                "op": "film_look",
                "v": 1,
                "profile": tools["film_look"].profile_ids[1],
                "strength": 1.0,
            },
            self.panel.get_recipe().ops,
        )

        tools["defect_repair"].switch.set_active(True)
        self.assertEqual(len(self.changes), 4)
        self.assertIn(
            {"op": "defect_repair", "v": 1, "sensitivity": 50},
            self.panel.get_recipe().ops,
        )

        tools["defect_repair"].sensitivity_row.set_value(70)
        self.assertEqual(len(self.changes), 5)
        self.assertIn(
            {"op": "defect_repair", "v": 1, "sensitivity": 70},
            self.panel.get_recipe().ops,
        )

        # A marker drag updates the widget's levels first, then fires
        # the hook — that is the widget's real drag path.
        histogram = tools["levels"].histogram
        histogram.set_levels(10, 2.0, 200)
        histogram.on_levels_changed(10, 2.0, 200)
        self.assertEqual(len(self.changes), 6)
        self.assertIn(
            {"op": "levels", "v": 1, "black": 10, "mid": 2.0, "white": 200},
            self.panel.get_recipe().ops,
        )

        tools["neutral"].set_gains([1.1, 1.0, 0.9])
        self.assertEqual(len(self.changes), 7)
        self.assertIn(
            {"op": "neutral", "v": 1, "gains": [1.1, 1.0, 0.9]},
            self.panel.get_recipe().ops,
        )

    def test_set_source_image_does_not_emit(self):
        before = len(self.changes)
        self.panel.set_source_image(Image.new("RGB", (8, 8), (120, 130, 140)))
        self.panel.set_source_image(None)
        self.assertEqual(len(self.changes), before)

    # --- stateful tools ---------------------------------------------------

    def test_heal_note_shows_only_when_heal_is_on(self):
        note = self.panel.tools["defect_repair"].note_label
        self.assertFalse(note.get_visible())
        self.panel.set_recipe(
            recipe_module.exposure_to_recipe(default_exposure(heal=True))
        )
        self.assertTrue(note.get_visible())
        self.assertEqual(note.get_text(), HEAL_PROXY_NOTE)
        self.panel.tools["defect_repair"].switch.set_active(False)
        self.assertFalse(note.get_visible())

    def test_neutral_reset_clears_and_calls_on_reset(self):
        calls = []
        self.panel.tools["neutral"].on_reset = lambda: calls.append("reset")
        self.panel.set_recipe(
            recipe_module.exposure_to_recipe(
                default_exposure(wb_gains=(1.2, 1.0, 0.8))
            )
        )
        self.assertTrue(
            any(op["op"] == "neutral" for op in self.panel.get_recipe().ops)
        )
        self.panel.tools["neutral"].reset_button.emit("clicked")
        self.assertEqual(calls, ["reset"])
        self.assertFalse(
            any(op["op"] == "neutral" for op in self.panel.get_recipe().ops)
        )

    # --- honesty ----------------------------------------------------------

    def test_no_trademarks_or_hardware_claims(self):
        banned = ("NegaFix", "SRDx", "iSRD", "GANE", "AACO", "Digital ICE")
        files = [REPO_ROOT / "studio" / "ui" / "adjust_panel.py"]
        files += sorted((REPO_ROOT / "studio" / "ui" / "tools").glob("*.py"))
        for path in files:
            text = path.read_text(encoding="utf-8")
            for word in banned:
                self.assertNotIn(word, text, f"{path.name} mentions {word}")
            self.assertIsNone(
                re.search(r"\bAI\b", text), f"{path.name} claims AI"
            )


if __name__ == "__main__":
    unittest.main()
