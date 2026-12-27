"""Grain-reduction tool: median-filter strength (issue #73, PAR-03)."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ._common import Tool, set_accessible_label  # noqa: E402


class GrainTool(Tool):
    OP_ID = "grain"
    NUMERIC_CONTROLS = {"strength": ("row",)}

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.row = Adw.SpinRow(title="Grain reduction")
        self.row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=7,
                step_increment=1, page_increment=2, page_size=0,
            )
        )
        self.row.set_subtitle("Median-filter strength (0 = off)")
        self.row.set_tooltip_text("Grain reduction strength, 0 to 7")
        set_accessible_label(self.row, "Grain reduction strength")
        self.row.connect("notify::value", lambda row, param: self._emit())
        self.rows = [self.row]

    def set_params(self, params):
        self._loading = True
        try:
            self.row.set_value(int((params or {}).get("strength", 0)))
        finally:
            self._loading = False

    def _params(self):
        strength = int(self.row.get_value())
        return {"strength": strength} if strength > 0 else None
