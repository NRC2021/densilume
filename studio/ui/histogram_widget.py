"""Histogram + levels widget for the preview window (issues #55, #77).

Shows the histograms of one image region (the selected exposure's
preview crop) as an alpha-blended overlay with draggable
black / mid / white level markers. Issue #77 (PAR-10) adds the pro
views: a channel selector (``rgb`` overlay / ``red`` / ``green`` /
``blue`` / ``luma``), a stacked layout that draws R, G and B as three
separate rows, and markers per SELECTED channel — a channel with its
own levels shows those; otherwise the markers show (and drag) the
master levels.

Rendering note (same verified fact as ``studio/ui/preview_canvas``):
this system's PyGObject lacks the cairo foreign-struct converter (no
python3-gi-cairo), so ``Gtk.DrawingArea`` + ``set_draw_func`` dies
with "Couldn't find foreign struct converter for 'cairo.Context'".
This widget therefore renders with the GTK4-native snapshot API
(``do_snapshot`` + ``Gtk.Snapshot`` ``append_color``) — NO cairo
anywhere.

Headless-testing seams (covered by tests/test_histogram_widget.py):

- the module-level pure helpers ``histogram_to_points`` and
  ``clamp_levels`` (no display, no widget; ``clamp_levels`` now lives
  in ``studio/adjust.py`` and is re-exported here, issue #71);
- the widget's state methods (``set_source``/``set_levels``/
  ``get_levels``/``set_channel``/``set_stacked``/
  ``set_channel_levels``) are plain Python and need no realized
  window.

Honesty note (ADR-0006): this is a plain pixel histogram of whatever
image region it is fed; it reads no hardware data of any kind.

Issue: https://github.com/NRC2021/densilume/issues/55
Issue: https://github.com/NRC2021/densilume/issues/77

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
from ..adjust import clamp_levels  # moved to adjust (issue #71); re-exported

#: Widget size request (the histogram fills whatever it is given).
HISTOGRAM_WIDTH = 256
HISTOGRAM_HEIGHT = 120

#: How close a click must be to a level marker to grab it, in widget px.
MARKER_GRAB_PX = 12.0

#: Width of a level marker line, in widget px.
MARKER_WIDTH = 2.0

#: Alpha of one channel's histogram bars (the R/G/B overlay).
CHANNEL_ALPHA = 0.5

#: The selectable histogram views (issue #77): the RGB overlay, one
#: channel on its own, or luma (Rec.601 integer approximation).
CHANNEL_VIEWS = ("rgb", "red", "green", "blue", "luma")

#: The three channel-count keys, in R/G/B order (issue #77).
CHANNEL_KEYS = ("red", "green", "blue")

#: Per-channel bar colors (R, G, B, alpha) — fixed, theme-independent.
CHANNEL_COLORS = {
    "red": (1.0, 0.25, 0.25, CHANNEL_ALPHA),
    "green": (0.25, 1.0, 0.25, CHANNEL_ALPHA),
    "blue": (0.3, 0.45, 1.0, CHANNEL_ALPHA),
}

#: Solid (alpha 1.0) bar colors for the SINGLE-channel views and the
#: neutral grey of the luma view (issue #77).
SOLID_COLORS = {
    "red": (1.0, 0.25, 0.25, 1.0),
    "green": (0.25, 1.0, 0.25, 1.0),
    "blue": (0.3, 0.45, 1.0, 1.0),
    "luma": (0.85, 0.85, 0.85, 1.0),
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


def _mid_to_fraction(mid):
    """Gamma 0.1..10.0 -> marker position 0.0..1.0 (1.0 gamma at 0.5)."""
    return (1.0 - math.log10(min(max(float(mid), MID_MIN), MID_MAX))) / 2.0


def _fraction_to_mid(fraction):
    """Marker position 0.0..1.0 -> gamma 0.1..10.0 (inverse of above)."""
    clamped = min(max(float(fraction), 0.0), 1.0)
    return min(max(10.0 ** (1.0 - 2.0 * clamped), MID_MIN), MID_MAX)


class HistogramWidget(Gtk.Widget):
    """Histogram with draggable black/mid/white level markers (issues #55, #77).

    State: the per-channel bucket counts (``set_source`` with a
    ``PIL.Image`` or None), the master ``levels`` tuple
    (``set_levels`` / ``get_levels``), the selected channel view
    (``set_channel``), the stacked-layout flag (``set_stacked``) and
    the per-channel levels (``set_channel_levels`` /
    ``get_channel_levels`` — None means "follow the master levels").

    The markers show and edit the ACTIVE levels: the selected
    channel's own triple when it has one, otherwise the master values
    (always the master in the ``rgb`` and ``luma`` views). Dragging a
    marker fires ``on_levels_changed(black, mid, white)`` with clamped
    values on every drag update — plain callable or None, three
    arguments (the tests and the tool pin that shape). The widget
    renders with the GTK4 snapshot API (never cairo) and draws only
    inside its own bounds.
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_size_request(HISTOGRAM_WIDTH, HISTOGRAM_HEIGHT)
        self._counts = None            # (red, green, blue) bucket lists
        self._luma = None              # luma bucket list (issue #77)
        self._levels = (0, 1.0, 255)   # master levels
        self._channel = "rgb"          # one of CHANNEL_VIEWS (issue #77)
        self._stacked = False          # stacked R/G/B rows (issue #77)
        self._channel_levels = {       # None = follow the master (issue #77)
            "red": None, "green": None, "blue": None,
        }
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
        """Show the R/G/B and luma histograms of ``image`` (PIL or None)."""
        self.set_counts(adjust.histogram(image) if image is not None else None)

    def set_counts(self, histogram):
        """Show counts already made: ``adjust.histogram``'s dict, or None.

        The Edit pane counts its full-size file on a worker thread and
        hands the counts here, so the GTK thread never walks the pixels
        (issue #352).
        """
        if histogram is None:
            self._counts = None
            self._luma = None
        else:
            self._counts = (histogram["red"], histogram["green"], histogram["blue"])
            self._luma = histogram["luma"]
        self.queue_draw()

    def get_counts(self):
        """The counts shown, as ``adjust.histogram`` gives them, or None."""
        if self._counts is None:
            return None
        red, green, blue = self._counts
        return {"red": red, "green": green, "blue": blue, "luma": self._luma}

    def set_levels(self, black, mid, white):
        """Move the MASTER markers to the clamped levels (no hook fire).

        Per-channel levels are not touched — use
        :meth:`set_channel_levels` for those.
        """
        self._levels = clamp_levels(black, mid, white)
        self.queue_draw()

    def get_levels(self):
        """The master ``(black, mid, white)`` (not the active channel's)."""
        return self._levels

    def set_channel(self, channel):
        """Select the histogram view; ValueError on an unknown name.

        One of :data:`CHANNEL_VIEWS`: ``rgb`` (the overlay), ``red``,
        ``green``, ``blue`` (one channel alone) or ``luma``.
        """
        if channel not in CHANNEL_VIEWS:
            raise ValueError(
                f"channel must be one of {', '.join(CHANNEL_VIEWS)}, "
                f"got {channel!r}"
            )
        self._channel = channel
        self.queue_draw()

    def get_channel(self):
        return self._channel

    def set_stacked(self, stacked):
        """True: draw R, G and B as three stacked rows (issue #77).

        The stacked layout applies to the ``rgb`` view; a single
        channel or luma fills the plot either way. Raises ValueError
        on a non-bool.
        """
        if not isinstance(stacked, bool):
            raise ValueError(f"stacked must be a bool, got {stacked!r}")
        self._stacked = stacked
        self.queue_draw()

    def get_stacked(self):
        return self._stacked

    def set_channel_levels(self, levels):
        """Install the per-channel levels (issue #77); None clears them.

        ``levels`` is None or a dict keyed ``"red"``/``"green"``/
        ``"blue"`` (a missing key clears that channel); each value is
        None ("follow the master levels") or a ``(black, mid, white)``
        triple clamped like :meth:`set_levels`. Raises ValueError on a
        malformed dict, an unknown key or a bad triple. Does not fire
        the hook.
        """
        if levels is None:
            levels = {}
        if not isinstance(levels, dict):
            raise ValueError(
                f"channel levels must be a dict or None, got {levels!r}"
            )
        unknown = sorted(str(key) for key in levels if key not in CHANNEL_KEYS)
        if unknown:
            raise ValueError(f"unknown channel(s): {', '.join(unknown)}")
        normalised = {key: None for key in CHANNEL_KEYS}
        for key, value in levels.items():
            if value is None:
                continue
            if not isinstance(value, (list, tuple)) or len(value) != 3:
                raise ValueError(
                    f"{key} levels must be None or (black, mid, white), "
                    f"got {value!r}"
                )
            normalised[key] = clamp_levels(*value)
        self._channel_levels = normalised
        self.queue_draw()

    def get_channel_levels(self):
        """A copy of the per-channel levels (None = follow the master)."""
        return dict(self._channel_levels)

    def get_active_levels(self):
        """The levels the markers show and edit for the current view.

        The selected channel's own triple when it has one, otherwise
        the master values (always the master in the ``rgb`` and
        ``luma`` views).
        """
        if self._channel in CHANNEL_KEYS:
            triple = self._channel_levels.get(self._channel)
            if triple is not None:
                return triple
        return self._levels

    # --- marker dragging --------------------------------------------------

    def _marker_xs(self):
        width = max(self.get_width(), HISTOGRAM_WIDTH)
        black, mid, white = self.get_active_levels()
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
        black, mid, white = self.get_active_levels()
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
        clamped = clamp_levels(black, mid, white)
        if self._channel in CHANNEL_KEYS:
            # An explicit drag edits the SELECTED channel (issue #77);
            # it materialises the override from the master values.
            self._channel_levels[self._channel] = clamped
        else:
            self._levels = clamped
        self.queue_draw()
        if self.on_levels_changed is not None:
            self.on_levels_changed(*clamped)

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
            bar_w = width / 256.0
            if self._channel == "rgb" and self._stacked:
                # Stacked view (issue #77): R, G and B as three rows,
                # each scaled to its own peak inside its own band.
                band_h = height / 3.0
                for band, (name, counts) in enumerate(
                    zip(CHANNEL_KEYS, self._counts)
                ):
                    rgba = Gdk.RGBA(*CHANNEL_COLORS[name])
                    top = band * band_h
                    for index, (_x, y) in enumerate(
                        histogram_to_points(counts, width, band_h)
                    ):
                        rect = Graphene.Rect().init(
                            index * bar_w, top + y, bar_w, band_h - y
                        )
                        snapshot.append_color(rgba, rect)
            elif self._channel == "rgb":
                # The alpha-blended R/G/B overlay (issue #55, unchanged).
                for name, counts in zip(CHANNEL_KEYS, self._counts):
                    rgba = Gdk.RGBA(*CHANNEL_COLORS[name])
                    for index, (_x, y) in enumerate(
                        histogram_to_points(counts, width, height)
                    ):
                        rect = Graphene.Rect().init(
                            index * bar_w, y, bar_w, float(height) - y
                        )
                        snapshot.append_color(rgba, rect)
            else:
                # One channel alone, or luma (issue #77): solid color,
                # full plot height.
                if self._channel == "luma":
                    counts, color = self._luma, SOLID_COLORS["luma"]
                else:
                    counts = self._counts[CHANNEL_KEYS.index(self._channel)]
                    color = SOLID_COLORS[self._channel]
                if counts is not None:
                    rgba = Gdk.RGBA(*color)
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
