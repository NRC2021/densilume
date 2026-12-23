"""Issue #296: number fields never change a loaded value when they lose focus.

A spin box shows its value rounded to its digits, and GTK writes the
rounded number back whenever the box loses focus or Enter is pressed,
even when nobody touched it. A settings file holding 1.237 (Levels
midtone) or -0.333 (Selective colour saturation) was quietly rewritten
to 1.24 or -0.33, and an undo step appeared for an edit that was never
made. These tests load a fractional value into each Adjustments tool,
move the real keyboard focus into the box and away again, and check the
value, the recipe and the number of changes. Typing a new value must
still store it, rounded to the digits the box shows.

GUI classes use the display canary and skip without a display. Focus is
moved the way GTK delivers it: the box takes focus, then focus moves to
another widget. If a display delivers no focus event to the box at all,
the helper calls ``update()``, the call GTK's own focus-out and Enter
handlers make.

Issue: https://github.com/NRC2021/densilume/issues/296

Run from the repo root:

    python3 -m unittest tests.test_number_fields_exact -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _gtk_available():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    from gi.repository import GLib, Gtk

    from studio.ops import invert, to_grey
    from studio.ui.tools.adaptive_contrast_panel import AdaptiveContrastTool
    from studio.ui.tools.curves_panel import CurvesTool
    from studio.ui.tools.heal_tool import HealTool
    from studio.ui.tools.invert_panel import InvertTool
    from studio.ui.tools.levels_tool import LevelsTool
    from studio.ui.tools.noise_reduction_tool import NoiseReductionTool
    from studio.ui.tools.saturation_panel import SaturationTool
    from studio.ui.tools.selective_color_panel import RANGE_LABELS, SelectiveColorTool
    from studio.ui.tools.sharpen_tool import SharpenTool
    from studio.ui.tools.to_grey_panel import ToGreyTool


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for the widget tests."""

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
            raise unittest.SkipTest(f"no usable display for GUI tests: {exc}")


def _pump():
    context = GLib.MainContext.default()
    for _ in range(500):
        if not context.iteration(False):
            break


class _FocusBase(_DisplayTestCase):
    """Moves real keyboard focus into a number field and away again."""

    def setUp(self):
        self.changes = []

    def _in_window(self, widget, body):
        """Run ``body(away)`` with ``widget`` in a presented window.

        ``widget`` may already sit inside its tool's own containers, so
        the outermost of them goes into the window.
        """
        top = widget
        while top.get_parent() is not None:
            top = top.get_parent()
        holder = top
        if isinstance(top, Gtk.ListBoxRow):       # a row needs its list box
            holder = Gtk.ListBox()
            holder.append(top)
        away = Gtk.Button(label="elsewhere")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(holder)
        box.append(away)
        window = Gtk.Window()
        window.set_child(box)
        window.present()
        _pump()
        try:
            return body(window, away)
        finally:
            if holder is not top:
                holder.remove(top)
            box.remove(holder)
            window.destroy()
            _pump()

    def focus_out(self, spin, text=None):
        """Focus ``spin`` (optionally typing ``text`` into it), then leave it."""
        left = []
        watcher = Gtk.EventControllerFocus()      # before the window is shown
        watcher.connect("leave", lambda *_: left.append(1))
        spin.add_controller(watcher)

        def body(window, away):
            spin.grab_focus()
            _pump()
            if text is not None:
                spin.set_text(text)
            away.grab_focus()
            _pump()
            if not left:
                # No focus event reached the box (a display with no
                # focus handling): make the call GTK's own focus-out
                # handler makes.
                spin.update()

        try:
            self._in_window(spin, body)
        finally:
            spin.remove_controller(watcher)

    def assert_kept_on_focus_out(self, spin, get_value, expected):
        """Focus-out leaves the value and adds no change."""
        self.changes.clear()
        self.focus_out(spin)
        self.assertEqual(self.changes, [], "focus-out emitted a change")
        self.assertEqual(get_value(), expected)
        # A second visit changes nothing either.
        self.focus_out(spin)
        self.assertEqual(self.changes, [])
        self.assertEqual(get_value(), expected)

    def notified_values(self, spin, change):
        """The values ``spin`` announces (``notify::value``) while ``change()`` runs.

        One user change must announce once: a handler that writes its
        own box back makes GTK announce twice (Luz's rule from the
        PR #155 review: never correct a spin button inside its own
        handler).
        """
        seen = []
        handler = spin.connect(
            "notify::value", lambda widget, _pspec: seen.append(widget.get_value())
        )
        try:
            change()
        finally:
            spin.disconnect(handler)
        return seen


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LevelsFocusTests(_FocusBase):
    def setUp(self):
        super().setUp()
        self.tool = LevelsTool(lambda: self.changes.append(1))

    def mid(self):
        return self.tool.get_op()["mid"]

    def test_a_loaded_midtone_survives_focus_out(self):
        self.tool.set_params({"black": 0, "mid": 1.237, "white": 255})
        self.assert_kept_on_focus_out(self.tool.mid_row, self.mid, 1.237)

    def test_a_loaded_midtone_survives_another_row_losing_focus(self):
        self.tool.set_params({"black": 5, "mid": 1.237, "white": 255})
        self.focus_out(self.tool.mid_row)
        self.changes.clear()
        self.tool.black_row.set_value(9)                  # a real edit
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["black"], 9)
        self.assertEqual(self.mid(), 1.237)

    def test_a_loaded_channel_midtone_survives_focus_out(self):
        self.tool.set_params(
            {"black": 0, "mid": 1.0, "white": 255, "r": [0, 1.237, 255]}
        )
        self.tool.channel_dropdown.set_selected(1)        # R
        self.assert_kept_on_focus_out(
            self.tool.channel_rows["red"]["mid"],
            lambda: self.tool.get_op()["r"][1],
            1.237,
        )

    def test_typing_a_new_midtone_still_stores_it_rounded(self):
        self.tool.set_params({"black": 0, "mid": 1.237, "white": 255})
        self.focus_out(self.tool.mid_row, text="1.5")
        self.assertEqual(self.mid(), 1.5)
        self.assertGreaterEqual(len(self.changes), 1)
        self.focus_out(self.tool.mid_row, text="1.2349")
        self.focus_out(self.tool.mid_row)                 # the next focus-out
        self.assertEqual(self.mid(), 1.23)

    def test_typing_the_value_a_row_shows_stores_it(self):
        """Edit away, then type the number the loaded value used to show."""
        self.tool.set_params({"black": 0, "mid": 1.237, "white": 255})
        self.focus_out(self.tool.mid_row, text="2")
        self.assertEqual(self.mid(), 2.0)
        self.focus_out(self.tool.mid_row, text="1.24")
        self.assertEqual(self.mid(), 1.24)

    def test_an_arrow_step_from_a_loaded_midtone_announces_once(self):
        """The box that changed is never written back from its own handler."""
        self.tool.set_params({"black": 0, "mid": 1.237, "white": 255})
        self.changes.clear()
        row = self.tool.mid_row
        seen = self.notified_values(
            row, lambda: row.set_value(row.get_value() + 0.01)   # one Up arrow
        )
        self.assertEqual(len(seen), 1, f"notify::value fired {seen}")
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.mid(), 1.25)
        # GTK's write-back of the shown "1.25" is not another edit.
        self.assert_kept_on_focus_out(row, self.mid, 1.25)

    def test_a_typed_midtone_announces_once(self):
        self.tool.set_params({"black": 0, "mid": 1.237, "white": 255})
        self.changes.clear()
        row = self.tool.mid_row
        seen = self.notified_values(row, lambda: row.set_value(1.2349))
        self.assertEqual(len(seen), 1, f"notify::value fired {seen}")
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.mid(), 1.23)

    def test_a_typed_channel_midtone_announces_once(self):
        self.tool.set_params(
            {"black": 0, "mid": 1.0, "white": 255, "r": [0, 1.237, 255]}
        )
        self.tool.channel_dropdown.set_selected(1)        # R
        self.changes.clear()
        row = self.tool.channel_rows["red"]["mid"]
        seen = self.notified_values(row, lambda: row.set_value(1.2349))
        self.assertEqual(len(seen), 1, f"notify::value fired {seen}")
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["r"][1], 1.23)
        self.assert_kept_on_focus_out(
            row, lambda: self.tool.get_op()["r"][1], 1.23
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SelectiveColorFocusTests(_FocusBase):
    def setUp(self):
        super().setUp()
        self.tool = SelectiveColorTool(lambda: self.changes.append(1))

    def test_each_loaded_row_survives_focus_out(self):
        self.tool.set_params(
            {
                "red_saturation": -0.333,
                "red_lightness": 0.2575,
                "red_hue": 12.4,
                "width": 77.5,
            }
        )
        self.assertEqual(self.tool.selected_range(), "red")
        for key, row in (
            ("red_saturation", self.tool.saturation_row),
            ("red_lightness", self.tool.lightness_row),
            ("red_hue", self.tool.hue_row),
            ("width", self.tool.width_row),
        ):
            with self.subTest(row=key):
                self.assert_kept_on_focus_out(
                    row, lambda key=key: self.tool.get_op()[key], {
                        "red_saturation": -0.333,
                        "red_lightness": 0.2575,
                        "red_hue": 12.4,
                        "width": 77.5,
                    }[key],
                )

    def test_a_loaded_custom_hue_survives_focus_out(self):
        self.tool.set_params({"custom1_center": 200.4, "custom1_saturation": 0.2})
        self.tool.range_row.set_selected(len(RANGE_LABELS) - 2)    # Custom 1
        self.assertEqual(self.tool.selected_range(), "custom1")
        self.assert_kept_on_focus_out(
            self.tool.center_row,
            lambda: self.tool.get_op()["custom1_center"],
            200.4,
        )

    def test_typing_a_new_saturation_still_stores_it(self):
        self.tool.set_params({"red_saturation": -0.333})
        self.focus_out(self.tool.saturation_row, text="40")
        self.assertEqual(self.tool.get_op()["red_saturation"], 0.4)
        self.focus_out(self.tool.saturation_row, text="12.6")
        self.focus_out(self.tool.saturation_row)
        self.assertEqual(self.tool.get_op()["red_saturation"], 0.13)

    def test_a_loaded_value_survives_another_row_changing(self):
        self.tool.set_params({"red_saturation": -0.333, "red_lightness": 0.2575})
        self.focus_out(self.tool.saturation_row)
        self.changes.clear()
        self.tool.lightness_row.set_value(30)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["red_saturation"], -0.333)
        self.assertEqual(self.tool.get_op()["red_lightness"], 0.3)

    def test_an_arrow_step_from_a_loaded_width_announces_once(self):
        """The width box is never written back from its own handler."""
        self.tool.set_params({"red_saturation": 0.2, "width": 62.5})
        self.changes.clear()
        row = self.tool.width_row
        seen = self.notified_values(
            row, lambda: row.set_value(row.get_value() + 5)       # one Up arrow
        )
        self.assertEqual(len(seen), 1, f"notify::value fired {seen}")
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["width"], 68.0)
        # GTK's write-back of the shown "68" is not another edit.
        self.assert_kept_on_focus_out(
            row, lambda: self.tool.get_op()["width"], 68.0
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ToGreyFocusTests(_FocusBase):
    def setUp(self):
        super().setUp()
        self.tool = ToGreyTool(lambda: self.changes.append(1))
        self.name = to_grey.RANGES[0]

    def weight(self):
        return self.tool.get_op()[self.name]

    def test_a_loaded_weight_survives_focus_out(self):
        self.tool.set_params({self.name: 0.255})
        self.assert_kept_on_focus_out(
            self.tool.range_rows[self.name], self.weight, 0.255
        )

    def test_a_loaded_weight_survives_another_weight_changing(self):
        other = to_grey.RANGES[1]
        self.tool.set_params({self.name: 0.255})
        self.focus_out(self.tool.range_rows[self.name])
        self.changes.clear()
        self.tool.range_rows[other].set_value(20)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.weight(), 0.255)

    def test_typing_a_new_weight_still_stores_it(self):
        self.tool.set_params({self.name: 0.255})
        self.focus_out(self.tool.range_rows[self.name], text="40")
        self.assertEqual(self.weight(), 0.4)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AdaptiveContrastFocusTests(_FocusBase):
    def setUp(self):
        super().setUp()
        self.tool = AdaptiveContrastTool(lambda: self.changes.append(1))

    def test_each_loaded_row_survives_focus_out(self):
        loaded = {
            "shadow_lift": 0.237,
            "highlight_comp": 0.113,
            "mask_size": 5.25,
            "local_contrast": 0.337,
        }
        self.tool.set_params(loaded)
        rows = (
            ("shadow_lift", self.tool.shadow_row),
            ("highlight_comp", self.tool.highlight_row),
            ("mask_size", self.tool.radius_row),
            ("local_contrast", self.tool.local_row),
        )
        for key, row in rows:
            with self.subTest(row=key):
                self.assert_kept_on_focus_out(
                    row, lambda key=key: self.tool.get_op()[key], loaded[key]
                )

    def test_a_loaded_value_survives_a_hand_edit_of_another_row(self):
        self.tool.set_params({"shadow_lift": 0.237, "highlight_comp": 0.113})
        self.focus_out(self.tool.shadow_row)
        self.changes.clear()
        self.tool.highlight_row.set_value(0.2)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["shadow_lift"], 0.237)

    def test_typing_a_new_value_still_stores_it(self):
        self.tool.set_params({"shadow_lift": 0.237})
        self.focus_out(self.tool.shadow_row, text="0.5")
        self.assertEqual(self.tool.get_op()["shadow_lift"], 0.5)
        self.focus_out(self.tool.shadow_row, text="0.3349")
        self.focus_out(self.tool.shadow_row)
        self.assertEqual(self.tool.get_op()["shadow_lift"], 0.33)

    def test_a_hand_edit_still_clears_the_auto_record(self):
        """A rounding-only focus-out is no edit; a real one still clears it."""
        self.tool.set_params({"shadow_lift": 0.237, "auto_clip_pct": 0.5})
        self.focus_out(self.tool.shadow_row)
        self.assertEqual(self.tool.get_op()["auto_clip_pct"], 0.5)
        self.focus_out(self.tool.shadow_row, text="0.5")
        self.assertNotIn("auto_clip_pct", self.tool.get_op())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SingleRowToolFocusTests(_FocusBase):
    def test_sharpen_keeps_a_loaded_amount(self):
        tool = SharpenTool(lambda: self.changes.append(1))
        tool.set_params({"amount": 2.25})
        self.assert_kept_on_focus_out(
            tool.row, lambda: tool.get_op()["amount"], 2.25
        )
        self.focus_out(tool.row, text="3")
        self.assertEqual(tool.get_op()["amount"], 3.0)

    def test_sharpen_keeps_a_loaded_radius(self):
        """Issue #98's radius box: 1.25 shows as one decimal and stays 1.25."""
        tool = SharpenTool(lambda: self.changes.append(1))
        tool.set_params({"amount": 1.0, "radius": 1.25, "threshold": 4})
        self.assert_kept_on_focus_out(
            tool.radius_row, lambda: tool.get_op()["radius"], 1.25
        )
        self.assert_kept_on_focus_out(
            tool.threshold_row, lambda: tool.get_op()["threshold"], 4
        )
        self.focus_out(tool.radius_row, text="0.8")
        self.assertEqual(tool.get_op()["radius"], 0.8)

    def test_noise_reduction_keeps_every_loaded_row(self):
        tool = NoiseReductionTool(lambda: self.changes.append(1))
        loaded = {"luminance": 12.4, "color": 7.4, "detail": 62.4}
        tool.set_params(loaded)
        for key, row in (
            ("luminance", tool.luminance_row),
            ("color", tool.color_row),
            ("detail", tool.detail_row),
        ):
            with self.subTest(row=key):
                self.assert_kept_on_focus_out(
                    row, lambda key=key: tool.get_op()[key], loaded[key]
                )

    def test_heal_keeps_a_loaded_sensitivity(self):
        tool = HealTool(lambda: self.changes.append(1))
        tool.set_params({"sensitivity": 37.4})
        self.assert_kept_on_focus_out(
            tool.sensitivity_row, lambda: tool.get_op()["sensitivity"], 37.4
        )
        self.focus_out(tool.sensitivity_row, text="60")
        self.assertEqual(tool.get_op()["sensitivity"], 60.0)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class InvertFocusTests(_FocusBase):
    def setUp(self):
        super().setUp()
        self.tool = InvertTool(lambda: self.changes.append(1))
        self.loaded = invert.validate(
            {
                "base_rgb": [143.4, 150.4, 160.4],
                "density_min": [0.123, 0.1, 0.1],
                "density_max": [1.234, 1.4, 1.5],
                "gamma": 1.237,
            }
        )
        self.tool.set_params(self.loaded)
        self.changes.clear()

    def test_loaded_spin_boxes_survive_focus_out(self):
        for label, spin, get_value, expected in (
            ("base", self.tool.base_spins[0],
             lambda: self.tool.get_op()["base_rgb"][0], 143.4),
            ("black", self.tool.black_spins[0],
             lambda: self.tool.get_op()["density_min"][0], 0.123),
            ("white", self.tool.white_spins[0],
             lambda: self.tool.get_op()["density_max"][0], 1.234),
            ("gamma", self.tool.gamma_row,
             lambda: self.tool.get_op()["gamma"], 1.237),
        ):
            with self.subTest(row=label):
                self.assert_kept_on_focus_out(spin, get_value, expected)

    def test_a_loaded_gamma_survives_a_base_edit(self):
        self.tool.base_spins[0].set_value(100)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["gamma"], 1.237)

    def test_typing_a_new_value_still_stores_it(self):
        self.focus_out(self.tool.base_spins[0], text="120")
        self.assertEqual(self.tool.get_op()["base_rgb"][0], 120.0)
        self.focus_out(self.tool.gamma_row, text="1.5")
        self.assertEqual(self.tool.get_op()["gamma"], 1.5)

    def test_a_loaded_white_density_survives_another_edit(self):
        """White keeps its loaded digits like Black does."""
        loaded = invert.validate(
            {
                "base_rgb": [200.0, 150.0, 100.0],
                "density_min": [0.1234, 0.1, 0.1],
                "density_max": [2.1234, 2.0, 1.9876],
                "gamma": 1.237,
            }
        )
        self.tool.set_params(loaded)
        self.assertEqual(self.tool.get_op()["density_max"], [2.1234, 2.0, 1.9876])
        self.changes.clear()
        self.tool.gamma_row.set_value(1.5)                # a real edit elsewhere
        self.assertEqual(len(self.changes), 1)
        op = self.tool.get_op()
        self.assertEqual(op["gamma"], 1.5)
        self.assertEqual(op["density_min"], [0.1234, 0.1, 0.1])
        self.assertEqual(op["density_max"], [2.1234, 2.0, 1.9876])
        invert.validate(self.tool._params())   # still a valid recipe

    def test_a_loaded_white_at_its_floor_stays_valid(self):
        """White exactly MIN_RANGE above a 4-digit Black is still a valid recipe."""
        loaded = invert.validate(
            {
                "base_rgb": [200.0, 150.0, 100.0],
                "density_min": [0.1234, 0.1, 0.1],
                "density_max": [0.1734, 2.0, 2.0],
                "gamma": 1.0,
            }
        )
        self.tool.set_params(loaded)
        op = self.tool.get_op()
        self.assertEqual(op["density_max"][0], 0.1734)
        invert.validate(self.tool._params())   # still a valid recipe

    def test_focus_out_keeps_the_auto_record(self):
        self.tool.set_params({**self.loaded, "auto_clip_pct": 0.5})
        self.assertIn("auto_clip_pct", self.tool.get_op())
        self.focus_out(self.tool.base_spins[0])
        self.assertIn("auto_clip_pct", self.tool.get_op())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class CurvesFocusTests(_FocusBase):
    def setUp(self):
        super().setUp()
        self.tool = CurvesTool(lambda: self.changes.append(1))
        self.tool.set_params(
            {
                "master": [[0, 0], [10.4, 20.6], [255, 255]],
                "r": [[0, 0], [255, 255]],
                "g": [[0, 0], [255, 255]],
                "b": [[0, 0], [255, 255]],
            }
        )
        self.tool.widget.set_selected(1)
        self.tool._sync_spins()
        self.changes.clear()

    def test_a_loaded_point_survives_focus_out(self):
        for spin, index, expected in (
            (self.tool.in_spin, 0, 10.4),
            (self.tool.out_spin, 1, 20.6),
        ):
            with self.subTest(spin=index):
                self.assert_kept_on_focus_out(
                    spin, lambda i=index: self.tool.get_op()["master"][1][i], expected
                )

    def test_typing_a_new_point_still_stores_it(self):
        self.focus_out(self.tool.in_spin, text="30")
        self.assertEqual(self.tool.get_op()["master"][1][0], 30.0)

    def test_a_typed_fractional_point_announces_once(self):
        """The point box is never written back from its own handler."""
        spin = self.tool.in_spin
        seen = self.notified_values(spin, lambda: spin.set_value(30.4))
        self.assertEqual(len(seen), 1, f"notify::value fired {seen}")
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["master"][1][0], 30.0)
        self.assert_kept_on_focus_out(
            spin, lambda: self.tool.get_op()["master"][1][0], 30.0
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SaturationLoadTests(_DisplayTestCase):
    """The Saturation / Vibrance sliders round only what the user moves."""

    def setUp(self):
        self.changes = []
        self.tool = SaturationTool(lambda: self.changes.append(1))

    def move(self, scale, value):
        """A user move: the ``change-value`` signal GTK emits for a drag."""
        scale.emit("change-value", Gtk.ScrollType.JUMP, value)

    def test_a_loaded_saturation_survives_a_vibrance_edit(self):
        self.tool.set_params({"saturation": 0.255, "vibrance": 0.1})
        self.changes.clear()
        self.move(self.tool.vibrance_scale, 0.4)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(self.tool.get_op()["saturation"], 0.255)
        self.assertEqual(self.tool.get_op()["vibrance"], 0.4)

    def test_a_dragged_value_is_still_rounded_to_two_places(self):
        self.tool.set_params(None)
        self.move(self.tool.saturation_scale, 0.3333)
        self.assertEqual(self.tool.get_op()["saturation"], 0.33)


if __name__ == "__main__":
    unittest.main()
