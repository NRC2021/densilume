"""Saturation tool: saturation and vibrance sliders (issue #82, PAR-15).

Two sliders, one per op parameter, so issue #87's numeric introspection
(driven from ``PARAMS``) lines up with them by construction.

Issue: https://github.com/NRC2021/densilume/issues/82
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ._common import Tool, set_accessible_label  # noqa: E402

#: Tooltip on every row while a grey (``L``) file is open (issue #82).
SINGLE_BAND_TOOLTIP = "This file has one grey channel, so saturation has no effect"


class SaturationTool(Tool):
    """The ``saturation`` op as two sliders (one per parameter)."""

    OP_ID = "saturation"
    #: Beginner shows Saturation; Vibrance is Expert-only (issue #87,
    #: River Q2 default).
    ESSENTIAL_ROWS = ("saturation_row",)

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.saturation_row, self.saturation_scale, self.saturation_value = (
            self._slider_row(
                title="Saturation",
                subtitle="-1 to 1 — negative mutes every colour, 0 is off",
                lower=-1.0,
                upper=1.0,
                tooltip="Colour saturation, -1 to 1 (0 = unchanged)",
            )
        )
        self.vibrance_row, self.vibrance_scale, self.vibrance_value = (
            self._slider_row(
                title="Vibrance",
                subtitle="0 to 1 — boosts muted colours, saturated ones stay",
                lower=0.0,
                upper=1.0,
                tooltip="Vibrance boost, 0 to 1 (weight 1 − S per pixel)",
            )
        )
        self.rows = [self.saturation_row, self.vibrance_row]
        self._refresh_values()

    def _slider_row(self, title, subtitle, lower, upper, tooltip):
        """An ActionRow with a Gtk.Scale suffix and a value label."""
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        row.set_tooltip_text(tooltip)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.set_valign(Gtk.Align.CENTER)
        scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, lower, upper, 0.01
        )
        scale.set_draw_value(False)
        scale.set_digits(2)
        # A drag arrives unrounded (0.3333…): round every user move to the
        # two places the value label shows. Loads (set_value) are kept
        # exactly as the recipe has them, so reading the tool never rounds
        # a loaded value (issue #296; Colour balance does the same).
        scale.set_round_digits(2)
        scale.set_size_request(170, -1)
        scale.set_tooltip_text(tooltip)
        set_accessible_label(scale, title)
        # A fresh Gtk.Scale sits at the range's lower bound, so pin the
        # slider to the op's identity (0) before anything can read the
        # tool — and before connecting, so the load never emits.
        scale.set_value(0.0)
        scale.connect("value-changed", self._on_scale_changed)
        value_label = Gtk.Label(label="0.00")
        value_label.add_css_class("dim-label")
        value_label.set_width_chars(6)
        value_label.set_xalign(1.0)
        box.append(scale)
        box.append(value_label)
        row.add_suffix(box)
        row.set_activatable(False)
        return row, scale, value_label

    # --- wiring -----------------------------------------------------------

    def _on_scale_changed(self, scale):
        self._refresh_values()
        self._emit()

    def _refresh_values(self):
        self.saturation_value.set_text(f"{self.saturation_scale.get_value():.2f}")
        self.vibrance_value.set_text(f"{self.vibrance_scale.get_value():.2f}")

    # --- Tool API ---------------------------------------------------------
    def set_single_band(self, single_band):
        """Grey out the saturation controls on a one-channel grey file; never emits.

        ``studio.render`` keeps an ``L`` file grey and this op leaves a
        grey image unchanged, so the controls cannot do anything there.
        """
        self._lock_rows(single_band, SINGLE_BAND_TOOLTIP)

    def set_params(self, params):
        """Show ``params`` (normalised op params) or the off state."""
        self._loading = True
        try:
            params = params or {}
            self.saturation_scale.set_value(float(params.get("saturation", 0.0)))
            self.vibrance_scale.set_value(float(params.get("vibrance", 0.0)))
            self._refresh_values()
        finally:
            self._loading = False

    def _params(self):
        """Current values, or None when both are 0 (identity)."""
        saturation = self.saturation_scale.get_value()
        vibrance = self.vibrance_scale.get_value()
        if saturation == 0.0 and vibrance == 0.0:
            return None
        return {"saturation": saturation, "vibrance": vibrance}
