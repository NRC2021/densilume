"""Adaptive contrast tool: shadow lift, highlight compression, local
contrast (issue #85, PAR-18).

The ``Auto`` suggestion button (decision P3) measures the preview's
luma percentiles through ``studio.ops.adaptive_contrast.suggest_params``
and writes the resulting explicit numbers into the rows — an
informational ``auto_clip_pct`` records the clip percentage it used.
Nothing analyses an image at render time. Two rules keep the record
honest (River's decisions, PR #154): a hand edit of any value clears
it, and ``Auto`` leaves a hand-set ``Mask size`` alone.

The ``Local contrast`` note names the path that runs: CLAHE in the
filmscan venv when it is available, otherwise the labelled in-process
PIL fallback — the fallback is never silent (issue #85). Until the first
live render it shows what the startup check found: can the venv import
OpenCV, which CLAHE needs (``venv_worker.opencv_check``, issue #180).
Building the tool only reads that answer, never waits for it; while
there is none, the note says so. From the first live render on, each
result reports the engine that really ran (``set_live_engines``), so a
crash or a timeout shows as the fallback too.

Issue: https://github.com/NRC2021/densilume/issues/85
Issue: https://github.com/NRC2021/densilume/issues/180
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import venv_worker  # noqa: E402
from ...ops import adaptive_contrast  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_value,
)

#: Which local-contrast path runs: from the startup check until a live
#: render reports the engine that really ran. The wording is the
#: op module's — the save message says the same words (issue #85) — and
#: is documented verbatim in docs/USER_MANUAL.md.
VENV_NOTE = adaptive_contrast.ENGINE_CLAHE_NOTE
FALLBACK_NOTE = adaptive_contrast.ENGINE_FALLBACK_NOTE

#: The note while the startup check has not answered (issue #180).
CHECKING_NOTE = "Checking how local contrast will run…"

#: The tool's first row: it names the tool and holds the Auto button.
AUTO_ROW_TITLE = "Adaptive contrast — Auto suggestion"

#: The Auto row before a source image has been measured.
AUTO_IDLE_SUBTITLE = "From the preview's luma percentiles — writes explicit values"


def _note_for_check(available):
    """The note for the OpenCV check's answer (None: no answer yet)."""
    if available is None:
        return CHECKING_NOTE
    return VENV_NOTE if available else FALLBACK_NOTE


def _default_mask_size():
    """The op's default ``mask_size`` (a row's untouched value)."""
    return float(adaptive_contrast.validate({})["mask_size"])


class AdaptiveContrastTool(Tool):
    OP_ID = "adaptive_contrast"
    NUMERIC_CONTROLS = {
        "shadow_lift": ("shadow_row",),
        "highlight_comp": ("highlight_row",),
        "mask_size": ("radius_row",),
        "local_contrast": ("local_row",),
    }
    #: Auto's record of the clip it used: written by Auto, never typed
    #: (Luz, PR #166 note on #154).
    INFO_PARAMS = ("auto_clip_pct",)
    #: The tool's Reset sits beside Auto on the first row.
    RESET_ANCHOR = "auto_row"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self._source = None
        #: Set by the panel: starts measuring the picture this tool
        #: receives when that is not the source image (a converted
        #: negative, issue #177); False when it is.
        self.on_measure_request = None
        self._auto_clip_pct = 0.0

        # The first row names the tool, as the Curves and Colour balance
        # cards do.
        self.auto_row = Adw.ActionRow(title=AUTO_ROW_TITLE)
        self.auto_row.set_subtitle(AUTO_IDLE_SUBTITLE)
        self.auto_row.set_tooltip_text(
            "Suggest shadow lift and highlight compression from this "
            "preview's luma percentiles"
        )
        self.auto_button = Gtk.Button(label="Auto")
        self.auto_button.set_valign(Gtk.Align.CENTER)
        self.auto_button.set_tooltip_text(
            "Measure the preview's luma percentiles and write explicit values"
        )
        set_accessible_label(self.auto_button, "Auto contrast suggestion")
        self.auto_button.connect("clicked", self._on_auto)
        self.auto_button.set_sensitive(False)
        self.auto_row.add_suffix(self.auto_button)

        self.shadow_row = Adw.SpinRow(title="Shadow lift")
        self.shadow_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=1,
                step_increment=0.05, page_increment=0.2, page_size=0,
            )
        )
        self.shadow_row.set_digits(2)
        self.shadow_row.set_subtitle("Raise dark areas (0 = off)")
        self.shadow_row.set_tooltip_text("Shadow lift, 0 to 1")
        set_accessible_label(self.shadow_row, "Shadow lift")
        self.shadow_row.connect("notify::value", self._on_value_edited)

        self.highlight_row = Adw.SpinRow(title="Highlight compression")
        self.highlight_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=1,
                step_increment=0.05, page_increment=0.2, page_size=0,
            )
        )
        self.highlight_row.set_digits(2)
        self.highlight_row.set_subtitle("Hold back bright areas (0 = off)")
        self.highlight_row.set_tooltip_text("Highlight compression, 0 to 1")
        set_accessible_label(self.highlight_row, "Highlight compression")
        self.highlight_row.connect("notify::value", self._on_value_edited)

        self.radius_row = Adw.SpinRow(title="Mask size")
        self.radius_row.set_adjustment(
            Gtk.Adjustment(
                value=5.0, lower=0.5, upper=25.0,
                step_increment=0.5, page_increment=5.0, page_size=0,
            )
        )
        self.radius_row.set_digits(1)
        self.radius_row.set_subtitle(
            "How far the brightness mask reaches, % of the long edge"
        )
        self.radius_row.set_tooltip_text(
            "Size of the blurred brightness mask, 0.5 to 25 % of the image's "
            "long edge — the same share of the picture in the preview and the "
            "saved file"
        )
        set_accessible_label(self.radius_row, "Mask size")
        self.radius_row.connect("notify::value", self._on_value_edited)

        self.local_row = Adw.SpinRow(title="Local contrast")
        self.local_row.set_adjustment(
            Gtk.Adjustment(
                value=0, lower=0, upper=1,
                step_increment=0.05, page_increment=0.2, page_size=0,
            )
        )
        self.local_row.set_digits(2)
        self.local_row.set_subtitle("Local-contrast strength (0 = off)")
        self.local_row.set_tooltip_text("Local contrast, 0 to 1")
        set_accessible_label(self.local_row, "Local contrast")
        self.local_row.connect("notify::value", self._on_local_changed)

        #: True once a live render has named the engine that really ran.
        self._is_engine_reported = False
        self.note_label = Gtk.Label(
            label=_note_for_check(venv_worker.opencv_check.get_answer())
        )
        self.note_label.add_css_class("dim-label")
        self.note_label.set_wrap(True)
        self.note_label.set_halign(Gtk.Align.START)
        self.note_label.set_visible(False)

        self.rows = [
            self.auto_row,
            self.shadow_row,
            self.highlight_row,
            self.radius_row,
            self.local_row,
            self.note_label,
        ]

    # --- source image (the Auto button's input) --------------------------

    def set_source_image(self, image):
        """Store the preview crop ``Auto`` measures; never emits."""
        self._source = image
        self.auto_button.set_sensitive(image is not None)

    def _on_auto(self, button):
        if self._source is None:
            return
        if self.on_measure_request is not None and self.on_measure_request():
            return  # the result comes back through apply_suggestion
        try:
            suggested = adaptive_contrast.suggest_params(self._source)
        except ValueError:
            return
        self.apply_suggestion(suggested)

    def start_measuring(self, text):
        """``Auto`` is measuring: the button is off and the row says ``text``."""
        self.auto_button.set_sensitive(False)
        self.auto_row.set_subtitle(text)

    def stop_measuring(self, text=None):
        """Measuring ended; the row says ``text``, or its usual line."""
        self.auto_button.set_sensitive(self._source is not None)
        if text is None:
            self._refresh_auto_subtitle()
        else:
            self.auto_row.set_subtitle(text)

    def apply_suggestion(self, suggested):
        """Write ``suggest_params``' values into the rows; emits ONE change."""
        self._loading = True
        try:
            load_spin(self.shadow_row, suggested["shadow_lift"])
            load_spin(self.highlight_row, suggested["highlight_comp"])
            # Auto leaves a hand-set mask size alone (River's decision,
            # PR #154): the suggestion is the default 5 % of the long
            # edge, so writing it back would silently discard the
            # photographer's choice. An untouched row is still Auto's
            # to fill.
            if abs(self.radius_row.get_value() - _default_mask_size()) < 0.05:
                load_spin(self.radius_row, suggested["mask_size"])
            self._auto_clip_pct = suggested["auto_clip_pct"]
            self._refresh_auto_subtitle()
        finally:
            self._loading = False
        self._emit()

    def _refresh_auto_subtitle(self):
        if self._auto_clip_pct > 0.0:
            self.auto_row.set_subtitle(
                f"Clip {self._auto_clip_pct:g}% — wrote explicit values"
            )
        else:
            self.auto_row.set_subtitle(AUTO_IDLE_SUBTITLE)

    def apply_local_contrast_check(self, available):
        """Show the startup check's answer in the note; never emits (issue #180).

        Ignored once a live render has reported its engine: what really
        ran beats what the check expected.
        """
        if not self._is_engine_reported:
            self.note_label.set_label(_note_for_check(bool(available)))

    def set_live_engines(self, engines):
        """Show the engine a live render used for local contrast; never emits.

        ``engines`` is the render's ``{op_id: engine}`` record. A render
        without local contrast records nothing for this op and leaves the
        note as it was.
        """
        if (engines or {}).get(self.OP_ID):
            self._is_engine_reported = True
        self._show_engine_note(
            engines,
            {
                adaptive_contrast.ENGINE_CLAHE: VENV_NOTE,
                adaptive_contrast.ENGINE_FALLBACK: FALLBACK_NOTE,
            },
        )

    def _on_local_changed(self, row, param):
        # The shared helper keeps Beginner from hiding a stale note (#379).
        self._set_row_visible(self.note_label, float(row.get_value()) > 0.0)
        self._on_value_edited(row, param)

    def _on_value_edited(self, row, _pspec):
        """A hand edit of any value: the numbers are the photographer's.

        ``auto_clip_pct`` records "these values came from the Auto
        measurement" (decision P3). Once a value is hand-edited that is
        no longer true, so the record goes and the Auto row stops
        claiming a clip percentage (River's decision, PR #154). One
        "changed", as always.
        """
        if self._loading or not spin_edited(row):
            return
        if self._auto_clip_pct > 0.0:
            self._auto_clip_pct = 0.0
            self._refresh_auto_subtitle()
        self._emit()

    # --- recipe I/O -------------------------------------------------------

    def set_params(self, params):
        self._loading = True
        try:
            values = params or {}
            load_spin(self.shadow_row, float(values.get("shadow_lift", 0.0)))
            load_spin(self.highlight_row, float(values.get("highlight_comp", 0.0)))
            load_spin(self.radius_row, float(values.get("mask_size", 5.0)))
            load_spin(self.local_row, float(values.get("local_contrast", 0.0)))
            self._auto_clip_pct = float(values.get("auto_clip_pct", 0.0))
            self._refresh_auto_subtitle()
            self._set_row_visible(
                self.note_label, float(self.local_row.get_value()) > 0.0
            )
        finally:
            self._loading = False

    def _params(self):
        shadow = spin_value(self.shadow_row)
        highlight = spin_value(self.highlight_row)
        local = spin_value(self.local_row)
        if shadow == 0.0 and highlight == 0.0 and local == 0.0:
            return None
        params = {
            "shadow_lift": shadow,
            "highlight_comp": highlight,
            "mask_size": spin_value(self.radius_row),
            "local_contrast": local,
        }
        if self._auto_clip_pct > 0.0:
            params["auto_clip_pct"] = self._auto_clip_pct
        return params
