"""Colour to grey tool: a selective black-and-white mix (issue #84, PAR-17).

The ``Convert to black and white`` rows of the reusable AdjustmentPanel:

- ``Convert to black and white`` is the on/off switch. Off, the recipe
  has no ``to_grey`` op at all; on, it always holds one, even with
  every colour at 0 (that is the neutral grey conversion);
- ``Filter preset`` sets all six colour rows at once: ``Neutral``,
  ``Red filter``, ``Yellow filter``, ``Green filter``, ``Orange
  filter``. It shows ``Custom`` once the rows no longer match a preset;
  choosing ``Custom`` changes nothing;
- ``Reds``, ``Yellows``, ``Greens``, ``Cyans``, ``Blues`` and
  ``Magentas`` (percent, −100..100) make that colour lighter or darker
  in the grey image; neutral greys never change;
- ``Grey output`` picks ``RGB (three equal channels)`` or ``Greyscale
  (one channel)``.

Every row but the switch is greyed out while the switch is off. On a
one-channel grey file every row is locked: it is already grey.

Issue: https://github.com/NRC2021/densilume/issues/84
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ...ops import to_grey  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_row,
    spin_value,
)

#: The on/off switch row, documented verbatim in the user manual.
TITLE = "Convert to black and white"
SUBTITLE = "Colour to grey: choose how bright each colour turns"
SWITCH_TOOLTIP = "Turn the image into black and white with a per-colour mix"
SINGLE_BAND_TOOLTIP = "This file has one grey channel: it is already black and white"

#: ``Filter preset`` items: (preset key in to_grey.PRESETS, label).
PRESET_TITLE = "Filter preset"
PRESET_SUBTITLE = "Inspired by coloured filters on black-and-white film, not manufacturer data"
PRESET_ITEMS = (
    ("neutral", "Neutral"),
    ("red_filter", "Red filter"),
    ("yellow_filter", "Yellow filter"),
    ("green_filter", "Green filter"),
    ("orange_filter", "Orange filter"),
)
#: The last ``Filter preset`` item: the rows match no preset.
CUSTOM_LABEL = "Custom"
PRESET_LABELS = tuple(label for _, label in PRESET_ITEMS) + (CUSTOM_LABEL,)

#: One row per colour range, in :data:`studio.ops.to_grey.RANGES` order.
RANGE_LABELS = ("Reds", "Yellows", "Greens", "Cyans", "Blues", "Magentas")
RANGE_SUBTITLE = "Percent; lighter or darker in grey"

#: ``Grey output`` items, in :data:`studio.ops.to_grey.OUTPUTS` order.
OUTPUT_TITLE = "Grey output"
OUTPUT_LABELS = ("RGB (three equal channels)", "Greyscale (one channel)")


class ToGreyTool(Tool):
    OP_ID = to_grey.ID
    #: One row per colour range, keyed by param name; the rows show
    #: percent (the op stores -1..1).
    NUMERIC_CONTROLS = {name: ("range_rows",) for name in to_grey.RANGES}
    CONTROL_SCALES = {name: 100 for name in to_grey.RANGES}
    #: The tool's Reset sits on the on/off switch row.
    RESET_ANCHOR = "switch_row"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        #: Every op param (validated defaults = the neutral preset, RGB).
        self._values = to_grey.validate({})
        self._single_band = False

        self.switch_row = Adw.SwitchRow(title=TITLE)
        self.switch_row.set_subtitle(SUBTITLE)
        self.switch_row.set_tooltip_text(SWITCH_TOOLTIP)
        set_accessible_label(self.switch_row, "Convert to black and white")
        self.switch_row.connect("notify::active", self._on_switch_toggled)

        self.preset_row = Adw.ComboRow(title=PRESET_TITLE)
        self.preset_row.set_subtitle(PRESET_SUBTITLE)
        self.preset_row.set_model(Gtk.StringList.new(list(PRESET_LABELS)))
        self.preset_row.set_tooltip_text("Set every colour row at once")
        set_accessible_label(self.preset_row, f"{PRESET_TITLE} (black and white)")
        self.preset_row.connect("notify::selected", self._on_preset_selected)

        self.range_rows = {}
        for name, label in zip(to_grey.RANGES, RANGE_LABELS):
            row = spin_row(label, RANGE_SUBTITLE, 0, -100, 100, 1, 10)
            row.set_tooltip_text(
                f"How light {label.lower()} turn in black and white, -100 to 100 percent"
            )
            set_accessible_label(row, f"{label} (black and white)")
            row.connect("notify::value", self._make_range_handler(name))
            self.range_rows[name] = row

        self.output_row = Adw.ComboRow(title=OUTPUT_TITLE)
        self.output_row.set_model(Gtk.StringList.new(list(OUTPUT_LABELS)))
        self.output_row.set_tooltip_text(
            "Save the grey image with three equal channels or as one grey channel"
        )
        set_accessible_label(self.output_row, f"{OUTPUT_TITLE} (black and white)")
        self.output_row.connect("notify::selected", self._on_output_selected)

        self.rows = [
            self.switch_row,
            self.preset_row,
            *self.range_rows.values(),
            self.output_row,
        ]
        self._sync_rows()

    # --- helpers ----------------------------------------------------------

    def _sync_rows(self):
        """Show ``self._values`` and the matching preset (never emits)."""
        was_loading = self._loading
        self._loading = True
        try:
            for name, row in self.range_rows.items():
                load_spin(row, self._values[name] * 100.0)
            self._sync_preset()
            self.output_row.set_selected(to_grey.OUTPUTS.index(self._values["output"]))
            self._sync_sensitivity()
        finally:
            self._loading = was_loading

    def _sync_preset(self):
        """Select the preset the values match, else ``Custom`` (never emits)."""
        was_loading = self._loading
        self._loading = True
        try:
            match = to_grey.matching_preset(self._values)
            keys = [key for key, _ in PRESET_ITEMS]
            index = keys.index(match) if match in keys else len(PRESET_ITEMS)
            self.preset_row.set_selected(index)
        finally:
            self._loading = was_loading

    def _sync_sensitivity(self):
        """Lock everything on a grey file; the mix rows while the switch is off."""
        self._set_rows_locked(self._single_band, rows=[self.switch_row])
        self._set_rows_locked(
            self._single_band or not self.switch_row.get_active(), rows=self.rows[1:]
        )

    def is_active(self):
        """True while ``Convert to black and white`` is on."""
        return bool(self.switch_row.get_active())

    # --- state I/O --------------------------------------------------------

    def set_params(self, params):
        """Show ``params``, or the off state when None; never emits."""
        self._loading = True
        try:
            values = to_grey.validate({})
            for key, value in (params or {}).items():
                if key in values:
                    values[key] = value
            self._values = to_grey.validate(values)
            self.switch_row.set_active(params is not None)
            self._sync_rows()
        finally:
            self._loading = False

    def _params(self):
        # Never "identity": the op is in the recipe exactly while the
        # switch is on (see studio/ops/to_grey.py, "Off and identity").
        if not self.is_active():
            return None
        return dict(self._values)

    def set_single_band(self, single_band):
        """Lock the tool on a one-channel grey file; never emits."""
        self._single_band = bool(single_band)
        self._sync_sensitivity()
        self.switch_row.set_tooltip_text(
            SINGLE_BAND_TOOLTIP if self._single_band else SWITCH_TOOLTIP
        )

    # --- handlers ---------------------------------------------------------

    def _on_switch_toggled(self, _row, _pspec):
        if self._loading:
            return
        self._sync_sensitivity()
        self._emit()

    def _on_preset_selected(self, row, _pspec):
        if self._loading:
            return
        index = int(row.get_selected())
        if not 0 <= index < len(PRESET_ITEMS):
            return  # "Custom" is a description, not a setting
        self._values.update(to_grey.preset(PRESET_ITEMS[index][0]))
        self._sync_rows()
        # One preset choice is one change, however many rows it moved.
        if self.is_active():
            self._emit()

    def _make_range_handler(self, name):
        def handler(row, _pspec):
            if self._loading or not spin_edited(row):
                return
            self._values[name] = spin_value(row) / 100.0
            self._sync_preset()
            if self.is_active():
                self._emit()

        return handler

    def _on_output_selected(self, row, _pspec):
        if self._loading:
            return
        index = int(row.get_selected())
        if not 0 <= index < len(to_grey.OUTPUTS):
            return
        self._values["output"] = to_grey.OUTPUTS[index]
        if self.is_active():
            self._emit()
