"""Histogram + levels widget for the preview window (issue #55).

Shows the R/G/B histograms of one image region (the selected
exposure's preview crop) as an alpha-blended overlay with draggable
black / mid / white level markers. The window stores the marker
values into the exposure's ``levels`` tuple and applies them at scan
time through ``studio/adjust.levels``.

Rendering note (same verified fact as ``studio/ui/preview_canvas``):
this system's PyGObject lacks the cairo foreign-struct converter (no
python3-gi-cairo), so ``Gtk.DrawingArea`` + ``set_draw_func`` dies
with "Couldn't find foreign struct converter for 'cairo.Context'".
This widget therefore renders with the GTK4-native snapshot API
(``do_snapshot`` + ``Gtk.Snapshot`` ``append_color``) — NO cairo
anywhere.

Headless-testing seams (covered by tests/test_histogram_widget.py):

- the module-level pure helpers ``histogram_to_points`` and
  ``clamp_levels`` (no display, no widget);
- the widget's state methods (``set_source``/``set_levels``/
  ``get_levels``) are plain Python and need no realized window.

Honesty note (ADR-0006): this is a plain pixel histogram of whatever
image region it is fed; it reads no hardware data of any kind.

Issue: https://github.com/NRC2021/pickle-negatives/issues/55

Run from the repo root:

    python3 -m unittest tests.test_histogram_widget -v
"""

import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")

from gi.repository import Gdk, Graphene, Gtk

from .. import adjust

#: Widget size request (the histogram fills whatever it is given).
HISTOGRAM_WIDTH = 256
HISTOGRAM_HEIGHT = 120

#: How close a click must be to a level marker to grab it, in widget px.
MARKER_GRAB_PX = 12.0

#: Width of a level marker line, in widget px.
MARKER_WIDTH = 2.0

#: Alpha of one channel's histogram bars (the R/G/B overlay).
CHANNEL_ALPHA = 0.5

#: Per-channel bar colors (R, G, B, alpha) — fixed, theme-independent.
CHANNEL_COLORS = {
    "red": (1.0, 0.25, 0.25, CHANNEL_ALPHA),
    "green": (0.25, 1.0, 0.25, CHANNEL_ALPHA),
    "blue": (0.3, 0.45, 1.0, CHANNEL_ALPHA),
}

#: Level marker colors: black point, mid (gamma), white point.
MARKER_COLORS = {
    "black": (0.35, 0.75, 1.0, 1.0),
    "mid": (1.0, 1.0, 1.0, 0.95),
    "white": (1.0, 0.8, 0.25, 1.0),
}

#: Plot background behind the histograms.
BACKGROUND_COLOR = (0.15, 0.15, 0.18, 1.0)

#: Mid-level gamma limits — the same contract as ``adjust.levels``.
MID_MIN = 0.1
MID_MAX = 10.0


# --- pure helpers (headless-tested) ---------------------------------------


def histogram_to_points(counts, width, height):
    """Scale 256 bucket counts to widget-px points.

    ``counts`` is any non-empty sequence of finite, non-negative
    numbers (one count per bucket — ``adjust.histogram`` returns 256),
    ``width``/``height`` the plot area in px. Returns one ``(x, y)``
    tuple per bucket: bucket 0 sits at ``x = 0.0`` and the last bucket
    at ``x = width``; ``y`` is the bar top — ``height`` for an empty
    bucket and ``0.0`` for the bucket with the largest count. An
    all-zero histogram maps every point to ``y = height``.
    Raises ValueError on invalid input.
    """
    try:
        values = [float(c) for c in counts]
    except (TypeError, ValueError):
        raise ValueError(f"counts must be a numeric sequence, got {counts!r}") from None
    if not values:
        raise ValueError("counts must not be empty")
    for value in values:
        if not math.isfinite(value) or value < 0.0:
            raise ValueError(
                f"counts must be finite and >= 0, got {counts!r}"
            )
    w = float(width)
    h = float(height)
    if not (math.isfinite(w) and math.isfinite(h)) or w < 0.0 or h < 0.0:
        raise ValueError(
            f"width/height must be finite and >= 0, got ({width!r}, {height!r})"
        )

    n = len(values)
    peak = max(values)
    points = []
    for index, value in enumerate(values):
        x = index * w / (n - 1) if n > 1 else 0.0
        y = h if peak <= 0.0 else h - (value / peak) * h
        points.append((x, y))
    return points


def clamp_levels(black, mid, white):
    """Clamp levels to the ``adjust.levels`` input contract.

    Returns ``(black, mid, white)`` as ``(int, float, int)`` with
    black/white ints in 0..255 and ``black < white``, and the mid
    gamma in 0.1..10.0. Out-of-range values clamp: black into 0..254,
    white into 1..255 (pulled to ``black + 1`` when it would not stay
    above black), mid into 0.1..10.0. Raises ValueError on
    non-numeric or non-finite input.
    """
    try:
        black_f = float(black)
        mid_f = float(mid)
        white_f = float(white)
    except (TypeError, ValueError):
        raise ValueError(
            f"levels must be numeric, got ({black!r}, {mid!r}, {white!r})"
        ) from None
    for name, value in (("black", black_f), ("mid", mid_f), ("white", white_f)):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite, got {value!r}")

    black_i = min(max(int(round(black_f)), 0), 254)
    white_i = min(max(int(round(white_f)), 1), 255)
    if white_i <= black_i:
        white_i = black_i + 1
    mid_v = min(max(mid_f, MID_MIN), MID_MAX)
    return (black_i, mid_v, white_i)


def _mid_to_fraction(mid):
    """Gamma 0.1..10.0 -> marker position 0.0..1.0 (1.0 gamma at 0.5)."""
    return (1.0 - math.log10(min(max(float(mid), MID_MIN), MID_MAX))) / 2.0


def _fraction_to_mid(fraction):
    """Marker position 0.0..1.0 -> gamma 0.1..10.0 (inverse of above)."""
    clamped = min(max(float(fraction), 0.0), 1.0)
    return min(max(10.0 ** (1.0 - 2.0 * clamped), MID_MIN), MID_MAX)


class HistogramWidget(Gtk.Widget):
    """R/G/B histogram with draggable black/mid/white level markers.

    State: the per-channel bucket counts (``set_source`` with a
    ``PIL.Image`` or None) and the current ``levels`` tuple
    (``set_levels`` / ``get_levels``). Dragging a marker fires
    ``on_levels_changed(black, mid, white)`` with clamped values on
    every drag update — plain callable or None. The widget renders
    with the GTK4 snapshot API (never cairo) and draws only inside its
    own bounds.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_size_request(HISTOGRAM_WIDTH, HISTOGRAM_HEIGHT)
        self._counts = None            # (red, green, blue) bucket lists
        self._levels = (0, 1.0, 255)
        self._drag_marker = None       # None | "black" | "mid" | "white"
        self._drag_start_x = 0.0

        self.on_levels_changed = None

        drag = Gtk.GestureDrag()
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        self.add_controller(drag)

    # --- state ------------------------------------------------------------

    def set_source(self, image):
        """Show the R/G/B histograms of ``image`` (a PIL image or None)."""
        if image is None:
            self._counts = None
        else:
            hist = adjust.histogram(image)
            self._counts = (hist["red"], hist["green"], hist["blue"])
        self.queue_draw()

    def set_levels(self, black, mid, white):
        """Move the markers to the clamped levels (does not fire the hook)."""
        self._levels = clamp_levels(black, mid, white)
        self.queue_draw()

    def get_levels(self):
        return self._levels

    # --- marker dragging --------------------------------------------------

    def _marker_xs(self):
        width = max(self.get_width(), HISTOGRAM_WIDTH)
        black, mid, white = self._levels
        return {
            "black": black / 255.0 * width,
            "mid": _mid_to_fraction(mid) * width,
            "white": white / 255.0 * width,
        }

    def _marker_at(self, x):
        xs = self._marker_xs()
        for name in ("black", "white", "mid"):
            if abs(float(x) - xs[name]) <= MARKER_GRAB_PX:
                return name
        return None

    def _on_drag_begin(self, gesture, x, y):
        self._drag_marker = self._marker_at(x)
        self._drag_start_x = float(x)

    def _on_drag_update(self, gesture, dx, dy):
        if self._drag_marker is None:
            return
        x = self._drag_start_x + float(dx)
        width = max(self.get_width(), HISTOGRAM_WIDTH)
        black, mid, white = self._levels
        if self._drag_marker == "black":
            # The dragged marker clamps below the white point.
            black = min(
                int(round(min(max(x / width, 0.0), 1.0) * 255)), white - 1
            )
        elif self._drag_marker == "white":
            white = max(
                int(round(min(max(x / width, 0.0), 1.0) * 255)), black + 1
            )
        else:
            mid = _fraction_to_mid(x / width)
        self._levels = clamp_levels(black, mid, white)
        self.queue_draw()
        if self.on_levels_changed is not None:
            self.on_levels_changed(*self._levels)

    # --- rendering (GTK4 snapshot API; never cairo) -----------------------

    def do_snapshot(self, snapshot):
        width = self.get_width()
        height = self.get_height()
        if width <= 0 or height <= 0:
            return

        bounds = Graphene.Rect().init(0.0, 0.0, float(width), float(height))
        snapshot.push_clip(bounds)
        snapshot.append_color(Gdk.RGBA(*BACKGROUND_COLOR), bounds)

        if self._counts is not None:
            names = ("red", "green", "blue")
            bar_w = width / 256.0
            for channel, counts in zip(names, self._counts):
                rgba = Gdk.RGBA(*CHANNEL_COLORS[channel])
                for index, (_x, y) in enumerate(
                    histogram_to_points(counts, width, height)
                ):
                    rect = Graphene.Rect().init(
                        index * bar_w, y, bar_w, float(height) - y
                    )
                    snapshot.append_color(rgba, rect)

        for name, x in self._marker_xs().items():
            rect = Graphene.Rect().init(
                x - MARKER_WIDTH / 2.0, 0.0, MARKER_WIDTH, float(height)
            )
            snapshot.append_color(Gdk.RGBA(*MARKER_COLORS[name]), rect)

        snapshot.pop()
