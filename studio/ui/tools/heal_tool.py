"""Smart Heal tool: software defect detection and repair (issue #73, PAR-03)."""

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

HEAL_PROXY_NOTE = "Approximate preview; the final render runs at full resolution."


class HealTool(Tool):
    OP_ID = "defect_repair"
    NUMERIC_CONTROLS = {"sensitivity": ("sensitivity_row",)}

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.switch = Adw.SwitchRow(title="Smart Heal")
        self.switch.set_subtitle(
            "Software dust &amp; scratch detection + repair. There is NO "
            "infrared channel on the V550 — this works on pixels only."
        )
        self.switch.set_tooltip_text(
            "Software defect detection + repair for this exposure"
        )
        set_accessible_label(self.switch, "Smart Heal")
        self.switch.connect("notify::active", self._on_switch)

        self.sensitivity_row = Adw.SpinRow(title="Heal sensitivity")
        self.sensitivity_row.set_adjustment(
            Gtk.Adjustment(
                value=50, lower=0, upper=100,
                step_increment=5, page_increment=25, page_size=0,
            )
        )
        self.sensitivity_row.set_tooltip_text(
            "Defect-detection sensitivity, 0 to 100"
        )
        set_accessible_label(self.sensitivity_row, "Heal sensitivity")
        self.sensitivity_row.connect("notify::value", self._on_sensitivity)

        self.note_label = Gtk.Label(label=HEAL_PROXY_NOTE)
        self.note_label.add_css_class("dim-label")
        self.note_label.set_wrap(True)
        self.note_label.set_halign(Gtk.Align.START)
        self.rows = [self.switch, self.sensitivity_row, self.note_label]
        self._update_visibility()

    def _update_visibility(self):
        active = self.switch.get_active()
        self.sensitivity_row.set_sensitive(active)
        self.note_label.set_visible(active)

    def _on_sensitivity(self, row, _pspec):
        if self._loading or not spin_edited(row):
            return
        self._emit()

    def refresh_visibility(self):
        """The note follows the switch again after Beginner mode (#87)."""
        self._update_visibility()

    def _on_switch(self, row, param):
        self._update_visibility()
        self._emit()

    def set_params(self, params):
        self._loading = True
        try:
            self.switch.set_active(params is not None)
            load_spin(
                self.sensitivity_row, float((params or {}).get("sensitivity", 50))
            )
            self._update_visibility()
        finally:
            self._loading = False

    def _params(self):
        if not self.switch.get_active():
            return None
        return {"sensitivity": spin_value(self.sensitivity_row)}
