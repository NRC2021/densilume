"""Sharpen tool: unsharp mask with radius, threshold and brightness-only (issues #73, #98).

The ``Sharpen`` amount row is the v1 tool. Issue #98 adds a preset menu,
``Sharpen radius``, ``Sharpen threshold`` and the ``Brightness only``
switch. The tool writes only the settings that differ from the v1
defaults (radius 2.0, threshold 3, every channel), so an op it writes
with those values is exactly a v1 op.

A new edit starts brightness-only (River, 2026-12-21). The Preview
window starts all-channel instead (:meth:`SharpenTool.set_new_edit_mode`),
because a scan from that window applies the amount only.

Issue: https://github.com/NRC2021/densilume/issues/98
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ...ops import sharpen as sharpen_op  # noqa: E402
from ._common import Tool, set_accessible_label  # noqa: E402

#: The preset menu's first entry: the rows hold values no preset has.
CUSTOM_PRESET = "Custom"
PRESET_NAMES = (CUSTOM_PRESET,) + tuple(name for name, _params in sharpen_op.PRESETS)

SHARPEN_NOTE = (
    "Judge sharpening at pixel size: the fitted view shows a reduced copy, "
    "where the same radius looks wider."
)


def _spin_row(title, subtitle, tooltip, lower, upper, step, page, digits, value):
    row = Adw.SpinRow(title=title)
    row.set_adjustment(
        Gtk.Adjustment(
            value=value, lower=lower, upper=upper,
            step_increment=step, page_increment=page, page_size=0,
        )
    )
    row.set_digits(digits)
    row.set_subtitle(subtitle)
    row.set_tooltip_text(tooltip)
    set_accessible_label(row, title)
    return row


def _same(a, b):
    """Equal settings; numbers within the spin rows' float drift."""
    if isinstance(a, str) or isinstance(b, str):
        return a == b
    return abs(float(a) - float(b)) < 1e-6


class SharpenTool(Tool):
    OP_ID = "sharpen"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self._new_edit_mode = sharpen_op.MODE_LUMINANCE

        self.row = _spin_row(
            "Sharpen", "Unsharp-mask amount (0 = off)", "Sharpening amount, 0 to 10",
            0, 10, 0.5, 2, 1, 0,
        )
        set_accessible_label(self.row, "Sharpen amount")

        self.preset_row = Adw.ComboRow(title="Sharpen preset")
        self.preset_row.set_model(Gtk.StringList.new(list(PRESET_NAMES)))
        self.preset_row.set_subtitle("Sets the amount, radius, threshold and brightness-only")
        self.preset_row.set_tooltip_text(
            "Scan default: light sharpening for the scan itself. Print: stronger, "
            "for printing. Web: fine, for a smaller copy"
        )
        set_accessible_label(self.preset_row, "Sharpen preset")

        self.radius_row = _spin_row(
            "Sharpen radius", "Edge width in pixels of the full-resolution file",
            "How wide the sharpened edges are, 0.1 to 100 pixels",
            0.1, 100, 0.1, 1, 1, sharpen_op.DETAIL_DEFAULTS["radius"],
        )
        self.threshold_row = _spin_row(
            "Sharpen threshold", "Smallest contrast that gets sharpened (0 = all)",
            "Edges with less contrast than this, 0 to 255, are left alone",
            0, 255, 1, 10, 0, sharpen_op.DETAIL_DEFAULTS["threshold"],
        )

        self.luminance_switch = Adw.SwitchRow(title="Brightness only")
        self.luminance_switch.set_subtitle(
            "Sharpens brightness and leaves colour alone, so edges get no colour fringes"
        )
        self.luminance_switch.set_tooltip_text(
            "On: sharpen brightness only. Off: sharpen red, green and blue separately"
        )
        set_accessible_label(self.luminance_switch, "Brightness only")
        self.luminance_switch.set_active(True)

        self.note_label = Gtk.Label(label=SHARPEN_NOTE)
        self.note_label.add_css_class("dim-label")
        self.note_label.set_wrap(True)
        self.note_label.set_halign(Gtk.Align.START)

        for row in (self.row, self.radius_row, self.threshold_row):
            row.connect("notify::value", self._on_value_changed)
        self.luminance_switch.connect("notify::active", self._on_value_changed)
        self.preset_row.connect("notify::selected", self._on_preset_selected)

        self.rows = [
            self.row,
            self.preset_row,
            self.radius_row,
            self.threshold_row,
            self.luminance_switch,
            self.note_label,
        ]
        self._update_state()

    # --- host configuration ----------------------------------------------

    def set_new_edit_mode(self, mode):
        """The mode a fresh (off) tool starts in; the Preview window uses "rgb"."""
        if mode not in sharpen_op.MODES:
            raise ValueError(f"unknown sharpen mode {mode!r}")
        self._new_edit_mode = mode
        if self._params() is None:
            self._loading = True
            try:
                self.luminance_switch.set_active(mode == sharpen_op.MODE_LUMINANCE)
                self._update_state()
            finally:
                self._loading = False

    # --- widgets -----------------------------------------------------------

    def _current(self):
        """Every setting the rows show, as op params (amount included)."""
        return {
            "amount": float(self.row.get_value()),
            # 6 places: removes the drift of 0.1 steps (0.7999…) and
            # keeps any radius a settings file holds.
            "radius": round(float(self.radius_row.get_value()), 6),
            "threshold": int(round(self.threshold_row.get_value())),
            "mode": (
                sharpen_op.MODE_LUMINANCE
                if self.luminance_switch.get_active()
                else sharpen_op.MODE_RGB
            ),
        }

    def _matching_preset(self):
        current = self._current()
        for index, (_name, params) in enumerate(sharpen_op.PRESETS, start=1):
            if all(_same(current[key], value) for key, value in params.items()):
                return index
        return 0

    def _update_state(self):
        on = self.row.get_value() > 0
        for row in (self.radius_row, self.threshold_row, self.luminance_switch):
            row.set_sensitive(on)
        self.note_label.set_visible(on)
        selected = self._matching_preset()
        if self.preset_row.get_selected() != selected:
            previous, self._loading = self._loading, True
            try:
                self.preset_row.set_selected(selected)
            finally:
                self._loading = previous

    def _on_value_changed(self, *_args):
        if self._loading:
            return
        self._update_state()
        self._emit()

    def _on_preset_selected(self, row, _param):
        if self._loading:
            return
        index = row.get_selected()
        if index <= 0 or index > len(sharpen_op.PRESETS):
            return
        params = sharpen_op.PRESETS[index - 1][1]
        self._loading = True
        try:
            self._show(params)
        finally:
            self._loading = False
        self._update_state()
        self._emit()

    def _show(self, params):
        d = sharpen_op.detail(params)
        self.row.set_value(float(params.get("amount", 0.0)))
        self.radius_row.set_value(d["radius"])
        self.threshold_row.set_value(d["threshold"])
        self.luminance_switch.set_active(d["mode"] == sharpen_op.MODE_LUMINANCE)

    # --- Tool interface ----------------------------------------------------

    def set_params(self, params):
        self._loading = True
        try:
            if params is None:
                self._show(
                    {"amount": 0.0, **sharpen_op.DETAIL_DEFAULTS, "mode": self._new_edit_mode}
                )
            else:
                self._show(params)
            self._update_state()
        finally:
            self._loading = False

    def _params(self):
        current = self._current()
        if current["amount"] <= 0:
            return None
        params = {"amount": current["amount"]}
        for key in sharpen_op.DETAIL_KEYS:
            if current[key] != sharpen_op.DETAIL_DEFAULTS[key]:
                params[key] = current[key]
        return params
