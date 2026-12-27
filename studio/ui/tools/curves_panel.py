"""Curves editor: master + R/G/B gradation curves (issue #78, PAR-11).

``CurvesWidget`` is a ``Gtk.Widget`` on the ``HistogramWidget`` pattern
(GTK4 snapshot drawing + drag gestures, never cairo): it draws the
per-channel histogram from ``studio.adjust.histogram`` behind the curve
and manages the control points. ``CurvesTool`` is the
``AdjustmentPanel`` tool around it: channel selector, numeric in/out
entry and the Linear / Light S / Strong S presets.

Interaction: click ON the curve to add a point, drag an interior point
to move it (clamped so in-values stay strictly increasing and
out-values non-decreasing), right-click a point to delete it. The end
points ``[0, 0]`` and ``[255, 255]`` are pinned and never move.

Headless-testing seams (tests/test_curves.py): the state methods
(``set_points`` / ``get_points`` / ``set_channel`` / ``set_source``)
and the gesture handlers are plain Python and need no realized window.

Issue: https://github.com/NRC2021/densilume/issues/78

Run from the repo root:

    python3 -m unittest tests.test_curves -v
"""

import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, Graphene, Gtk  # noqa: E402

from ... import adjust  # noqa: E402
from ...ops.curves import CHANNELS, DEFAULT_POINTS, sample_curve  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
)

#: Widget size request (the plot fills whatever it is given).
CURVES_WIDTH = 256
CURVES_HEIGHT = 160

#: How close a click must be to a point to grab it, in widget px.
GRAB_PX = 12.0

#: How far a tap may sit from the curve and still add a point, in px.
ADD_GRAB_PX = 10.0

#: Movement under this many px is a tap, not a drag, in widget px.
CLICK_PX = 4.0

#: Drawn side of one control-point square, in widget px.
POINT_PX = 7.0

#: Plot background behind the histogram (same family as histogram_widget).
BACKGROUND_COLOR = (0.15, 0.15, 0.18, 1.0)

#: The identity reference diagonal.
DIAGONAL_COLOR = (1.0, 1.0, 1.0, 0.2)

#: Histogram bar colors (R, G, B, alpha) — fixed, theme-independent.
HIST_COLORS = {
    "red": (1.0, 0.25, 0.25, 0.5),
    "green": (0.25, 1.0, 0.25, 0.5),
    "blue": (0.3, 0.45, 1.0, 0.5),
}

#: The histogram buckets each curve slot is drawn against.
CHANNEL_HIST = {"master": ("red", "green", "blue"), "r": ("red",),
                "g": ("green",), "b": ("blue",)}

#: Curve stroke colors per slot.
CURVE_COLORS = {
    "master": (0.95, 0.95, 0.95, 1.0),
    "r": (1.0, 0.35, 0.35, 1.0),
    "g": (0.35, 1.0, 0.35, 1.0),
    "b": (0.4, 0.55, 1.0, 1.0),
}

#: Control-point square colors: plain, selected, pinned end point.
POINT_COLOR = (1.0, 1.0, 1.0, 1.0)
SELECTED_COLOR = (0.35, 0.75, 1.0, 1.0)
ENDPOINT_COLOR = (0.6, 0.6, 0.65, 1.0)

#: The preset curves, in dropdown order (index 0 of the dropdown is
#: the ``Preset…`` placeholder). Applied to the channel being edited.
PRESETS = (
    ("Linear", [[0, 0], [255, 255]]),
    ("Light S", [[0, 0], [64, 58], [192, 200], [255, 255]]),
    ("Strong S", [[0, 0], [64, 44], [192, 212], [255, 255]]),
)

#: Visible strings of the tool (documented verbatim in the manual).
CHANNEL_LABELS = ("Master", "Red", "Green", "Blue")
PRESET_LABELS = ("Preset…",) + tuple(name for name, _points in PRESETS)
CURVES_HINT = "Curves — click the curve to add, drag to move, right-click to delete"

#: The Channel dropdown's tooltips (documented in the user manual). On
#: a single-band grey file only the Master curve can render.
CHANNEL_TOOLTIP = "Which curve to edit: master or one colour channel"
CHANNEL_SINGLE_BAND_TOOLTIP = (
    "This file has one grey channel, so only the Master curve applies"
)


def _bar_tops(counts, height):
    """Bucket counts -> one bar-top y per bucket.

    The same mapping ``histogram_widget.histogram_to_points`` uses,
    kept local so this editor never imports the histogram widget
    (the parallel histogram work owns that module).
    """
    peak = max(counts)
    if peak <= 0:
        return [float(height)] * len(counts)
    return [height - (value / peak) * height for value in counts]


class CurvesWidget(Gtk.Widget):
    """Histogram-backed curve plot with add/move/delete point gestures.

    State: the four point lists (``set_points``), the edited slot
    (``set_channel``), the histogram (``set_source`` with a ``PIL.Image``
    or None) and the selected interior point. Dragging a point fires
    ``on_changed()`` on every update; a selection-only change fires
    ``on_selection_changed()`` — plain callables or None. Rendering is
    GTK4 snapshot (never cairo) and draws only inside the widget's
    own bounds.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_size_request(CURVES_WIDTH, CURVES_HEIGHT)
        self._points = {
            name: [[float(x), float(y)] for x, y in DEFAULT_POINTS]
            for name in CHANNELS
        }
        self._channel = "master"
        self._counts = None            # {"red": [...], "green": ..., "blue": ...}
        self._selected = None          # interior point index or None
        self._drag_index = None
        self._drag_origin = (0.0, 0.0)

        self.on_changed = None
        self.on_selection_changed = None

        drag = Gtk.GestureDrag()
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        click = Gtk.GestureClick()
        click.set_button(Gdk.BUTTON_SECONDARY)
        click.connect("released", self._on_secondary_released)
        self.add_controller(click)

    # --- state ------------------------------------------------------------

    def set_points(self, points):
        """Show ``points`` (slot -> [[in, out], ...]); no signal fired.

        Missing slots keep their default straight-through curve. The
        selection lands on the first interior point (or None).
        """
        self._points = {}
        for name in CHANNELS:
            entries = points.get(name, DEFAULT_POINTS)
            self._points[name] = [
                [float(x), float(y)] for x, y in entries
            ]
        interior = len(self._points[self._channel]) - 2
        self._selected = 1 if interior >= 1 else None
        self.queue_draw()

    def get_points(self):
        """Deep copy of the four point lists."""
        return {
            name: [list(point) for point in self._points[name]]
            for name in CHANNELS
        }

    def set_channel(self, channel):
        """Edit ``channel`` (one of master/r/g/b); ValueError otherwise."""
        if channel not in CHANNELS:
            raise ValueError(f"unknown curve channel {channel!r}")
        self._channel = channel
        interior = len(self._points[channel]) - 2
        if self._selected is None or not (1 <= self._selected <= interior):
            self._selected = 1 if interior >= 1 else None
        self.queue_draw()

    def get_channel(self):
        return self._channel

    def set_selected(self, index):
        """Select an interior point (or None to clear); no signal fired."""
        if index is None:
            self._selected = None
        else:
            index = int(index)
            interior = len(self._points[self._channel]) - 2
            self._selected = index if 1 <= index <= interior else None
        self.queue_draw()

    def get_selected(self):
        return self._selected

    def get_selected_point(self):
        """``[in, out]`` of the selected point, or None."""
        index = self._selected
        if index is None:
            return None
        return list(self._points[self._channel][index])

    def set_source(self, image):
        """Show the histogram of ``image`` (a PIL image or None).

        Only red, green and blue are drawn, so only they are counted
        (``adjust.channel_histogram``, no luma pass; issue #352).
        """
        self.set_counts(adjust.channel_histogram(image) if image is not None else None)

    def set_counts(self, histogram):
        """Show counts already made: red, green and blue lists, or None.

        ``adjust.histogram``'s dict fits (its luma is not drawn). The Edit
        pane counts its full-size file on a worker thread and hands the
        counts here, so the GTK thread never walks the pixels (issue #352).
        """
        if histogram is None:
            self._counts = None
        else:
            self._counts = {
                "red": histogram["red"],
                "green": histogram["green"],
                "blue": histogram["blue"],
            }
        self.queue_draw()

    def get_counts(self):
        return self._counts

    def apply_points(self, points):
        """Replace the ACTIVE channel's curve with ``points`` (a preset)."""
        self._points[self._channel] = [
            [float(x), float(y)] for x, y in points
        ]
        interior = len(self._points[self._channel]) - 2
        self._selected = 1 if interior >= 1 else None
        self.queue_draw()

    # --- point editing ----------------------------------------------------

    def move_point(self, index, x, y):
        """Move interior point ``index`` to ``(x, y)`` within the contract.

        in-values stay strictly between their neighbours, out-values
        stay between the neighbouring out-values (the monotone
        contract). Returns True when the points actually changed.
        """
        points = self._points[self._channel]
        if index is None or index <= 0 or index >= len(points) - 1:
            return False
        prev_in, prev_out = points[index - 1]
        next_in, next_out = points[index + 1]
        # Whole-number in-values at least one step from each neighbour
        # (issue #78 review): no 63.999999 in saved settings.
        lo, hi = math.floor(prev_in) + 1, math.ceil(next_in) - 1
        if lo > hi:
            new_x = points[index][0]   # no room: only the out-value moves
        else:
            new_x = float(min(max(round(float(x)), lo), hi))
        new_y = min(max(float(y), prev_out), next_out)
        if [new_x, new_y] == points[index]:
            return False
        points[index] = [new_x, new_y]
        return True

    def add_point(self, x, y):
        """Insert an interior point at ``(x, y)``; True when it changed.

        The end points stay pinned, an in-value already present is not
        duplicated, and the out-value is clamped into the monotone gap
        between the new neighbours.
        """
        points = self._points[self._channel]
        x = float(x)
        y = float(y)
        if x <= 0.0 or x >= 255.0:
            return False
        if any(point[0] == x for point in points):
            return False
        index = 1
        while index < len(points) and points[index][0] < x:
            index += 1
        y = min(max(y, points[index - 1][1]), points[index][1])
        points.insert(index, [x, y])
        self._selected = index
        return True

    def delete_point(self, index):
        """Remove interior point ``index``; True when it changed."""
        points = self._points[self._channel]
        if index is None or index <= 0 or index >= len(points) - 1:
            return False
        del points[index]
        if self._selected is not None:
            if self._selected > index:
                self._selected -= 1
            interior = len(points) - 2
            if not (1 <= self._selected <= interior):
                self._selected = (
                    min(max(self._selected, 1), interior) if interior >= 1 else None
                )
        return True

    # --- gestures ---------------------------------------------------------

    def _plot_geometry(self):
        width = max(self.get_width(), CURVES_WIDTH)
        height = max(self.get_height(), CURVES_HEIGHT)
        return width, height

    def _point_px(self, index):
        width, height = self._plot_geometry()
        x, y = self._points[self._channel][index]
        return x / 255.0 * width, height - y / 255.0 * height

    def _point_at(self, px, py):
        """Index of an INTERIOR point within GRAB_PX of (px, py), else None."""
        points = self._points[self._channel]
        best = None
        best_distance = GRAB_PX
        for index in range(1, len(points) - 1):
            x, y = self._point_px(index)
            distance = math.hypot(px - x, py - y)
            if distance <= best_distance:
                best = index
                best_distance = distance
        return best

    def _px_to_value(self, px, py):
        width, height = self._plot_geometry()
        x = min(max(px / width, 0.0), 1.0) * 255.0
        y = (1.0 - min(max(py / height, 0.0), 1.0)) * 255.0
        return x, y

    def _curve_value_at(self, x):
        """The drawn curve's out-value at input ``x`` (linear-sampled)."""
        samples = sample_curve(self._points[self._channel])
        x = min(max(float(x), 0.0), 255.0)
        lower = int(x)
        if lower >= 255:
            return samples[255]
        fraction = x - lower
        return samples[lower] + (samples[lower + 1] - samples[lower]) * fraction

    def _fire(self):
        if self.on_changed is not None:
            self.on_changed()

    def _fire_selection(self):
        if self.on_selection_changed is not None:
            self.on_selection_changed()

    def _on_drag_begin(self, gesture, px, py):
        self._drag_origin = (float(px), float(py))
        self._drag_index = self._point_at(px, py)
        if self._drag_index is not None:
            previous = self._selected
            self.set_selected(self._drag_index)
            if self._selected != previous:
                self._fire_selection()

    def _on_drag_update(self, gesture, dx, dy):
        if self._drag_index is None:
            return
        px = self._drag_origin[0] + float(dx)
        py = self._drag_origin[1] + float(dy)
        x, y = self._px_to_value(px, py)
        if self.move_point(self._drag_index, round(x), round(y)):
            self.queue_draw()
            self._fire()

    def _on_drag_end(self, gesture, offset_x, offset_y):
        if self._drag_index is not None:
            self._drag_index = None
            return
        if math.hypot(float(offset_x), float(offset_y)) > CLICK_PX:
            return  # a drag across empty space: nothing to add
        # A tap ON the curve adds a point there.
        px = self._drag_origin[0] + float(offset_x)
        py = self._drag_origin[1] + float(offset_y)
        x, y = self._px_to_value(px, py)
        width, height = self._plot_geometry()
        curve_py = height - self._curve_value_at(x) / 255.0 * height
        if abs(py - curve_py) > ADD_GRAB_PX:
            return
        if self.add_point(round(x), round(y)):
            self.queue_draw()
            self._fire()

    def _on_secondary_released(self, click, n_press, px, py):
        index = self._point_at(px, py)
        if index is None:
            return
        if self.delete_point(index):
            self.queue_draw()
            self._fire()

    # --- rendering (GTK4 snapshot API; never cairo) -----------------------

    def _snapshot_histogram(self, snapshot, width, height):
        bar_w = width / 256.0
        for name in CHANNEL_HIST[self._channel]:
            rgba = Gdk.RGBA(*HIST_COLORS[name])
            for index, top in enumerate(_bar_tops(self._counts[name], height)):
                rect = Graphene.Rect().init(
                    index * bar_w, top, bar_w, float(height) - top
                )
                snapshot.append_color(rgba, rect)

    def _snapshot_diagonal(self, snapshot, width, height):
        rgba = Gdk.RGBA(*DIAGONAL_COLOR)
        for px in range(int(width)):
            py = height - px / float(width) * height
            snapshot.append_color(rgba, Graphene.Rect().init(px, py, 1.0, 1.0))

    def _snapshot_curve(self, snapshot, width, height):
        samples = sample_curve(self._points[self._channel])
        rgba = Gdk.RGBA(*CURVE_COLORS[self._channel])
        col_w = max(width / 255.0, 1.0)
        for value in range(256):
            px = value / 255.0 * width
            py = height - samples[value] / 255.0 * height
            rect = Graphene.Rect().init(px - col_w / 2.0, py - 1.0, col_w, 2.0)
            snapshot.append_color(rgba, rect)

    def _snapshot_points(self, snapshot, width, height):
        points = self._points[self._channel]
        for index, (x, y) in enumerate(points):
            px = x / 255.0 * width
            py = height - y / 255.0 * height
            if index == self._selected:
                color = SELECTED_COLOR
            elif index in (0, len(points) - 1):
                color = ENDPOINT_COLOR
            else:
                color = POINT_COLOR
            rect = Graphene.Rect().init(
                px - POINT_PX / 2.0, py - POINT_PX / 2.0, POINT_PX, POINT_PX
            )
            snapshot.append_color(Gdk.RGBA(*color), rect)

    def do_snapshot(self, snapshot):
        width = self.get_width()
        height = self.get_height()
        if width <= 0 or height <= 0:
            return
        bounds = Graphene.Rect().init(0.0, 0.0, float(width), float(height))
        snapshot.push_clip(bounds)
        snapshot.append_color(Gdk.RGBA(*BACKGROUND_COLOR), bounds)
        if self._counts is not None:
            self._snapshot_histogram(snapshot, width, height)
        self._snapshot_diagonal(snapshot, width, height)
        self._snapshot_curve(snapshot, width, height)
        self._snapshot_points(snapshot, width, height)
        snapshot.pop()


class CurvesTool(Tool):
    """The AdjustmentPanel card: channel selector, plot, in/out, presets."""

    OP_ID = "curves"
    #: Every curve's points are typed through the In / Out fields of the
    #: selected point, after picking the curve in Channel (issue #87).
    NUMERIC_CONTROLS = {name: ("in_spin", "out_spin") for name in CHANNELS}
    #: The tool's Reset button sits on the Channel / Preset row.
    RESET_ANCHOR = "controls"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.card.add_css_class("card")
        self.card.add_css_class("curves-card")
        self.card.set_margin_top(6)
        self.card.set_margin_bottom(6)
        self.card.set_margin_start(2)
        self.card.set_margin_end(2)

        header = Gtk.Label(label=CURVES_HINT)
        header.set_halign(Gtk.Align.START)
        header.add_css_class("dim-label")
        self.card.append(header)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.controls = controls
        controls.set_halign(Gtk.Align.START)
        channel_label = Gtk.Label(label="Channel")
        controls.append(channel_label)
        self.channel_dropdown = Gtk.DropDown.new_from_strings(
            list(CHANNEL_LABELS)
        )
        set_accessible_label(self.channel_dropdown, "Curve channel")
        self.channel_dropdown.set_tooltip_text(CHANNEL_TOOLTIP)
        self._single_band = False
        self.channel_dropdown.connect("notify::selected", self._on_channel)
        controls.append(self.channel_dropdown)
        preset_label = Gtk.Label(label="Preset")
        controls.append(preset_label)
        self.preset_dropdown = Gtk.DropDown.new_from_strings(
            list(PRESET_LABELS)
        )
        set_accessible_label(self.preset_dropdown, "Curve preset")
        self.preset_dropdown.set_tooltip_text(
            "Apply a preset curve to the selected channel"
        )
        self.preset_dropdown.connect("notify::selected", self._on_preset)
        controls.append(self.preset_dropdown)
        self.card.append(controls)

        self.widget = CurvesWidget()
        self.widget.set_hexpand(True)
        self.widget.set_tooltip_text(
            "Curve editor with the preview histogram behind it; click "
            "the curve to add a point, drag a point to move it, "
            "right-click a point to delete it"
        )
        set_accessible_label(self.widget, "Curve editor with histogram")
        self.widget.on_changed = self._on_widget_changed
        self.widget.on_selection_changed = self._sync_spins
        self.card.append(self.widget)

        edit = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        edit.set_halign(Gtk.Align.START)
        edit.append(Gtk.Label(label="In"))
        self.in_spin = Gtk.SpinButton.new_with_range(0, 255, 1)
        self.in_spin.set_digits(0)
        set_accessible_label(self.in_spin, "Point input value")
        self.in_spin.set_tooltip_text("Input value of the selected point (0–255)")
        self.in_spin.connect("value-changed", self._on_in_changed)
        edit.append(self.in_spin)
        edit.append(Gtk.Label(label="Out"))
        self.out_spin = Gtk.SpinButton.new_with_range(0, 255, 1)
        self.out_spin.set_digits(0)
        set_accessible_label(self.out_spin, "Point output value")
        self.out_spin.set_tooltip_text("Output value of the selected point (0–255)")
        self.out_spin.connect("value-changed", self._on_out_changed)
        edit.append(self.out_spin)
        self.card.append(edit)

        self.rows = [self.card]
        self._sync_spins()

    # --- source image -----------------------------------------------------

    def set_source_image(self, image):
        """Feed the curve's histogram (a PIL image or None); never emits."""
        self.widget.set_source(image)

    def set_source_histogram(self, histogram):
        """Feed counts made elsewhere (issue #352; see set_counts); never emits."""
        self.widget.set_counts(histogram)

    def set_single_band(self, single_band):
        """Lock the Channel dropdown to Master on a grey file; never emits."""
        self._single_band = bool(single_band)
        self._loading = True
        try:
            if self._single_band:
                self.channel_dropdown.set_selected(0)   # Master
                self.widget.set_channel("master")
            self.channel_dropdown.set_sensitive(not self._single_band)
            self.channel_dropdown.set_tooltip_text(
                CHANNEL_SINGLE_BAND_TOOLTIP if self._single_band else CHANNEL_TOOLTIP
            )
            self._sync_spins()
        finally:
            self._loading = False

    # --- recipe I/O -------------------------------------------------------

    def set_params(self, params):
        """Show ``params`` (or the off state when None). Never emits."""
        self._loading = True
        try:
            values = params or {}
            points = {
                name: [
                    [float(x), float(y)]
                    for x, y in values.get(name, DEFAULT_POINTS)
                ]
                for name in CHANNELS
            }
            self.widget.set_points(points)
            self.channel_dropdown.set_selected(0)   # Master
            self.widget.set_channel("master")
            self.preset_dropdown.set_selected(0)    # Preset…
            self._sync_spins()
        finally:
            self._loading = False

    def _params(self):
        points = self.widget.get_points()
        if all(
            points[name] == [[0.0, 0.0], [255.0, 255.0]] for name in CHANNELS
        ):
            return None
        return points

    # --- handlers ---------------------------------------------------------

    def _on_channel(self, dropdown, _param):
        if self._loading:
            return
        selected = dropdown.get_selected()
        if selected >= len(CHANNELS):
            return
        self.widget.set_channel(CHANNELS[selected])
        self._sync_spins()
        # Which curve is on screen is not a recipe change: no emit.

    def _on_preset(self, dropdown, _param):
        if self._loading:
            return
        selected = dropdown.get_selected()
        if selected <= 0 or selected > len(PRESETS):
            return
        _name, points = PRESETS[selected - 1]
        self.widget.apply_points(points)
        self._loading = True
        try:
            dropdown.set_selected(0)   # back to the Preset… placeholder
        finally:
            self._loading = False
        self._sync_spins()
        self._emit()

    def _on_widget_changed(self):
        self._sync_spins()
        self._emit()

    def _on_in_changed(self, spin):
        if self._loading or not spin_edited(spin):
            return
        index = self.widget.get_selected()
        if index is None:
            return
        _x, y = self.widget.get_selected_point()
        if self.widget.move_point(index, round(spin.get_value()), y):
            self.widget.queue_draw()
            self._sync_spins(sender=spin)   # reflect any clamping
            self._emit()

    def _on_out_changed(self, spin):
        if self._loading or not spin_edited(spin):
            return
        index = self.widget.get_selected()
        if index is None:
            return
        x, _y = self.widget.get_selected_point()
        if self.widget.move_point(index, x, round(spin.get_value())):
            self.widget.queue_draw()
            self._sync_spins(sender=spin)
            self._emit()

    def _sync_spins(self, sender=None):
        """Point the in/out entry at the selected point (no emit).

        ``sender`` is the box whose own handler is running: it is not
        written back when it already shows the point's value
        (:func:`load_spin`).
        """
        self._loading = True
        try:
            point = self.widget.get_selected_point()
            if point is None:
                self.in_spin.set_sensitive(False)
                self.out_spin.set_sensitive(False)
                load_spin(self.in_spin, 0)
                load_spin(self.out_spin, 0)
            else:
                self.in_spin.set_sensitive(True)
                self.out_spin.set_sensitive(True)
                load_spin(self.in_spin, point[0], sender)
                load_spin(self.out_spin, point[1], sender)
        finally:
            self._loading = False
