"""Neutral tool: white-balance gains from the colour picker (issue #73, PAR-03)."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ._common import Tool, set_accessible_label  # noqa: E402


def format_gains(gains):
    r, g, b = gains
    return f"R {r:.2f} · G {g:.2f} · B {b:.2f}"


class NeutralTool(Tool):
    OP_ID = "neutral"
    #: Beginner shows the White balance row (River's decision, issue
    #: #87); the numeric gain rows are Expert-only automatic rows.
    ESSENTIAL_ROWS = ("row",)
    PARAM_TITLES = {"gains": "Gain"}
    #: Gains run 0 to 255 but live near 1.00, so the spin steps 0.01
    #: (issue #87 probe: one arrow press must not take 1.00 to 2.00).
    PARAM_STEPS = {"gains": 0.01}
    #: The row's own Reset button is the whole-tool reset.
    RESET_BUTTON = "reset_button"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self._gains = None
        self._default_hint = None
        self.on_reset = None
        self.row = Adw.ActionRow(title="White balance")
        self.row.set_tooltip_text(
            "Gains set by the Pick Color tool's \"Use as white balance\""
        )
        self.reset_button = Gtk.Button(label="Reset")
        self.reset_button.set_valign(Gtk.Align.CENTER)
        self.reset_button.set_tooltip_text(
            "Remove this exposure's white-balance gains"
        )
        set_accessible_label(self.reset_button, "Reset white balance")
        self.reset_button.connect("clicked", lambda button: self.reset())
        self.row.add_suffix(self.reset_button)
        self.rows = [self.row]
        self._refresh_subtitle()

    def _refresh_subtitle(self):
        if self._gains is not None:
            subtitle = format_gains(self._gains)
        elif self._default_hint is not None:
            subtitle = f"None — new exposures use {format_gains(self._default_hint)}"
        else:
            subtitle = "None — use the Pick Color tool"
        self.row.set_subtitle(subtitle)

    def set_gains(self, gains):
        self._gains = list(gains) if gains is not None else None
        self._refresh_subtitle()
        self._emit()

    def reset(self):
        """Remove the gains: ONE change when there were any (issue #87)."""
        self.reset_tool()
        if self.on_reset is not None:
            self.on_reset()

    def set_default_hint(self, gains):
        self._default_hint = list(gains) if gains is not None else None
        self._refresh_subtitle()

    def set_params(self, params):
        self._loading = True
        try:
            gains = (params or {}).get("gains")
            self._gains = list(gains) if gains is not None else None
            self._refresh_subtitle()
        finally:
            self._loading = False

    def _params(self):
        return {"gains": list(self._gains)} if self._gains is not None else None
