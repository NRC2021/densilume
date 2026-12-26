"""Neutral tool: white-balance gains and neutral points (issues #73, #80).

Gains come from the Preview window's Pick Color tool (``Use as white
balance``) or, since issue #80 (PAR-13), from up to four neutral points
picked with the tool's ``Add Point`` pipette. Each point is a numbered
marker on the canvas (drag it to move it) and a ``Neutral point N``
row here with a remove button. Every change of the points recomputes
the gains with :func:`studio.pipettes.points_gains` (least squares;
one point is exactly ``adjust.white_balance_gains``) and emits
"changed" ONCE. Removing the last point removes the white balance.

The tool never samples pixels itself: the page's
:class:`studio.ui.pipette_controller.PipetteController` samples the
image as the ``neutral`` op sees it and calls :meth:`add_point`,
:meth:`move_point` or :meth:`replace_points`.

The op's ``points_box_mm`` (issue #318: the box the points belong to)
has no widget. A loaded one is carried through unchanged while the tool
has points, so a file re-saved from the ``Edit`` pane keeps it.

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/80
Issue: https://github.com/NRC2021/densilume/issues/318
"""

import copy

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import pipettes  # noqa: E402
from ...ops import neutral as neutral_op  # noqa: E402
from ._common import Tool, set_accessible_label  # noqa: E402

# --- fixed UI strings (issue #80 — quoted verbatim in the user manual) ---

ADD_POINT_LABEL = "Add Point"
ADD_POINT_TOOLTIP = (
    "Click a neutral grey in the image to add a neutral point (up to 4). "
    "Drag a marker to move it"
)
ADD_POINT_FULL_TOOLTIP = "Four neutral points is the most — remove one to add another"
POINT_TITLE = "Neutral point {number}"
REMOVE_POINT_TOOLTIP = "Remove neutral point {number}"
FROM_POINTS_SUFFIX = " — from {count} neutral point(s)"


def format_gains(gains):
    r, g, b = gains
    return f"R {r:.2f} · G {g:.2f} · B {b:.2f}"


def format_point(point):
    """``RGB 182 · 140 · 120 at 25% · 40%`` for one point dict."""
    r, g, b = (int(round(value)) for value in point["rgb"])
    return (
        f"RGB {r} · {g} · {b} at "
        f"{point['x'] * 100:.0f}% · {point['y'] * 100:.0f}%"
    )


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
        self._points = []
        self._points_box = None  # issue #318: carried through, no widget
        self._default_hint = None
        self.on_reset = None
        #: Issue #80: called with no arguments after every change of
        #: the points — user edits AND set_params — so the page can
        #: redraw the canvas markers.
        self.on_points_changed = None
        self.row = Adw.ActionRow(title="White balance")
        self.row.set_tooltip_text(
            "Gains set by the Pick Color tool's \"Use as white balance\" "
            "or by up to four neutral points"
        )
        self.add_point_button = self._make_pipette(
            "neutral", ADD_POINT_LABEL, ADD_POINT_TOOLTIP,
            f"{ADD_POINT_LABEL} for white balance",
        )
        self.row.add_suffix(self.add_point_button)
        self.reset_button = Gtk.Button(label="Reset")
        self.reset_button.set_valign(Gtk.Align.CENTER)
        self.reset_button.set_tooltip_text(
            "Remove this exposure's white-balance gains"
        )
        set_accessible_label(self.reset_button, "Reset white balance")
        self.reset_button.connect("clicked", lambda button: self.reset())
        self.row.add_suffix(self.reset_button)

        # One row per possible point, shown while that point exists.
        self.point_rows = []
        self.remove_buttons = []
        for index in range(neutral_op.MAX_POINTS):
            number = index + 1
            point_row = Adw.ActionRow(title=POINT_TITLE.format(number=number))
            remove = Gtk.Button(icon_name="list-remove-symbolic")
            remove.set_valign(Gtk.Align.CENTER)
            remove.add_css_class("flat")
            remove.set_tooltip_text(REMOVE_POINT_TOOLTIP.format(number=number))
            set_accessible_label(remove, REMOVE_POINT_TOOLTIP.format(number=number))
            remove.connect("clicked", self._on_remove_clicked, index)
            point_row.add_suffix(remove)
            point_row.set_visible(False)
            self.point_rows.append(point_row)
            self.remove_buttons.append(remove)
        self.rows = [self.row, *self.point_rows]
        self._refresh()

    # --- display ----------------------------------------------------------

    def _refresh(self):
        if self._gains is not None:
            subtitle = format_gains(self._gains)
            if self._points:
                subtitle += FROM_POINTS_SUFFIX.format(count=len(self._points))
        elif self._default_hint is not None:
            subtitle = f"None — new exposures use {format_gains(self._default_hint)}"
        else:
            subtitle = "None — use the Pick Color tool or Add Point"
        self.row.set_subtitle(subtitle)
        # Through the shared helper, so a point removed while Beginner is
        # on cannot come back as a row in Expert (issue #379).
        for index, point_row in enumerate(self.point_rows):
            shown = index < len(self._points)
            if shown:
                point_row.set_subtitle(format_point(self._points[index]))
            self._set_row_visible(point_row, shown)
        full = len(self._points) >= neutral_op.MAX_POINTS
        self.add_point_button.set_sensitive(not full)
        self.add_point_button.set_tooltip_text(
            ADD_POINT_FULL_TOOLTIP if full else ADD_POINT_TOOLTIP
        )

    def _points_changed(self):
        if callable(self.on_points_changed):
            self.on_points_changed()

    # --- gains (the issue #73 single-pick flow) ---------------------------

    def set_gains(self, gains):
        """Gains with no markers (the Pick Color flow outside an image); emits."""
        self._gains = list(gains) if gains is not None else None
        had_points = bool(self._points)
        self._points = []
        self._refresh()
        if had_points:
            self._points_changed()
        self._emit()

    def reset(self):
        """Remove the gains: ONE change when there were any (issue #87)."""
        self.reset_tool()
        if self.on_reset is not None:
            self.on_reset()

    def set_default_hint(self, gains):
        self._default_hint = list(gains) if gains is not None else None
        self._refresh()

    # --- neutral points (issue #80) ---------------------------------------

    def points(self):
        """Deep copies of the current points (normalised dicts)."""
        return copy.deepcopy(self._points)

    def _set_points(self, points):
        """Install ``points``, recompute the gains, emit ONCE."""
        checked = (
            neutral_op.validate({"points": list(points)})["points"] if points else []
        )
        self._points = checked
        self._gains = pipettes.points_gains(checked) if checked else None
        self._refresh()
        self._points_changed()
        self._emit()

    def add_point(self, point):
        """Append one point; False (nothing changes) when four exist."""
        if len(self._points) >= neutral_op.MAX_POINTS:
            return False
        self._set_points(self._points + [point])
        return True

    def replace_points(self, points):
        """Replace every point (``Use as white balance`` inside an image)."""
        self._set_points(list(points))

    def move_point(self, index, point):
        """Put point ``index`` at a new spot with its new sample; False if out of range."""
        if not 0 <= index < len(self._points):
            return False
        points = list(self._points)
        points[index] = point
        self._set_points(points)
        return True

    def remove_point(self, index):
        """Remove point ``index``; the last one removes the white balance."""
        if not 0 <= index < len(self._points):
            return False
        points = list(self._points)
        del points[index]
        self._set_points(points)
        return True

    def _on_remove_clicked(self, _button, index):
        self.remove_point(index)

    # --- state I/O --------------------------------------------------------

    def set_params(self, params):
        self._loading = True
        try:
            values = params or {}
            gains = values.get("gains")
            self._gains = list(gains) if gains is not None else None
            self._points = copy.deepcopy(list(values.get("points") or []))
            box = values.get(neutral_op.POINTS_BOX_PARAM)
            self._points_box = list(box) if box is not None else None
            self._refresh()
            self._points_changed()
        finally:
            self._loading = False

    def _current_params(self):
        """The op's params for an Expert gain edit: gains only.

        A typed gain replaces the neutral points' least-squares gains, so
        the points go, as ``Use as white balance`` removes them (issue
        #87, River Q7 default): one edit, one change.
        """
        params = super()._current_params()
        params.pop("points", None)
        params.pop(neutral_op.POINTS_BOX_PARAM, None)
        return params

    def _typed_params(self, params):
        """Gains typed to 1.00 / 1.00 / 1.00 turn White balance off.

        They leave the image as it is (issue #87, River Q5 default), so
        resetting the three gains one by one ends with no white balance,
        as ``Reset`` does. Only the Expert gain rows go through here: a
        ``Use as white balance`` pick of a neutral grey still stores its
        gains.
        """
        if not params.get("points") and all(g == 1.0 for g in params["gains"]):
            return None
        return params

    def _params(self):
        if self._gains is None:
            return None
        params = {"gains": list(self._gains)}
        if self._points:
            params["points"] = copy.deepcopy(self._points)
            if self._points_box is not None:
                params[neutral_op.POINTS_BOX_PARAM] = list(self._points_box)
        return params
