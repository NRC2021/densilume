"""Levels tool: histogram and draggable tone markers (issue #73, PAR-03)."""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ...adjust import clamp_levels  # noqa: E402
from ..histogram_widget import HistogramWidget  # noqa: E402
from ._common import Tool, set_accessible_label  # noqa: E402


class LevelsTool(Tool):
    OP_ID = "levels"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.card.add_css_class("card")
        self.card.add_css_class("levels-card")
        self.card.set_margin_top(6)
        self.card.set_margin_bottom(6)
        self.card.set_margin_start(2)
        self.card.set_margin_end(2)
        levels_label = Gtk.Label(
            label="Levels — drag the black / mid / white markers"
        )
        levels_label.set_halign(Gtk.Align.START)
        levels_label.add_css_class("dim-label")
        self.card.append(levels_label)
        self.histogram = HistogramWidget()
        self.histogram.set_hexpand(True)
        self.histogram.set_tooltip_text(
            "R/G/B histogram of this exposure's preview crop; drag the "
            "markers to set the black point, mid gamma and white point"
        )
        set_accessible_label(self.histogram, "Histogram with level markers")
        self.histogram.on_levels_changed = self._on_levels
        self.card.append(self.histogram)
        self.rows = [self.card]

    def set_source_image(self, image):
        self.histogram.set_source(image)

    def set_params(self, params):
        self._loading = True
        try:
            values = params or {"black": 0, "mid": 1.0, "white": 255}
            self.histogram.set_levels(
                values["black"], values["mid"], values["white"]
            )
        finally:
            self._loading = False

    def _on_levels(self, black, mid, white):
        self._emit()

    def _params(self):
        black, mid, white = clamp_levels(*self.histogram.get_levels())
        if (black, mid, white) == (0, 1.0, 255):
            return None
        return {"black": black, "mid": mid, "white": white}
