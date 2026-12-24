"""Noise-reduction tool: edge-preserving grain and noise reduction (issue #97).

Edits the ``noise_reduction`` op: separate strengths for brightness and
colour noise, plus how much edge detail to keep. Building the tool never
probes the filmscan venv (issue #180): the probe runs with the startup
checks, off the GTK thread. Which engine actually ran is reported by the
render (``studio.ops.record_engine``), not guessed here: after each live
preview the note names that engine (:meth:`set_live_engines`).
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import denoise  # noqa: E402
from ...ops import noise_reduction  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_value,
)

#: The note under the rows (docs/USER_MANUAL.md quotes it verbatim).
NOISE_REDUCTION_NOTE = (
    "Keeps edges sharp when the filmscan venv can run it; otherwise the "
    "median filter runs instead and softens fine detail."
)

#: What the note says once a live preview has reported its engine
#: (docs/USER_MANUAL.md quotes both).
ENGINE_LIVE_NOTES = {
    noise_reduction.ENGINE_NLM: denoise.ENGINE_NLM_NOTE,
    noise_reduction.ENGINE_MEDIAN: denoise.ENGINE_MEDIAN_NOTE,
}


def _spin_row(title, subtitle, tooltip, value):
    row = Adw.SpinRow(title=title)
    row.set_adjustment(
        Gtk.Adjustment(
            value=value, lower=0, upper=100,
            step_increment=5, page_increment=25, page_size=0,
        )
    )
    row.set_subtitle(subtitle)
    row.set_tooltip_text(tooltip)
    set_accessible_label(row, title)
    return row


class NoiseReductionTool(Tool):
    OP_ID = "noise_reduction"
    NUMERIC_CONTROLS = {
        "luminance": ("luminance_row",),
        "color": ("color_row",),
        "detail": ("detail_row",),
    }

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.luminance_row = _spin_row(
            "Luminance noise",
            "Brightness grain and noise (0 = off)",
            "Luminance noise reduction strength, 0 to 100",
            0,
        )
        self.color_row = _spin_row(
            "Colour noise",
            "Colour speckle and blotches (0 = off)",
            "Colour noise reduction strength, 0 to 100",
            0,
        )
        self.detail_row = _spin_row(
            "Noise reduction detail",
            "How much edge detail to keep",
            "Edge detail kept by noise reduction, 0 to 100",
            50,
        )
        for row in (self.luminance_row, self.color_row, self.detail_row):
            row.connect("notify::value", self._on_value)

        self.note_label = Gtk.Label(label=NOISE_REDUCTION_NOTE)
        self.note_label.add_css_class("dim-label")
        self.note_label.set_wrap(True)
        self.note_label.set_halign(Gtk.Align.START)
        self.rows = [self.luminance_row, self.color_row, self.detail_row, self.note_label]
        self._update_sensitivity()

    def _is_on(self):
        return spin_value(self.luminance_row) > 0 or spin_value(self.color_row) > 0

    def _update_sensitivity(self):
        on = self._is_on()
        self.detail_row.set_sensitive(on)
        self._set_row_visible(self.note_label, on)  # issue #379

    def set_live_engines(self, engines):
        """Name the engine a live render used for noise reduction; never emits.

        ``engines`` is the render's ``{op_id: engine}`` record. A render
        with noise reduction off records nothing for this op and leaves
        the note as it was.
        """
        self._show_engine_note(engines, ENGINE_LIVE_NOTES)

    def _on_value(self, row, param):
        if self._loading or not spin_edited(row):
            return
        self._update_sensitivity()
        self._emit()

    def set_params(self, params):
        self._loading = True
        try:
            params = params or {}
            load_spin(self.luminance_row, float(params.get("luminance", 0.0)))
            load_spin(self.color_row, float(params.get("color", 0.0)))
            load_spin(self.detail_row, float(params.get("detail", 50.0)))
            self._update_sensitivity()
        finally:
            self._loading = False

    def _params(self):
        if not self._is_on():
            return None
        return {
            "luminance": spin_value(self.luminance_row),
            "color": spin_value(self.color_row),
            "detail": spin_value(self.detail_row),
        }
