"""Zoomable, hand-boxable preview canvas (issues #46 and #55).

The canvas is where the owner draws a square around each exposure,
zooms into each one and pans around the preview. Since issue #55
(ADR-0009 amends ADR-0008) the canvas lives in the separate
SilverFast-style preview window (``studio/ui/preview_window.py``),
which also owns the page flow: preview scan landing, detection,
per-exposure settings and the per-exposure scan session. This module
is the canvas widget plus its pure geometry helpers only.

Honesty rules (ADR-0006/0007/0008, same as every other pane):

- The preview file (``~/.cache/densilume/preview.tiff``) is a
  DISPOSABLE preview, not an original scan; it is rewritten on every
  Preview click. Exposure scans and every pass/merge/depth product are
  NEW files; nothing captured is ever modified in place.
- Geometry is stored in PREVIEW PIXELS and mapped to millimetres with
  the per-axis effective DPI computed by ``acquire.preview_scan`` v2 —
  the TIFF dpi tag is never trusted (v1's single-dpi mapping bug).
- Capture is 8-bit (verified V550/epkowa limit); multi-pass is
  brightness-shifted capture aligned and merged in SOFTWARE.

Rendering note (verified fact): this system's PyGObject lacks the
cairo foreign-struct converter (no python3-gi-cairo), so
``Gtk.DrawingArea`` + ``set_draw_func`` dies with "Couldn't find
foreign struct converter for 'cairo.Context'". The canvas therefore
renders with the GTK4-native snapshot API (``do_snapshot`` +
``Gtk.Snapshot`` ``append_texture``/``append_color``/``append_border``)
— the same technique the old ``preview_dialog.FrameOverlay`` used.
No cairo anywhere.

Headless-testing seams (covered by tests/test_preview_canvas.py and
tests/test_preview_canvas_seams.py):

- the module-level pure functions ``px_to_mm_v2``,
  ``mm_to_scan_area_v2``, ``hit_test_exposures``, ``hit_test_handles``,
  ``rubber_band``, ``zoom_at_cursor``, ``format_exposure_label`` and
  the ``widget_to_preview``/``preview_to_widget`` transform helpers;
- the exposure lifecycle (add/move/resize/remove/select) is plain
  methods on the widget and needs no realized window;
- the issue #75 extension seams: the ``"custom"`` tool's handler
  dispatch (``set_custom_handler``) and the tool marks
  (``set_marks``/``clear_marks``), drawn as circle outlines with
  ``Gsk`` rounded-rect borders — never cairo;
- the canvas never talks to the scanner: the page owns every
  ``acquire`` call and tests stub them.

Issue: https://github.com/NRC2021/densilume/issues/46
Issue: https://github.com/NRC2021/densilume/issues/75
Issue: https://github.com/NRC2021/densilume/issues/81 (densitometer
points: ``set_measure_points``, a separate layer drawn above the marks)

Run from the repo root:

    python3 -m unittest tests.test_preview_canvas -v
    python3 -m unittest tests.test_preview_canvas_seams -v
"""

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")

from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk

#: Disposable preview cache location. The preview is NOT an original
#: scan; it is rewritten on every Preview click.
PREVIEW_DIR = Path.home() / ".cache" / "densilume"
PREVIEW_FILE = PREVIEW_DIR / "preview.tiff"

#: mm per inch — the px<->mm conversions below.
MM_PER_INCH = 25.4

#: Interactive zoom limits (wheel, buttons). MIN_ZOOM is small enough
#: that a full-TPU preview (e.g. 1072x3815 px) can actually FIT the
#: widget — the old 0.2 floor made such previews free-float over the
#: rest of the UI (issue #55's "free-floating preview" complaint).
MIN_ZOOM = 0.02
MAX_ZOOM = 8.0

#: Zoom factor per wheel tick / zoom-button press.
ZOOM_STEP = 1.25

#: Corner handles of the selected exposure: ~8 px squares in WIDGET
#: px (constant on screen regardless of zoom) with a matching hit
#: radius; the hit test converts the radius to preview px.
HANDLE_PX = 8.0
HANDLE_HIT_PX = 10.0

#: Smallest exposure box, in preview px (resize guard).
MIN_EXPOSURE_PX = 8.0

#: A rubber-band drag must move at least this many WIDGET px on both
#: axes before it creates an Exposure (smaller = a click).
BAND_MIN_PX = 3.0

#: Tool modes (issue #55) and the cursor each one shows when the
#: widget is realized: draw boxes, pan the view, pick a pixel, or
#: drive the issue #75 "custom" handler (cursor crosshair).
TOOL_MODES = ("draw", "pan", "pick", "custom")
TOOL_CURSORS = {
    "draw": "default",
    "pan": "grab",
    "pick": "crosshair",
    "custom": "crosshair",
}

#: Selection fill/border colors, matching the libadwaita accent.
SELECTED_FILL = (53 / 255.0, 132 / 255.0, 225 / 255.0, 0.35)
SELECTED_BORDER = (53 / 255.0, 132 / 255.0, 225 / 255.0, 1.0)
UNSELECTED_BORDER = (0.5, 0.5, 0.5, 1.0)
BAND_BORDER = (53 / 255.0, 132 / 255.0, 225 / 255.0, 1.0)

#: Tool marks (issue #75) and their outline colors: a "brush" mark is
#: a stroke point (the accent), a "source" mark its clone source
#: (amber). Drawn as circle outlines in WIDGET px thickness.
MARK_KINDS = ("brush", "source")
MARK_BORDER_COLORS = {
    "brush": SELECTED_BORDER,
    "source": (246 / 255.0, 193 / 255.0, 7 / 255.0, 1.0),
}
MARK_LINE_PX = 2.0

#: Neutral-point markers (issue #80): numbered pins drawn above
#: everything else, in WIDGET px so they stay the same size at any
#: zoom. A press within ``PIN_HIT_PX`` of a pin grabs it (every tool
#: except "custom"); dragging moves it and ``on_pin_moved`` fires once,
#: at the end of the drag. The pointer must first travel more than
#: ``PIN_DRAG_THRESHOLD_PX`` widget px from the press: a smaller wobble
#: leaves the pin where it was and the press stays a click (Luz, #163
#: review: a 1 px wobble used to move the marker instead of picking).
PIN_RADIUS_PX = 7.0
PIN_HIT_PX = 10.0
PIN_DRAG_THRESHOLD_PX = 4.0

#: A pick-tool press that travels more than this many widget px is a
#: drag and picks nothing; within it the press is a click and picks the
#: spot where it was pressed (the same rule as ``PIN_DRAG_THRESHOLD_PX``).
PICK_CLICK_SLOP_PX = PIN_DRAG_THRESHOLD_PX
PIN_BORDER = (1.0, 1.0, 1.0, 1.0)
PIN_SHADOW = (0.0, 0.0, 0.0, 0.85)
PIN_DOT_PX = 3.0

#: Fallback canvas size when the widget has no allocation yet (tests,
#: pre-layout fit) — mirrors the widget's size request.
FALLBACK_WIDTH = 240
FALLBACK_HEIGHT = 400


# --- pure geometry helpers (headless-tested) -------------------------------


def px_to_mm_v2(box, dpi_x, dpi_y):
    """Preview-pixel box to millimetres, PER AXIS (issue #46).

    ``box`` is ``(x0, y0, x1, y1)`` in preview pixels (a dict with
    those keys is accepted too — the shape ``framedetect`` returns).
    ``dpi_x`` maps the x axis and ``dpi_y`` the y axis:

        mm = px * 25.4 / dpi

    This is the v2 fix for the v1 bug: one dpi value must never map
    both axes (epkowa's preview mode delivers ~200x320 dpi on the
    flatbed and ~300x320 on the TPU). Returns ``(left, top, width,
    height)`` in mm.
    """
    x0, y0, x1, y1 = _unpack_box(box)
    xdpi = float(dpi_x)
    ydpi = float(dpi_y)
    if xdpi <= 0 or ydpi <= 0:
        raise ValueError(f"dpi values must be positive, got ({dpi_x!r}, {dpi_y!r})")

    def mm(value, axis_dpi):
        return float(value) * MM_PER_INCH / axis_dpi

    left = mm(x0, xdpi)
    top = mm(y0, ydpi)
    width = mm(x1 - x0, xdpi)
    height = mm(y1 - y0, ydpi)
    return (left, top, width, height)


def mm_to_scan_area_v2(mm_box, bounds):
    """Clamp an mm box into the scan-area bounds; return clean floats.

    ``bounds`` is ``(max_x_mm, max_y_mm)`` — the source-aware scan
    area from ``acquire`` (``PLATEN_MAX_X_MM``/``PLATEN_MAX_Y_MM`` for
    the flatbed, ``TPU_MAX_X_MM``/``TPU_MAX_Y_MM`` for the
    Transparency Unit) at the origin (0, 0). Slightly-out boxes are
    pulled into bounds; the result is ``(left, top, width, height)``
    of floats.
    """
    left, top, width, height = (float(v) for v in mm_box)
    max_x, max_y = (float(v) for v in bounds)
    c_left = min(max(left, 0.0), max_x)
    c_top = min(max(top, 0.0), max_y)
    c_right = min(max(left + width, 0.0), max_x)
    c_bottom = min(max(top + height, 0.0), max_y)
    return (c_left, c_top, c_right - c_left, c_bottom - c_top)


def hit_test_exposures(exposures, x, y):
    """Index of the topmost exposure containing the preview-px point.

    Every edge and corner counts as inside (inclusive bounds — the
    owner is clicking hand-drawn boxes, forgiving edges matter).
    "Topmost" is the LAST exposure in list order: exposures are
    painted in list order, so the most recent one sits on top and
    wins when boxes overlap. Returns ``None`` when no exposure
    contains the point.
    """
    for index in range(len(exposures) - 1, -1, -1):
        x0, y0, x1, y1 = exposures[index]["px"]
        if x0 <= x <= x1 and y0 <= y <= y1:
            return index
    return None


def hit_test_handles(exposure, x, y, radius):
    """Corner handle under the preview-px point, or None.

    Returns ``"nw"``, ``"ne"``, ``"sw"`` or ``"se"`` when ``(x, y)``
    is within ``radius`` px (euclidean) of that corner of
    ``exposure["px"]``, else ``None``. Corners are checked nw, ne,
    sw, se, so a point in range of two handles resolves to the first.
    """
    x0, y0, x1, y1 = exposure["px"]
    corners = {
        "nw": (x0, y0),
        "ne": (x1, y0),
        "sw": (x0, y1),
        "se": (x1, y1),
    }
    for name in ("nw", "ne", "sw", "se"):
        cx, cy = corners[name]
        dx = float(x) - float(cx)
        dy = float(y) - float(cy)
        if (dx * dx + dy * dy) <= float(radius) ** 2:
            return name
    return None


def rubber_band(a, b):
    """Normalize two drag points into ``(x0, y0, x1, y1)``.

    Handles negative width/height: the result always has
    ``x0 <= x1`` and ``y0 <= y1``.
    """
    ax, ay = float(a[0]), float(a[1])
    bx, by = float(b[0]), float(b[1])
    return (min(ax, bx), min(ay, by), max(ax, bx), max(ay, by))


def zoom_at_cursor(old_zoom, pan, cursor, factor):
    """Zoom by ``factor`` keeping the image point under ``cursor``.

    ``pan`` and ``cursor`` are ``(x, y)`` pairs in WIDGET px; the
    canvas transform is ``widget = preview * zoom + pan``. Returns
    ``(new_zoom, (new_pan_x, new_pan_y))`` with the zoom clamped to
    ``MIN_ZOOM .. MAX_ZOOM``. The image point that sat under
    ``cursor`` maps to the same widget point afterwards.
    """
    old_zoom = float(old_zoom)
    if old_zoom <= 0:
        raise ValueError(f"old_zoom must be positive, got {old_zoom!r}")
    new_zoom = min(max(old_zoom * float(factor), MIN_ZOOM), MAX_ZOOM)
    image_x, image_y = widget_to_preview(cursor, old_zoom, pan)
    new_pan = (
        float(cursor[0]) - image_x * new_zoom,
        float(cursor[1]) - image_y * new_zoom,
    )
    return (new_zoom, new_pan)


def format_exposure_label(index, mm_box):
    """Checklist title for one exposure: "Exposure 1 — 36.5 × 24.0 mm".

    The owner's vocabulary: an **Exposure**, not a Frame.
    """
    _left, _top, width, height = mm_box
    return f"Exposure {index} — {width:.1f} × {height:.1f} mm"


def preview_to_widget(point, zoom, pan):
    """Preview-px point -> widget-px point (``widget = px * zoom + pan``)."""
    return (
        float(point[0]) * float(zoom) + float(pan[0]),
        float(point[1]) * float(zoom) + float(pan[1]),
    )


COMPARE_MODES = ("after", "before", "split")


def pil_to_texture(image):
    """Convert a PIL image to an RGB ``Gdk.MemoryTexture`` without a temp file."""
    rgb = image.convert("RGB") if image.mode != "RGB" else image
    width, height = rgb.size
    return Gdk.MemoryTexture.new(
        width,
        height,
        Gdk.MemoryFormat.R8G8B8,
        GLib.Bytes.new(rgb.tobytes()),
        width * 3,
    )


def compare_layout(px_box, zoom, pan, mode):
    """Widget-space placement of the live overlay. Pure; ValueError on an unknown mode.

    "before" -> None. "after" -> {"image": r, "clip": r, "divider": None} where r is the
    box as (x, y, w, h). "split" -> {"image": r, "clip": right half of r,
    "divider": x of the box's vertical centre}.
    """
    if mode not in COMPARE_MODES:
        raise ValueError(f"compare mode must be one of {COMPARE_MODES}, got {mode!r}")
    if mode == "before":
        return None
    x, y = preview_to_widget((px_box[0], px_box[1]), zoom, pan)
    x1, y1 = preview_to_widget((px_box[2], px_box[3]), zoom, pan)
    rect = (x, y, x1 - x, y1 - y)
    if mode == "after":
        return {"image": rect, "clip": rect, "divider": None}
    divider = x + (x1 - x) / 2.0
    clip = (divider, y, x1 - divider, y1 - y)
    return {"image": rect, "clip": clip, "divider": divider}


def widget_to_preview(point, zoom, pan):
    """Widget-px point -> preview-px point (the inverse transform)."""
    zoom = float(zoom)
    if zoom <= 0:
        raise ValueError(f"zoom must be positive, got {zoom!r}")
    return (
        (float(point[0]) - float(pan[0])) / zoom,
        (float(point[1]) - float(pan[1])) / zoom,
    )


def _unpack_box(box):
    """Accept ``(x0, y0, x1, y1)`` or a ``{"x0", ...}`` dict."""
    if isinstance(box, dict):
        return (box["x0"], box["y0"], box["x1"], box["y1"])
    x0, y0, x1, y1 = box
    return (x0, y0, x1, y1)


class PreviewCanvas(Gtk.Widget):
    """Zoomable, hand-boxable preview image (issue #46).

    State (all geometry in preview px):

    - the preview image (a ``Gdk.Texture``) and its pixel size;
    - the per-axis effective dpi used for every px -> mm mapping;
    - zoom and pan (``widget = preview * zoom + pan``);
    - ``exposures``: a list of dicts
      ``{"px": (x0, y0, x1, y1), "mm": (l, t, w, h), "checked": bool,
      "brightness": int, "contrast": int, "multipass": None|int}``
      where ``multipass`` is the extra-pass brightness offset (None =
      single pass). ``brightness``/``contrast``/``multipass`` are
      RUNTIME state edited by the page's per-exposure controls; this
      widget only stores and reports them.
    - the selected index (or None), the active rubber band, and the
      grab mode (``None | "pan" | "move" | "nw" | "ne" | "sw" |
      "se" | "band" | "pick" | "custom"``).

    Interaction (issue #55 — the active tool selects the left-button
    behavior; ``set_tool("draw"|"pan"|"pick"|"custom")``, default
    ``"draw"``):

    - draw tool: left-drag on empty space draws a rubber band;
      released at >= ``BAND_MIN_PX`` widget px on both axes it creates
      a new Exposure (clamped to the image bounds), selected. Escape
      cancels the band. Left-drag inside an exposure moves it
      (clamped to the image); the selected exposure's corner handles
      resize from that corner (minimum ``MIN_EXPOSURE_PX``); left-click
      selects an exposure (click on empty deselects); double-click
      zooms to fit that exposure; the Delete key removes the selected
      exposure.
    - pan tool: left-drag pans (no Ctrl or middle button required;
      Ctrl+left-drag pans in the draw and pick tools, and middle-drag
      pans in every tool).
    - pick tool: left-click fires ``on_pick(x, y)`` ONCE with the
      PREVIEW-px point where it was pressed; no box is drawn and no
      selection changes. A press that travels more than
      ``PICK_CLICK_SLOP_PX`` widget px is a drag and picks nothing.
      GTK emits drag-end for every press, a click with no movement
      included, and runs the drag gesture before the click gesture, so
      drag-end normally comes before ``released``: both deliver the
      pick through ``_finish_pick``, and the first one wins. While
      ``on_pick`` runs, ``pick_state`` holds the modifier keys the
      press carried (issue #81).
    - custom tool (issue #75): the primary button drives the handler
      installed with ``set_custom_handler`` — ``press(x, y, state)``,
      ``drag(x, y)`` and ``release(x, y)``, all PREVIEW-px — and
      nothing else happens: no exposure editing, no pan. A handler
      missing one of those methods is skipped silently. Middle-drag
      pan and scroll zoom keep working, and ``on_motion`` still fires.
    - neutral-point pins (issue #80, ``set_pins``): in every tool but
      "custom" a press on a pin grabs it, a drag moves it and
      ``on_pin_moved(index, x, y)`` fires ONCE at the end of the drag;
      a click on a pin without moving is a plain click (in the pick
      tool it still fires ``on_pick``), and so is a press that never
      travels more than ``PIN_DRAG_THRESHOLD_PX`` widget px.
    - box edits (issue #80): a move or resize drag fires
      ``on_box_edited(index, old_px, new_px)`` ONCE when it ends, with
      the box it started from and the box it ended with, preview px
      ``(x0, y0, x1, y1)``, and only when the box changed. A
      ``move_exposure``/``resize_exposure`` call outside a drag fires
      it once per call. ``box_drag_start()`` gives the held start box
      while such a drag runs.
    - in every tool the scroll wheel zooms centered on the cursor
      (clamped ``MIN_ZOOM``..``MAX_ZOOM``).

    The page hooks ``on_exposures_changed`` and
    ``on_selection_changed`` — plain Python callables called with no
    arguments whenever the respective state changes. ``on_pick`` is
    called with the picked preview-px point and ``on_motion`` with the
    cursor's preview-px point on every move (or None). ``on_leave`` is
    called with no arguments when the pointer leaves the canvas
    (issue #81).

    Rendering is GTK4-native ``do_snapshot`` (no cairo — see the
    module docstring): image, the live overlay, the tool marks
    (issue #75, ``set_marks``), unselected boxes, then the selected
    box with its handles, then the rubber band, all clipped
    to the widget's own bounds so the preview NEVER draws outside its
    container (issue #55's "free-floating preview" complaint).
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.set_focusable(True)
        self.set_size_request(FALLBACK_WIDTH, FALLBACK_HEIGHT)
        # The shared stylesheet (issue #56) gives the canvas its
        # rounded, framed "card" look; behavior is unchanged.
        self.add_css_class("preview-canvas")

        self._texture = None
        self._overlay = None
        self._overlay_box = None
        self._compare_mode = "after"
        self._preview_px_size = None  # (width, height) preview px
        self._dpi = (400.0, 400.0)    # (xdpi, ydpi) computed, never the tag
        self._zoom = 1.0
        self._pan = (0.0, 0.0)
        self._fit_pending = False
        #: Called with the new zoom whenever it changes (issue #98).
        self._zoom_listeners = []
        self._cursor = (FALLBACK_WIDTH / 2.0, FALLBACK_HEIGHT / 2.0)

        self.exposures = []
        self._selected = None
        self._band = None            # ((x0, y0), (x1, y1)) preview px
        self._grab = None            # None|"pan"|"move"|"nw"|"ne"|"sw"|"se"|"band"|"pick"|"custom"
        self._tool = "draw"          # "draw" | "pan" | "pick" | "custom"
        self._press = None           # widget-px press point
        self._grab_box = None        # px box captured at grab time
        self._pan_start = None       # pan captured at pan-grab time
        self._custom_handler = None  # issue #75 custom-tool handler, or None
        self._marks = []             # issue #75 tool marks, preview px
        self._pins = []              # issue #80 neutral-point pins, preview px
        self._pin_grab = None        # [index, moved] while a pin is held
        self._box_drag = None        # issue #80: (index, start px) while a box is dragged

        #: default multipass offset for NEW exposures (set by the page)
        self.default_multipass = None
        #: default white-balance gains for NEW exposures (set by the
        #: window when the pipette is used with no selection)
        self.default_wb_gains = None

        self.on_exposures_changed = None
        self.on_selection_changed = None
        self.on_pick = None
        self.on_motion = None
        self.on_leave = None  # issue #81
        #: issue #81: the modifier keys the latest primary press carried.
        #: ``on_pick`` fires when the button comes up, by which time a key
        #: may already be let go, so a pick handler reads this instead.
        self.pick_state = 0
        #: issue #80: called as ``on_pin_moved(index, x, y)`` (preview
        #: px) once at the end of a pin drag.
        self.on_pin_moved = None
        #: issue #80: called as ``on_box_edited(index, old_px, new_px)``
        #: once per move/resize drag that changed exposure ``index``'s box.
        self.on_box_edited = None

        click = Gtk.GestureClick()
        click.set_button(Gdk.BUTTON_PRIMARY)
        click.connect("pressed", self._on_pressed)
        click.connect("released", self._on_released)
        self.add_controller(click)

        drag = Gtk.GestureDrag()
        drag.set_button(Gdk.BUTTON_PRIMARY)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        pan_drag = Gtk.GestureDrag()
        pan_drag.set_button(Gdk.BUTTON_MIDDLE)
        pan_drag.connect("drag-begin", self._on_pan_begin)
        pan_drag.connect("drag-update", self._on_pan_update)
        self.add_controller(pan_drag)

        scroll = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.VERTICAL
        )
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_motion)
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key_pressed)
        self.add_controller(keys)

        self.connect("realize", self._apply_tool_cursor)

    # --- tools (issue #55) ----------------------------------------------

    def set_tool(self, tool):
        """Select the left-button tool: "draw", "pan", "pick" or "custom".

        "draw" (default) keeps the rubber-band/move/resize behavior;
        "pan" makes left-drag pan the view; "pick" makes a left-click
        fire ``on_pick`` with preview-px coordinates and nothing else;
        "custom" (issue #75) drives the handler installed with
        ``set_custom_handler`` and nothing else. Raises ValueError on
        an unknown tool name.
        """
        if tool not in TOOL_MODES:
            raise ValueError(
                f"tool must be one of {TOOL_MODES}, got {tool!r}"
            )
        self._tool = tool
        self._apply_tool_cursor(self)

    def get_tool(self):
        return self._tool

    def set_custom_handler(self, handler):
        """Install (or with None, clear) the "custom" tool's handler.

        Issue #75 seam: in ``"custom"`` mode the primary button calls
        ``handler.press(x, y, state)``, ``handler.drag(x, y)`` and
        ``handler.release(x, y)`` with PREVIEW-px points, and nothing
        else happens — no exposure editing, no pan. A handler missing
        one of those methods is skipped silently.
        """
        self._custom_handler = handler

    def _apply_tool_cursor(self, _widget=None):
        """Show the tool's cursor (default/grab/crosshair)."""
        self.set_cursor_from_name(TOOL_CURSORS[self._tool])

    # --- rendering (GTK4 snapshot API; never cairo) ----------------------

    def do_snapshot(self, snapshot):
        width = self.get_width()
        height = self.get_height()
        if width <= 0 or height <= 0:
            return
        if self._fit_pending and self._texture is not None:
            # First draw after a new preview: fit now that the
            # allocation exists (queued draws arrive immediately).
            self._fit_pending = False
            before = self._zoom
            self._fit_now(width, height)
            if self._zoom == before:
                # The fit landed on the same zoom: still tell listeners,
                # since get_zoom() said None until now (issue #98).
                self._zoom_changed(None)

        zoom = self._zoom
        pan = self._pan

        # NEVER draw outside the widget's own bounds (issue #55: the
        # preview must not free-float over neighboring widgets).
        bounds = Graphene.Rect().init(0.0, 0.0, float(width), float(height))
        snapshot.push_clip(bounds)

        if self._texture is not None and self._preview_px_size:
            px_w, px_h = self._preview_px_size
            x, y = preview_to_widget((0.0, 0.0), zoom, pan)
            rect = Graphene.Rect().init(x, y, px_w * zoom, px_h * zoom)
            snapshot.append_texture(self._texture, rect)

        if self._overlay is not None:
            layout = compare_layout(
                self._overlay_box, zoom, pan, self._compare_mode
            )
            if layout is not None:
                snapshot.push_clip(Graphene.Rect().init(*layout["clip"]))
                snapshot.append_texture(
                    self._overlay, Graphene.Rect().init(*layout["image"])
                )
                snapshot.pop()
                if layout["divider"] is not None:
                    _x, y, _w, h = layout["image"]
                    snapshot.append_color(
                        Gdk.RGBA(*SELECTED_BORDER),
                        Graphene.Rect().init(layout["divider"] - 1, y, 2, h),
                    )

        # Tool marks (issue #75) draw as circle outlines above the
        # live overlay, one rounded-rect border per mark (never cairo).
        for mark in self._marks:
            self._stroke_mark(snapshot, mark, zoom, pan)
        self._draw_measure_points(snapshot, zoom, pan)  # issue #81

        # Draw order: unselected boxes, then the selected box (with
        # fill and corner handles), then the rubber band on top.
        for index, exposure in enumerate(self.exposures):
            if index == self._selected:
                continue
            self._stroke_box(snapshot, exposure["px"], zoom, pan, UNSELECTED_BORDER, 1.0)

        if self._selected is not None and 0 <= self._selected < len(self.exposures):
            px = self.exposures[self._selected]["px"]
            x, y = preview_to_widget((px[0], px[1]), zoom, pan)
            x1, y1 = preview_to_widget((px[2], px[3]), zoom, pan)
            rect = Graphene.Rect().init(x, y, x1 - x, y1 - y)
            if self._overlay is None:
                snapshot.append_color(Gdk.RGBA(*SELECTED_FILL), rect)
            self._stroke_box(snapshot, px, zoom, pan, SELECTED_BORDER, 2.0)
            for hx, hy in ((x, y), (x1, y), (x, y1), (x1, y1)):
                handle = Graphene.Rect().init(
                    hx - HANDLE_PX / 2.0, hy - HANDLE_PX / 2.0, HANDLE_PX, HANDLE_PX
                )
                snapshot.append_color(Gdk.RGBA(*SELECTED_BORDER), handle)

        if self._band is not None:
            (bx0, by0), (bx1, by1) = self._band
            box = rubber_band((bx0, by0), (bx1, by1))
            self._stroke_box(snapshot, box, zoom, pan, BAND_BORDER, 2.0)

        # Neutral-point pins (issue #80) sit on top of everything.
        for pin in self._pins:
            self._draw_pin(snapshot, pin, zoom, pan)

        snapshot.pop()

    @staticmethod
    def _stroke_box(snapshot, px, zoom, pan, color, thickness):
        x, y = preview_to_widget((px[0], px[1]), zoom, pan)
        x1, y1 = preview_to_widget((px[2], px[3]), zoom, pan)
        rect = Graphene.Rect().init(x, y, x1 - x, y1 - y)
        outline = Gsk.RoundedRect()
        outline.init_from_rect(rect, 0.0)
        rgba = Gdk.RGBA(*color)
        snapshot.append_border(outline, [thickness] * 4, [rgba] * 4)

    @staticmethod
    def _stroke_mark(snapshot, mark, zoom, pan):
        """Circle outline for one tool mark (issue #75, never cairo).

        ``mark`` is ``{"x", "y", "r", "kind"}`` in preview px. A
        square ``Gsk.RoundedRect`` with full corner radii is a circle,
        so the same ``append_border`` stroke as ``_stroke_box`` draws
        the outline.
        """
        cx, cy = preview_to_widget((mark["x"], mark["y"]), zoom, pan)
        radius = float(mark["r"]) * zoom
        rect = Graphene.Rect().init(
            cx - radius, cy - radius, radius * 2.0, radius * 2.0
        )
        outline = Gsk.RoundedRect()
        outline.init_from_rect(rect, radius)
        rgba = Gdk.RGBA(*MARK_BORDER_COLORS[mark["kind"]])
        snapshot.append_border(outline, [MARK_LINE_PX] * 4, [rgba] * 4)

    def _draw_pin(self, snapshot, pin, zoom, pan):
        """One numbered neutral-point pin (issue #80, never cairo).

        A dark ring under a white ring (visible on any colour), a white
        centre dot on the exact picked pixel, and the pin's label just
        up and to the right of the ring.
        """
        cx, cy = preview_to_widget((pin["x"], pin["y"]), zoom, pan)
        for radius, width, color in (
            (PIN_RADIUS_PX + 1.0, 3.0, PIN_SHADOW),
            (PIN_RADIUS_PX, 1.5, PIN_BORDER),
        ):
            rect = Graphene.Rect().init(cx - radius, cy - radius, radius * 2.0, radius * 2.0)
            outline = Gsk.RoundedRect()
            outline.init_from_rect(rect, radius)
            rgba = Gdk.RGBA(*color)
            snapshot.append_border(outline, [width] * 4, [rgba] * 4)
        dot = Graphene.Rect().init(
            cx - PIN_DOT_PX / 2.0, cy - PIN_DOT_PX / 2.0, PIN_DOT_PX, PIN_DOT_PX
        )
        snapshot.append_color(Gdk.RGBA(*PIN_BORDER), dot)
        label = pin.get("label")
        if label:
            layout = self.create_pango_layout(str(label))
            for offset, color in ((1.0, PIN_SHADOW), (0.0, PIN_BORDER)):
                snapshot.save()
                snapshot.translate(
                    Graphene.Point().init(
                        cx + PIN_RADIUS_PX + 1.0 + offset,
                        cy - PIN_RADIUS_PX * 2.0 + offset,
                    )
                )
                snapshot.append_layout(layout, Gdk.RGBA(*color))
                snapshot.restore()

    # --- preview image ---------------------------------------------------

    def set_preview(self, texture, px_size, dpi):
        """Install a new preview image; stale exposures are cleared.

        ``texture`` is a ``Gdk.Texture`` (or None for geometry-only
        tests), ``px_size`` the delivered ``(width, height)`` in
        preview px and ``dpi`` the COMPUTED ``(xdpi, ydpi)`` pair from
        ``acquire.preview_scan`` — the only dpi this canvas ever uses.
        The zoom refits on the next draw (the allocation may not
        exist yet when the preview lands).
        """
        self.clear_overlay()
        self._texture = texture
        self._preview_px_size = (int(px_size[0]), int(px_size[1]))
        self._dpi = (float(dpi[0]), float(dpi[1]))
        self._fit_pending = True
        self.exposures = []
        self._selected = None
        self._band = None
        self._grab = None
        self._pins = []          # issue #80: pins belong to the old image
        self._pin_grab = None
        self._box_drag = None
        self._fire_exposures_changed()
        self._fire_selection_changed()
        self.queue_draw()

    # --- live overlay: before / after / split (issue #73) ----------------

    def set_overlay(self, texture, px_box):
        """Show a live result over ``px_box``; None clears it."""
        if texture is None:
            self.clear_overlay()
            return
        self._overlay = texture
        self._overlay_box = tuple(float(value) for value in px_box)
        self.queue_draw()

    def clear_overlay(self):
        self._overlay = None
        self._overlay_box = None
        self.queue_draw()

    def get_overlay(self):
        if self._overlay is None:
            return None
        return self._overlay, self._overlay_box

    def set_compare_mode(self, mode):
        if mode not in COMPARE_MODES:
            raise ValueError(f"compare mode must be one of {COMPARE_MODES}, got {mode!r}")
        self._compare_mode = mode
        self.queue_draw()

    def get_compare_mode(self):
        return self._compare_mode

    def get_preview_px_size(self):
        return self._preview_px_size

    def get_dpi(self):
        return self._dpi

    def clear_preview(self):
        """Show no picture at all: drop the preview, overlay and boxes.

        The Edit pane calls this while a newly selected file loads and
        after one fails to load, so the canvas never shows another
        file's picture (issue #203). The dpi is kept; the next
        ``set_preview`` replaces it.
        """
        self.clear_overlay()
        self._texture = None
        self._preview_px_size = None
        self._fit_pending = False
        self.exposures = []
        self._selected = None
        self._band = None
        self._grab = None
        self._box_drag = None
        self._fire_exposures_changed()
        self._fire_selection_changed()
        self.queue_draw()

    # --- tool marks (issue #75) ------------------------------------------

    def set_marks(self, marks):
        """Show tool marks, replacing any previous ones (issue #75).

        Each mark is ``{"x", "y", "r", "kind"}`` in PREVIEW px with
        ``kind`` ``"brush"`` (a stroke point) or ``"source"`` (its
        clone source); they draw as circle outlines above the overlay
        (``Gsk`` rounded-rect borders — never cairo, see the module
        docstring). Raises ValueError on a malformed mark; use
        ``clear_marks()`` to remove them.
        """
        checked = []
        for mark in marks:
            if not isinstance(mark, dict):
                raise ValueError(f"each mark must be a dict, got {mark!r}")
            missing = [key for key in ("x", "y", "r", "kind") if key not in mark]
            if missing:
                raise ValueError(f"mark is missing {missing}: {mark!r}")
            kind = mark["kind"]
            if kind not in MARK_KINDS:
                raise ValueError(
                    f"mark kind must be one of {MARK_KINDS}, got {kind!r}"
                )
            radius = float(mark["r"])
            if radius <= 0:
                raise ValueError(
                    f"mark radius must be positive, got {mark['r']!r}"
                )
            checked.append({
                "x": float(mark["x"]),
                "y": float(mark["y"]),
                "r": radius,
                "kind": kind,
            })
        self._marks = checked
        self.queue_draw()

    def get_marks(self):
        return list(self._marks)

    def clear_marks(self):
        """Remove every tool mark (issue #75)."""
        self._marks = []
        self.queue_draw()

    # --- neutral-point pins (issue #80) ----------------------------------

    def set_pins(self, pins):
        """Show neutral-point pins, replacing any previous ones (issue #80).

        Each pin is ``{"x", "y"}`` in PREVIEW px with an optional
        ``"label"`` (drawn beside it, e.g. ``"1"``). Pins are a layer of
        their own: tool marks (``set_marks``) never replace them. A pin
        being dragged is not replaced mid-drag. Raises ValueError on a
        malformed pin; use ``clear_pins()`` to remove them.
        """
        checked = []
        for pin in pins:
            if not isinstance(pin, dict) or "x" not in pin or "y" not in pin:
                raise ValueError(f"each pin must be a dict with x and y, got {pin!r}")
            checked.append({
                "x": float(pin["x"]),
                "y": float(pin["y"]),
                "label": str(pin.get("label") or ""),
            })
        self._pins = checked
        self._pin_grab = None
        self.queue_draw()

    def get_pins(self):
        return [dict(pin) for pin in self._pins]

    def clear_pins(self):
        """Remove every neutral-point pin (issue #80)."""
        self._pins = []
        self._pin_grab = None
        self.queue_draw()

    def hit_test_pin(self, px, py):
        """Index of the topmost pin within ``PIN_HIT_PX`` widget px, or None."""
        radius = PIN_HIT_PX / max(self._zoom, 1e-6)
        for index in range(len(self._pins) - 1, -1, -1):
            pin = self._pins[index]
            if (pin["x"] - px) ** 2 + (pin["y"] - py) ** 2 <= radius * radius:
                return index
        return None

    def _finish_pin(self, x, y):
        """End a pin grab at widget point ``(x, y)``: exactly once per press.

        A moved pin fires ``on_pin_moved(index, px, py)``; an unmoved
        one is a plain click, which in the pick tool still fires
        ``on_pick`` (a click ON a marker picks that spot).
        """
        grab = self._pin_grab
        self._pin_grab = None
        self._grab = None
        self._press = None
        if grab is None:
            return
        index, moved = grab
        px, py = self._to_preview(x, y)
        if moved:
            if 0 <= index < len(self._pins):
                # The clamped spot the pin is drawn at.
                px, py = self._pins[index]["x"], self._pins[index]["y"]
            if self.on_pin_moved is not None:
                self.on_pin_moved(index, px, py)
        elif self._tool == "pick" and self.on_pick is not None:
            self.on_pick(px, py)
        self.queue_draw()

    # --- exposure lifecycle ---------------------------------------------

    def make_exposure(self, px_box, multipass=None):
        """Build one exposure dict from a preview-px box (clamped).

        Geometry keys: ``px`` (preview px) and ``mm``. Runtime
        per-exposure settings (edited by the window's controls, NEVER
        persisted): ``checked``, ``brightness``, ``contrast``,
        ``multipass``, and the issue #55 software-adjustment keys
        ``levels`` (black, mid gamma, white), ``profile`` (film stock
        id or None), ``sharpen`` (amount), ``grain`` (strength),
        ``heal`` (bool), ``heal_sensitivity`` (0..100),
        ``wb_gains`` ((r, g, b) floats or None — seeded from
        ``default_wb_gains`` for new exposures) and ``extra_ops``
        (issue #158: the recipe ops those keys cannot hold, such as a
        curve or per-channel levels — see
        ``studio.recipe.exposure_extra_ops``; empty for a new exposure).
        """
        px = self._clamp_box(px_box)
        mm = px_to_mm_v2(px, self._dpi[0], self._dpi[1])
        return {
            "px": px,
            "mm": mm,
            "checked": True,
            "brightness": 0,
            "contrast": 0,
            "multipass": multipass,
            "levels": (0, 1.0, 255),
            "profile": None,
            "sharpen": 0.0,
            "grain": 0,
            "heal": False,
            "heal_sensitivity": 50,
            "wb_gains": self.default_wb_gains,
            "extra_ops": [],
        }

    def set_exposures(self, exposures):
        """Replace the exposure list wholesale (e.g. after detection)."""
        self.exposures = list(exposures)
        self._selected = None
        self._band = None
        self._box_drag = None
        self._fire_exposures_changed()
        self._fire_selection_changed()
        self.queue_draw()

    def add_exposure_px(self, px_box, multipass=None):
        """Append an exposure from a preview-px box; select and return it."""
        if multipass is None:
            multipass = self.default_multipass
        exposure = self.make_exposure(px_box, multipass)
        self.exposures.append(exposure)
        self._selected = len(self.exposures) - 1
        self._fire_exposures_changed()
        self._fire_selection_changed()
        self.queue_draw()
        return self._selected

    def move_exposure(self, index, dx, dy):
        """Translate exposure ``index`` by preview-px ``(dx, dy)``.

        The box is clamped to the image bounds: it slides along the
        edge rather than leaving the preview.
        """
        exposure = self.exposures[index]
        translated = self._translate_box(exposure["px"], dx, dy)
        self._commit_box(index, translated)

    def _translate_box(self, box, dx, dy):
        """Shift a px box by ``(dx, dy)`` and keep it inside the image."""
        x0, y0, x1, y1 = box
        box_w = x1 - x0
        box_h = y1 - y0
        nx0 = x0 + dx
        ny0 = y0 + dy
        if self._preview_px_size:
            w, h = self._preview_px_size
            nx0 = min(max(nx0, 0.0), max(float(w) - box_w, 0.0))
            ny0 = min(max(ny0, 0.0), max(float(h) - box_h, 0.0))
        return (nx0, ny0, nx0 + box_w, ny0 + box_h)

    def resize_exposure(self, index, corner, point):
        """Resize exposure ``index`` from ``corner`` toward ``point``.

        ``corner`` is ``"nw"``/``"ne"``/``"sw"``/``"se"`` and
        ``point`` the new corner position in preview px; the opposite
        corner stays fixed. The result keeps at least
        ``MIN_EXPOSURE_PX`` on each axis and stays inside the image.
        """
        exposure = self.exposures[index]
        x0, y0, x1, y1 = exposure["px"]
        if corner == "nw":
            fixed = (x1, y1)
        elif corner == "ne":
            fixed = (x0, y1)
        elif corner == "sw":
            fixed = (x1, y0)
        else:
            fixed = (x0, y0)
        nx0, ny0, nx1, ny1 = rubber_band(fixed, point)
        if nx1 - nx0 < MIN_EXPOSURE_PX:
            if corner in ("nw", "sw"):
                nx0 = nx1 - MIN_EXPOSURE_PX
            else:
                nx1 = nx0 + MIN_EXPOSURE_PX
        if ny1 - ny0 < MIN_EXPOSURE_PX:
            if corner in ("nw", "ne"):
                ny0 = ny1 - MIN_EXPOSURE_PX
            else:
                ny1 = ny0 + MIN_EXPOSURE_PX
        self._commit_box(index, (nx0, ny0, nx1, ny1))

    def remove_exposure(self, index):
        """Remove one exposure; the selection is cleared."""
        if 0 <= index < len(self.exposures):
            del self.exposures[index]
            self._selected = None
            self._box_drag = None
            self._fire_exposures_changed()
            self._fire_selection_changed()
            self.queue_draw()

    def remove_selected(self):
        """Remove the selected exposure (Delete key, remove buttons)."""
        if self._selected is not None:
            self.remove_exposure(self._selected)

    def set_selected(self, index):
        """Select exposure ``index`` (or None) and notify the page."""
        if index is not None and not (0 <= index < len(self.exposures)):
            index = None
        self._selected = index
        self._fire_selection_changed()
        self.queue_draw()

    def get_selected_index(self):
        return self._selected

    def selected_exposure(self):
        if self._selected is not None and 0 <= self._selected < len(self.exposures):
            return self.exposures[self._selected]
        return None

    def _commit_box(self, index, px):
        """Store a new px box for one exposure and refresh its mm.

        Outside a drag this is a one-shot edit and fires
        ``on_box_edited`` (issue #80); during a move or resize drag the
        start box is held and ``_finish_box_drag`` fires it once, at
        the end, never on a motion step.
        """
        exposure = self.exposures[index]
        old_px = exposure["px"]
        exposure["px"] = self._clamp_box(px)
        exposure["mm"] = px_to_mm_v2(
            exposure["px"], self._dpi[0], self._dpi[1]
        )
        self._fire_exposures_changed()
        if self._box_drag is None:
            self._fire_box_edited(index, old_px, exposure["px"])
        self.queue_draw()

    # --- box edits (issue #80) --------------------------------------------

    def box_drag_start(self):
        """``(index, px)`` of the box a running move/resize drag started from, or None."""
        if self._box_drag is None:
            return None
        index, px = self._box_drag
        return (index, tuple(px))

    def _finish_box_drag(self):
        """End a move/resize drag: ``on_box_edited`` exactly once per drag.

        Both end signals route here (``_on_released`` for a drag short
        enough to still count as a click, ``_on_drag_end`` otherwise);
        whichever runs first clears the held box, so the other is a
        no-op. The held box is cleared BEFORE the hook runs, so the
        page already sees the drag as over.
        """
        held = self._box_drag
        self._box_drag = None
        if held is None:
            return
        index, old_px = held
        if 0 <= index < len(self.exposures):
            self._fire_box_edited(index, old_px, self.exposures[index]["px"])

    def _clamp_box(self, box):
        bx0, by0, bx1, by1 = _unpack_box(box)
        x0, y0, x1, y1 = rubber_band((bx0, by0), (bx1, by1))
        if self._preview_px_size:
            w, h = self._preview_px_size
            x0 = min(max(x0, 0.0), float(w))
            x1 = min(max(x1, 0.0), float(w))
            y0 = min(max(y0, 0.0), float(h))
            y1 = min(max(y1, 0.0), float(h))
        return (x0, y0, x1, y1)

    # --- zoom / pan ------------------------------------------------------

    def get_zoom(self):
        """Widget pixels per preview pixel (1.0 = pixel size).

        None while a new preview waits for its first fit: the zoom it
        will have is not known until the canvas is drawn.
        """
        if self._fit_pending:
            return None
        return self._zoom

    def add_zoom_listener(self, fn):
        """Call ``fn(zoom)`` after every zoom change (issue #98).

        It may run while the canvas draws (a pending fit), so a listener
        should only schedule work, never redraw synchronously.
        """
        self._zoom_listeners.append(fn)

    def _zoom_changed(self, before):
        if self._zoom != before:
            for fn in list(self._zoom_listeners):
                fn(self._zoom)

    def zoom_in(self):
        self._zoom_by(ZOOM_STEP)

    def zoom_out(self):
        self._zoom_by(1.0 / ZOOM_STEP)

    def _zoom_by(self, factor):
        before = self._zoom
        center = self._widget_center()
        self._zoom, self._pan = zoom_at_cursor(self._zoom, self._pan, center, factor)
        self._zoom_changed(before)
        self.queue_draw()

    def zoom_100(self):
        """Reset to 1:1 pixels, keeping the widget center's image point."""
        before = self._zoom
        center = self._widget_center()
        self._zoom, self._pan = zoom_at_cursor(
            self._zoom, self._pan, center, 1.0 / self._zoom
        )
        self._zoom_changed(before)
        self.queue_draw()

    def zoom_fit(self):
        """Zoom/pan so the whole preview fits the widget."""
        self._fit_now(self.get_width(), self.get_height())
        self.queue_draw()

    def _fit_now(self, width, height):
        if not self._preview_px_size:
            return
        # Fall back only when the size is unknown (pre-allocation).
        width = int(width) if int(width) > 0 else FALLBACK_WIDTH
        height = int(height) if int(height) > 0 else FALLBACK_HEIGHT
        px_w, px_h = self._preview_px_size
        if px_w <= 0 or px_h <= 0:
            return
        zoom = min(width / float(px_w), height / float(px_h))
        before = self._zoom
        # Fit is only capped at MAX_ZOOM: the whole preview must fit,
        # even a 3815-px-tall TPU scan in a small widget (issue #55).
        self._zoom = min(zoom, MAX_ZOOM)
        self._pan = (
            (width - px_w * self._zoom) / 2.0,
            (height - px_h * self._zoom) / 2.0,
        )
        self._zoom_changed(before)

    def zoom_to_exposure(self, index):
        """Zoom/pan so exposure ``index`` fills the widget with margin."""
        if not (0 <= index < len(self.exposures)):
            return
        x0, y0, x1, y1 = self.exposures[index]["px"]
        box_w = max(x1 - x0, 1.0)
        box_h = max(y1 - y0, 1.0)
        width = self.get_width() or FALLBACK_WIDTH
        height = self.get_height() or FALLBACK_HEIGHT
        zoom = min(width / (box_w * 1.15), height / (box_h * 1.15))
        before = self._zoom
        self._zoom = min(max(zoom, MIN_ZOOM), MAX_ZOOM)
        self._zoom_changed(before)
        center_x, center_y = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        self._pan = (
            width / 2.0 - center_x * self._zoom,
            height / 2.0 - center_y * self._zoom,
        )
        self.queue_draw()

    def _widget_center(self):
        width = self.get_width() or FALLBACK_WIDTH
        height = self.get_height() or FALLBACK_HEIGHT
        return (width / 2.0, height / 2.0)

    def view_center_preview(self):
        """Preview-px point currently at the center of the widget.

        Used by the window's "+ Add Exposure" to center a new 36x24 mm
        box in the current view (issue #55).
        """
        return self._to_preview(*self._widget_center())

    # --- gestures --------------------------------------------------------

    def _on_motion(self, controller, x, y):
        self._cursor = (x, y)
        if self.on_motion is not None:
            self.on_motion(*self._to_preview(x, y))

    def _on_leave(self, controller):
        """The pointer left the canvas: tell ``on_leave`` (issue #81)."""
        if self.on_leave is not None:
            self.on_leave()

    def _on_scroll(self, controller, dx, dy):
        if not self._preview_px_size:
            return False
        factor = ZOOM_STEP ** (-float(dy))
        before = self._zoom
        self._zoom, self._pan = zoom_at_cursor(
            self._zoom, self._pan, self._cursor, factor
        )
        self._zoom_changed(before)
        self.queue_draw()
        return True

    def _on_pressed(self, gesture, n_press, x, y):
        self.grab_focus()
        # Issue #81: the keys held for THIS press, recorded before any
        # branch, so every pick (a click on a pin included) reads the
        # press that made it, not the keyboard at the release.
        self.pick_state = (
            (gesture.get_current_event_state() or 0) if gesture is not None else 0
        )
        if self._tool == "custom":
            # Custom tool (issue #75): the press goes to the installed
            # handler in preview px and NOTHING else happens — no
            # exposure editing and no pan (middle-drag pan and scroll
            # zoom keep their own controllers).
            self._press = (x, y)
            self._grab = "custom"
            state = 0
            if gesture is not None:
                state = gesture.get_current_event_state() or 0
            self._call_custom("press", *self._to_preview(x, y), state)
            return
        if n_press == 1 and self._pins:
            # Issue #80: a press on a neutral-point pin grabs it in every
            # tool but "custom" (pins win over boxes, pan and picks).
            index = self.hit_test_pin(*self._to_preview(x, y))
            if index is not None:
                self._grab = "pin"
                self._press = (x, y)
                self._pin_grab = [index, False]
                return
        if self._tool == "pick":
            # Pick tool: a click fires on_pick when the button comes up
            # (``_finish_pick``); no boxes.
            if n_press == 1:
                self._grab = "pick"
                self._press = (x, y)
            return
        if n_press >= 2:
            # Double-click zooms to the clicked exposure (draw tool).
            if self._tool == "draw":
                px, py = self._to_preview(x, y)
                index = hit_test_exposures(self.exposures, px, py)
                self._grab = None
                if index is not None:
                    self.zoom_to_exposure(index)
            return
        self._press = (x, y)
        if self._tool == "pan":
            # Pan tool: left-drag pans (issue #55 — no Ctrl/middle
            # button required).
            self._grab = "pan"
            self._pan_start = self._pan
            return
        state = 0
        if gesture is not None:
            state = gesture.get_current_event_state() or 0
        if state & Gdk.ModifierType.CONTROL_MASK:
            self._grab = "pan"
            self._pan_start = self._pan
            return
        px, py = self._to_preview(x, y)
        selected = self._selected
        if selected is not None and 0 <= selected < len(self.exposures):
            radius = HANDLE_HIT_PX / max(self._zoom, 1e-6)
            corner = hit_test_handles(self.exposures[selected], px, py, radius)
            if corner is not None:
                self._grab = corner
                self._grab_box = self.exposures[selected]["px"]
                self._box_drag = (selected, self._grab_box)
                return
        index = hit_test_exposures(self.exposures, px, py)
        if index is not None:
            self.set_selected(index)
            self._grab = "move"
            self._grab_box = self.exposures[index]["px"]
            self._box_drag = (index, self._grab_box)
        else:
            self.set_selected(None)
            self._grab = "band"
            self._band = ((px, py), (px, py))

    def _on_released(self, gesture, n_press, x, y):
        # Close out whatever grab drag-end has not already closed. GTK
        # emits drag-end for every press, a click included, and usually
        # BEFORE this signal, so each grab must survive either order.
        if self._grab == "pin":
            # Issue #80: a click on a pin (a drag ends in drag-end).
            press = self._press if self._press is not None else (x, y)
            self._finish_pin(*press)
            return
        if self._grab == "custom":
            # Custom tool (issue #75): release at the release point. A
            # drag never reaches here because drag-end releases first.
            self._fire_custom_release(*self._to_preview(x, y))
        elif self._grab == "pick":
            # A pick-tool click, if drag-end has not delivered it yet.
            self._finish_pick(x, y)
        elif self._grab == "band":
            self._band = None
            self.queue_draw()
        self._finish_box_drag()
        self._grab = None

    def _on_drag_update(self, gesture, dx, dy):
        if self._press is None or self._grab is None:
            return
        x = self._press[0] + dx
        y = self._press[1] + dy
        px, py = self._to_preview(x, y)
        if self._grab == "pan":
            self._pan = (self._pan_start[0] + dx, self._pan_start[1] + dy)
        elif self._grab == "band":
            px0, py0 = self._band[0]
            self._band = ((px0, py0), (px, py))
        elif self._grab == "move" and self._selected is not None:
            sx, sy = self._to_preview(*self._press)
            self._commit_box(
                self._selected,
                self._translate_box(self._grab_box, px - sx, py - sy),
            )
        elif self._grab in ("nw", "ne", "sw", "se") and self._selected is not None:
            self.resize_exposure(self._selected, self._grab, (px, py))
        elif self._grab == "custom":
            self._call_custom("drag", px, py)
        elif self._grab == "pin" and self._pin_grab is not None:
            # Issue #80: past the drag threshold the pin follows the
            # pointer (clamped to the image); the page hears about it
            # once, at drag-end. A smaller wobble leaves it in place,
            # so the press is still a click.
            index, moved = self._pin_grab
            beyond = dx * dx + dy * dy > PIN_DRAG_THRESHOLD_PX * PIN_DRAG_THRESHOLD_PX
            if (moved or beyond) and 0 <= index < len(self._pins):
                if self._preview_px_size:
                    width, height = self._preview_px_size
                    px = min(max(px, 0.0), float(width))
                    py = min(max(py, 0.0), float(height))
                self._pins[index]["x"] = px
                self._pins[index]["y"] = py
                self._pin_grab[1] = True
        self.queue_draw()

    def _on_drag_end(self, gesture, dx, dy):
        if self._grab == "pin" and self._press is not None:
            if self._pin_grab is not None and not self._pin_grab[1]:
                # Never past the threshold: a click where it was pressed.
                self._finish_pin(*self._press)
            else:
                self._finish_pin(self._press[0] + dx, self._press[1] + dy)
            return
        if self._grab == "pick" and self._press is not None:
            # A pick-tool press ends here first in the running app (see
            # ``_finish_pick``): a click picks, a drag picks nothing.
            self._finish_pick(self._press[0] + dx, self._press[1] + dy)
        if self._grab == "custom" and self._press is not None:
            # Custom tool (issue #75): a drag ends here, so deliver the
            # handler's release at the end point; ``_fire_custom_release``
            # makes it exactly once per press (a pure click releases in
            # ``_on_released`` instead).
            self._fire_custom_release(
                *self._to_preview(self._press[0] + dx, self._press[1] + dy)
            )
        if self._grab == "band" and self._band is not None:
            (ax, ay), (bx, by) = self._band
            widget_dx = abs(bx - ax) * self._zoom
            widget_dy = abs(by - ay) * self._zoom
            if widget_dx >= BAND_MIN_PX and widget_dy >= BAND_MIN_PX:
                self.add_exposure_px(rubber_band((ax, ay), (bx, by)))
        self._finish_box_drag()
        self._band = None
        self._grab = None
        self._press = None
        self.queue_draw()

    def _on_pan_begin(self, gesture, start_x, start_y):
        self._grab = "pan"
        self._pan_start = self._pan
        self._press = (start_x, start_y)

    def _on_pan_update(self, gesture, dx, dy):
        if self._pan_start is not None:
            self._pan = (self._pan_start[0] + dx, self._pan_start[1] + dy)
            self.queue_draw()

    def _on_key_pressed(self, controller, keyval, keycode, state):
        if keyval == Gdk.KEY_Escape:
            if self._band is not None or self._grab == "band":
                self._band = None
                self._grab = None
                self.queue_draw()
                return True
            return False
        if keyval in (Gdk.KEY_Delete, Gdk.KEY_KP_Delete):
            if self._selected is not None:
                self.remove_selected()
                return True
            return False
        return False

    def _to_preview(self, x, y):
        return widget_to_preview((x, y), self._zoom, self._pan)

    # --- custom-tool handler dispatch (issue #75) ------------------------

    def _call_custom(self, name, *args):
        """Call one custom-handler method; a missing one is skipped.

        Silent skip (never an error) when there is no handler, when it
        has no such method, or when that attribute is not callable —
        the custom tool must never break the canvas.
        """
        method = getattr(self._custom_handler, name, None)
        if callable(method):
            method(*args)

    def _fire_custom_release(self, x, y):
        """Deliver ``release`` exactly once per custom press.

        Both end signals route here — ``_on_drag_end`` for a drag and
        ``_on_released`` for a pure click. Whichever runs first clears
        the grab, so the other one is a no-op.
        """
        if self._grab != "custom":
            return
        self._grab = None
        self._call_custom("release", x, y)

    def _finish_pick(self, x, y):
        """End a pick-tool press at widget point ``(x, y)``: exactly once.

        GTK emits drag-end for EVERY primary press, a click with no
        movement included, and runs a widget's controllers newest first,
        so the drag gesture (added after the click gesture) normally
        delivers drag-end before the click gesture's ``released``. Both
        route here; whichever runs first clears the grab, so the other
        is a no-op. (Before this, drag-end cleared the grab silently and
        ``released`` found nothing, so in the running app no pick-tool
        click ever reached ``on_pick``.) A press that travelled more
        than ``PICK_CLICK_SLOP_PX`` widget px is a drag and picks
        nothing; a click picks the spot where it was pressed.
        """
        if self._grab != "pick":
            return
        press = self._press if self._press is not None else (x, y)
        self._grab = None
        self._press = None
        dx, dy = x - press[0], y - press[1]
        if dx * dx + dy * dy > PICK_CLICK_SLOP_PX * PICK_CLICK_SLOP_PX:
            return
        if self.on_pick is not None:
            self.on_pick(*self._to_preview(*press))

    # --- change notifications --------------------------------------------

    def _fire_exposures_changed(self):
        callback = self.on_exposures_changed
        if callback is not None:
            callback()

    def _fire_selection_changed(self):
        callback = self.on_selection_changed
        if callback is not None:
            callback()

    def _fire_box_edited(self, index, old_px, new_px):
        """``on_box_edited(index, old_px, new_px)`` when the box changed (issue #80)."""
        callback = self.on_box_edited
        if callback is None or tuple(old_px) == tuple(new_px):
            return
        callback(index, tuple(old_px), tuple(new_px))

    # --- densitometer points (issue #81) ---------------------------------
    #
    # A separate layer from the tool marks, so the densitometer and the
    # other canvas tools never overwrite each other's marks.

    #: Pinned points in preview px (empty until set_measure_points).
    _measure_points = ()

    #: Outline colour of a pinned point (magenta, distinct from the
    #: accent-blue and amber tool marks) and its label's backdrop.
    MEASURE_POINT_COLOR = (0.88, 0.11, 0.55, 1.0)
    MEASURE_LABEL_BACKDROP = (0.0, 0.0, 0.0, 0.6)
    #: Smallest drawn square, in WIDGET px, so a 1 px sample stays visible.
    MEASURE_MIN_PX = 9.0

    def set_measure_points(self, points):
        """Show densitometer points, replacing any previous ones (issue #81).

        Each point is ``{"x", "y", "size", "label"}``: the centre and the
        sampled box's side in PREVIEW px, and a short text (the point's
        number). They draw as squares with their label, above the tool
        marks. Raises ValueError on a malformed point; an empty list
        clears them.
        """
        checked = []
        for point in points:
            if not isinstance(point, dict):
                raise ValueError(f"each measure point must be a dict, got {point!r}")
            missing = [key for key in ("x", "y", "size", "label") if key not in point]
            if missing:
                raise ValueError(f"measure point is missing {missing}: {point!r}")
            size = float(point["size"])
            if size <= 0:
                raise ValueError(
                    f"measure point size must be positive, got {point['size']!r}"
                )
            checked.append({
                "x": float(point["x"]),
                "y": float(point["y"]),
                "size": size,
                "label": str(point["label"]),
            })
        self._measure_points = tuple(checked)
        self.queue_draw()

    def get_measure_points(self):
        return [dict(point) for point in self._measure_points]

    def _draw_measure_points(self, snapshot, zoom, pan):
        """Squares + labels for the densitometer points (never cairo)."""
        rgba = Gdk.RGBA(*self.MEASURE_POINT_COLOR)
        for point in self._measure_points:
            cx, cy = preview_to_widget((point["x"], point["y"]), zoom, pan)
            side = max(point["size"] * zoom, self.MEASURE_MIN_PX)
            rect = Graphene.Rect().init(cx - side / 2.0, cy - side / 2.0, side, side)
            outline = Gsk.RoundedRect()
            outline.init_from_rect(rect, 0.0)
            snapshot.append_border(outline, [MARK_LINE_PX] * 4, [rgba] * 4)
            try:
                layout = self.create_pango_layout(point["label"])
                width, height = layout.get_pixel_size()
                x = cx + side / 2.0 + 2.0
                y = cy - side / 2.0 - height
                snapshot.append_color(
                    Gdk.RGBA(*self.MEASURE_LABEL_BACKDROP),
                    Graphene.Rect().init(x - 1.0, y, width + 2.0, height),
                )
                # Restored in a finally, so a failed label can never leave
                # the translation applied to everything drawn after it.
                snapshot.save()
                try:
                    snapshot.translate(Graphene.Point().init(x, y))
                    snapshot.append_layout(layout, Gdk.RGBA(1.0, 1.0, 1.0, 1.0))
                finally:
                    snapshot.restore()
            except Exception:
                pass  # a label must never break the canvas drawing
