"""Sharpen tool: unsharp-mask amount (issue #73, PAR-03)."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_value,
)


class SharpenTool(Tool):
    OP_ID = "sharpen"
    #: Beginner shows Sharpen (River's decision, issue #87).
    ESSENTIAL_ROWS = ("row",)
    NUMERIC_CONTROLS = {"amount": ("row",)}

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.row = Adw.SpinRow(title="Sharpen")
        self.row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=10,
                step_increment=0.5, page_increment=2, page_size=0,
            )
        )
        self.row.set_digits(1)
        self.row.set_subtitle("Unsharp-mask amount (0 = off)")
        self.row.set_tooltip_text("Sharpening amount, 0 to 10")
        set_accessible_label(self.row, "Sharpen amount")
        self.row.connect("notify::value", self._on_value)
        self.rows = [self.row]

    def _on_value(self, row, _pspec):
        if self._loading or not spin_edited(row):
            return
        self._emit()

    def set_params(self, params):
        self._loading = True
        try:
            load_spin(self.row, float((params or {}).get("amount", 0.0)))
        finally:
            self._loading = False

    def _params(self):
        amount = spin_value(self.row)
        return {"amount": amount} if amount > 0 else None
