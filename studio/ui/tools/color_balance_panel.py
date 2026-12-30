"""Colour balance tool: tonal-range offset sliders (issue #82, PAR-15).

Nine sliders — three tonal ranges × three colour axes — plus the
``preserve_luminosity`` switch, one widget per op parameter so issue
#87's numeric introspection (driven from ``PARAMS``) lines up with
them by construction.

Issue: https://github.com/NRC2021/densilume/issues/82
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ._common import Tool, set_accessible_label  # noqa: E402

#: Tooltip on every row while a grey (``L``) file is open (issue #82).
SINGLE_BAND_TOOLTIP = "This file has one grey channel, so colour balance has no effect"

#: ``(param name, card title, card hint)`` for the three tonal ranges,
#: in ``PARAMS`` order.
RANGES = (
    ("shadows", "Shadows", "dark areas"),
    ("midtones", "Midtones", "middle tones"),
    ("highlights", "Highlights", "bright areas"),
)

#: Each range card's header names the tool, as the Curves card does.
CARD_HEADER = "Colour balance — {title} ({hint})"

#: The three colour axes, in ``number3`` order: cyan–red, magenta–green,
#: yellow–blue (negative = cyan/magenta/yellow, positive = red/green/blue).
AXES = ("Cyan–Red", "Magenta–Green", "Yellow–Blue")


class ColorBalanceTool(Tool):
    """The ``color_balance`` op as sliders (one per parameter value)."""

    OP_ID = "color_balance"
    #: The automatic Expert rows are titled by axis, e.g.
    #: ``Shadows (Cyan–Red)`` (Luz, PR #166 review).
    COMPONENT_TITLES = {name: AXES for name, _title, _hint in RANGES}
    #: The tool's Reset sits on the first card's header line.
    RESET_ANCHOR = "header"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        #: ``(range name, axis index)`` -> Gtk.Scale, −100..100.
        self.scales = {}
        #: ``(range name, axis index)`` -> the scale's value label.
        self.value_labels = {}
        rows = []
        for name, title, hint in RANGES:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            card.add_css_class("card")
            card.set_margin_top(6)
            card.set_margin_bottom(6)
            card.set_margin_start(2)
            card.set_margin_end(2)
            label = Gtk.Label(label=CARD_HEADER.format(title=title, hint=hint))
            label.set_halign(Gtk.Align.START)
            label.set_hexpand(True)
            label.add_css_class("dim-label")
            # A line of its own, so the first card's header can carry the
            # tool's Reset button (issue #87).
            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            header.append(label)
            card.append(header)
            if not rows:
                self.header = header
            for index, axis in enumerate(AXES):
                line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                label = Gtk.Label(label=axis)
                label.set_halign(Gtk.Align.START)
                label.set_xalign(0.0)
                label.set_size_request(130, -1)
                label.add_css_class("dim-label")
                line.append(label)
                scale = Gtk.Scale.new_with_range(
                    Gtk.Orientation.HORIZONTAL, -100.0, 100.0, 1.0
                )
                scale.set_draw_value(False)
                # A drag arrives unrounded (33.71…): round every user move
                # to the whole number the value label shows, so dragging
                # back to "0" turns the offset off. Loads (set_value) are
                # kept exactly as the recipe has them.
                scale.set_round_digits(0)
                scale.set_hexpand(True)
                scale.set_tooltip_text(
                    f"{title} {axis} offset, -100 to 100 (0 = unchanged)"
                )
                set_accessible_label(scale, f"{title} {axis} offset")
                # A fresh Gtk.Scale sits at the range's lower bound, so
                # pin the slider to the op's identity (0) before anything
                # can read the tool — and before connecting, so the load
                # never emits.
                scale.set_value(0.0)
                scale.connect("value-changed", self._on_scale_changed)
                value_label = Gtk.Label(label="0")
                value_label.add_css_class("dim-label")
                value_label.set_width_chars(5)
                value_label.set_xalign(1.0)
                self.scales[(name, index)] = scale
                self.value_labels[(name, index)] = value_label
                line.append(scale)
                line.append(value_label)
                card.append(line)
            rows.append(card)

        self.preserve_switch = Adw.SwitchRow(title="Preserve luminosity")
        self.preserve_switch.set_subtitle(
            "Keep each range's brightness while its colour shifts"
        )
        self.preserve_switch.set_tooltip_text(
            "Hold the picture's luminance while the colour offsets apply"
        )
        self.preserve_switch.set_active(True)
        set_accessible_label(self.preserve_switch, "Preserve luminosity")
        self.preserve_switch.connect("notify::active", self._on_switch)
        rows.append(self.preserve_switch)
        self.rows = rows
        self._refresh_values()

    # --- wiring -----------------------------------------------------------

    def _on_scale_changed(self, scale):
        self._refresh_values()
        self._emit()

    def _on_switch(self, row, param):
        self._emit()

    def _refresh_values(self):
        for key, scale in self.scales.items():
            self.value_labels[key].set_text(f"{scale.get_value():.0f}")

    # --- Tool API ---------------------------------------------------------
    def set_single_band(self, single_band):
        """Grey out the colour-balance controls on a one-channel grey file; never emits.

        ``studio.render`` keeps an ``L`` file grey and this op leaves a
        grey image unchanged, so the controls cannot do anything there.
        """
        self._lock_rows(single_band, SINGLE_BAND_TOOLTIP)

    def set_params(self, params):
        """Show ``params`` (normalised op params) or the off state."""
        self._loading = True
        try:
            params = params or {}
            for name, _title, _hint in RANGES:
                values = params.get(name) or (0, 0, 0)
                for index in range(3):
                    self.scales[(name, index)].set_value(float(values[index]))
            self.preserve_switch.set_active(
                bool(params.get("preserve_luminosity", True))
            )
            self._refresh_values()
        finally:
            self._loading = False

    def _params(self):
        """Current offsets, or None when every slider is at 0 (identity)."""
        values = {
            name: [self.scales[(name, index)].get_value() for index in range(3)]
            for name, _title, _hint in RANGES
        }
        if not any(value for triple in values.values() for value in triple):
            return None
        values["preserve_luminosity"] = self.preserve_switch.get_active()
        return values
