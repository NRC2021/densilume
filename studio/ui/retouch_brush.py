"""Clone and heal brush strokes on the Edit pane's canvas (issue #96).

The ``Retouch`` canvas-tool group (issue #75's ``add_canvas_tool`` seam)
paints :mod:`studio.ops.retouch` strokes straight into the current
recipe through ``page.commit_recipe``:

- ``Off`` / ``Clone`` / ``Heal`` pick the brush mode. Clone and Heal put
  the canvas in the ``"custom"`` tool (issue #75 seams) and ``Off``
  restores ``"pan"``;
- ``Radius`` and ``Hardness`` are baked into every stroke as the op's
  ``radius`` (a fraction of the long edge, in [0.005, 0.25]) and
  ``hardness`` (in [0, 1]);
- Ctrl+press sets the clone source (a ``"source"`` mark), a ``"brush"``
  mark follows the pointer, and one drag paints ONE stroke as exactly
  ONE undo step. A clone stroke with no source is refused with
  ``Ctrl+click to set the clone source first`` and paints nothing.

Geometry is normalised (decision D2): canvas px are divided by the
current base image's size, so the strokes survive ``render_proxy``
shrinking the preview to 1200 px and replay byte-identically at full
resolution. Strokes are file-specific and never travel between images
(decision D4 — :data:`studio.recipe_edit.NON_TRANSFERABLE_OPS`), so
this module offers no copy/paste or preset controls of its own. A file
switch resets the brush state and its marks.

Only :func:`attach_to_edit_page` is public (the page's extension entry
point); everything else is private to this module.

Issue: https://github.com/NRC2021/densilume/issues/96

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_retouch_brush -v
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, Gtk  # noqa: E402

from .. import ops as oplib  # noqa: E402
from ..ops import retouch  # noqa: E402
from ..recipe import Recipe  # noqa: E402
from .tools._common import claim_canvas, release_canvas  # noqa: E402

# --- fixed UI strings (issue #96 — quote these into the manual verbatim) ---

GROUP_LABEL = "Retouch"
OFF_LABEL = "Off"
CLONE_LABEL = "Clone"
HEAL_LABEL = "Heal"
RADIUS_LABEL = "Radius"
HARDNESS_LABEL = "Hardness"
NO_SOURCE_TEXT = "Ctrl+click to set the clone source first"

# --- slider bounds --------------------------------------------------------

#: Smallest brush radius: a fraction of the image's long edge (the op
#: allows [``retouch.MIN_RADIUS``, ``retouch.MAX_RADIUS``]).
RADIUS_MIN = retouch.MIN_RADIUS
RADIUS_MAX = retouch.MAX_RADIUS
RADIUS_DEFAULT = 0.02
HARDNESS_DEFAULT = 0.5

#: Slider steps and on-toolbar widths (the group must stay compact).
_RADIUS_STEP = 0.005
_HARDNESS_STEP = 0.05
_SLIDER_WIDTH = 96


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def _notify(widget, title):
    """Raise a toast on the main window's overlay (issue #56).

    The overlay lives on ``StudioWindow`` (issue #14); the page reaches
    it through its toplevel. Test roots without the overlay are a
    silent no-op.
    """
    root = widget.get_ancestor(Gtk.Window)
    if root is not None and hasattr(root, "_show_toast"):
        root._show_toast(title)


def _clamp(value, lo, hi):
    """``value`` pinned into ``[lo, hi]`` (plain float, never a bool)."""
    return min(hi, max(lo, float(value)))


def _scale_row(label, lo, hi, step, value, digits, handler):
    """One labelled slider row for the canvas toolbar."""
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    text = Gtk.Label(label=label)
    box.append(text)
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
    scale.set_size_request(_SLIDER_WIDTH, -1)
    scale.set_digits(digits)
    scale.set_draw_value(True)
    scale.set_tooltip_text(label)
    _set_accessible_label(scale, label)
    scale.set_value(value)
    scale.connect("value-changed", handler)
    box.append(scale)
    return box


def attach_to_edit_page(page):
    """Add the ``Retouch`` brush to ``page``'s canvas toolbar (issue #75).

    The page's extension entry point: builds the tool group, wires the
    ``"custom"`` canvas tool through its handler and marks seams, and
    resets the brush on every file switch (``add_current_changed_
    callback``). Nothing touches the recipe until a stroke is painted;
    one stroke is one ``page.commit_recipe`` call, hence one undo step.
    """
    _RetouchBrush(page)


class _RetouchBrush:
    """The brush state machine; one instance per Edit page.

    Coordinates in here are PREVIEW px (``page.canvas`` promises preview
    px == full-res base px); strokes leave normalised (decision D2).
    Only the canvas calls ``press`` / ``drag`` / ``release`` (the
    ``"custom"`` handler contract, issue #75) and ``press`` also sees
    the modifier state: Ctrl sets the clone source instead of painting.
    """

    def __init__(self, page):
        self._page = page
        self._mode = "off"        # "off" | "clone" | "heal" (clone/heal == the op's)
        self._source = None       # clone source, preview px
        self._pointer = None      # last pointer spot, preview px
        self._points = []         # the stroke in progress, preview px
        self._stroking = False
        self._radius = RADIUS_DEFAULT
        self._hardness = HARDNESS_DEFAULT
        self._build_toolbar()
        page.add_current_changed_callback(self._on_current_changed)
        canvas = page.canvas
        self._previous_motion = canvas.on_motion
        canvas.on_motion = self._on_motion

    # --- toolbar (issue #75's add_canvas_tool seam) -----------------------

    def _build_toolbar(self):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        box.append(Gtk.Label(label=GROUP_LABEL))

        toggles = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        first = None
        self._buttons = {}
        for mode, label in (
            ("off", OFF_LABEL),
            ("clone", CLONE_LABEL),
            ("heal", HEAL_LABEL),
        ):
            button = Gtk.ToggleButton(label=label)
            button.set_tooltip_text(label)
            _set_accessible_label(button, label)
            button.connect("toggled", self._on_mode_toggled, mode)
            if first is None:
                first = button
            else:
                button.set_group(first)
            toggles.append(button)
            self._buttons[mode] = button
        box.append(toggles)
        first.set_active(True)  # "off": the pane starts in pan

        box.append(_scale_row(
            RADIUS_LABEL, RADIUS_MIN, RADIUS_MAX, _RADIUS_STEP,
            RADIUS_DEFAULT, 3, self._on_radius_changed,
        ))
        box.append(_scale_row(
            HARDNESS_LABEL, 0.0, 1.0, _HARDNESS_STEP,
            HARDNESS_DEFAULT, 2, self._on_hardness_changed,
        ))
        self._page.add_canvas_tool(box)

    def _on_mode_toggled(self, button, mode):
        if not button.get_active():
            return
        self._mode = mode
        self._stroking = False
        self._points = []
        canvas = self._page.canvas
        if mode == "off":
            release_canvas(canvas, self)
            canvas.set_custom_handler(None)
            canvas.set_tool("pan")
            self._pointer = None
            canvas.clear_marks()
            return
        # One canvas tool at a time (issue #81): another tool's toggle
        # (e.g. the densitometer's Pick) turns off before this one runs.
        claim_canvas(canvas, self)
        canvas.set_tool("custom")
        canvas.set_custom_handler(self)
        self._sync_marks()

    def release_canvas(self):
        """Another canvas tool took the canvas (issue #81): go to ``Off``."""
        self._buttons["off"].set_active(True)

    def _on_radius_changed(self, scale):
        self._radius = float(scale.get_value())
        self._sync_marks()

    def _on_hardness_changed(self, scale):
        self._hardness = float(scale.get_value())

    def _on_current_changed(self, _path):
        """A file switch resets the brush: no source, no marks (issue #96)."""
        self._source = None
        self._pointer = None
        self._points = []
        self._stroking = False
        self._page.canvas.clear_marks()

    # --- the "custom" handler contract (issue #75, preview px) -----------

    def press(self, x, y, state):
        """Ctrl sets the clone source; otherwise a stroke starts here."""
        if self._mode == "off":
            return
        base = self._page.get_current_base()
        if state & Gdk.ModifierType.CONTROL_MASK:
            if base is None:
                return
            width, height = base.size
            self._source = (
                _clamp(x, 0.0, float(width)),
                _clamp(y, 0.0, float(height)),
            )
            self._sync_marks()
            return
        if self._mode == "clone" and self._source is None:
            _notify(self._page, NO_SOURCE_TEXT)
            return
        if base is None:
            return
        self._stroking = True
        self._points = [(float(x), float(y))]
        self._pointer = (float(x), float(y))
        self._sync_marks()

    def drag(self, x, y):
        if self._mode == "off":
            return
        self._pointer = (float(x), float(y))
        if self._stroking:
            self._add_point(x, y)
        self._sync_marks()

    def release(self, x, y):
        """End the stroke: exactly one ``page.commit_recipe`` per press."""
        if self._mode == "off":
            return
        self._pointer = (float(x), float(y))
        if self._stroking:
            self._add_point(x, y)
            self._stroking = False
            self._commit_stroke()
        self._sync_marks()

    def _add_point(self, x, y):
        if len(self._points) >= retouch.MAX_POINTS:
            return
        point = (float(x), float(y))
        if self._points and point == self._points[-1]:
            return
        self._points.append(point)

    # --- one stroke -> one undo step -------------------------------------

    def _commit_stroke(self):
        page = self._page
        base = page.get_current_base()
        recipe = page.get_current_recipe()
        if base is None or recipe is None or not self._points:
            return
        if self._mode == "clone" and self._source is None:
            _notify(page, NO_SOURCE_TEXT)
            return
        try:
            stroke = self._make_stroke(base.size)
            new = self._with_stroke(recipe, stroke)
        except ValueError as exc:
            _notify(page, str(exc))
            return
        self._points = []
        page.commit_recipe(new)

    def _make_stroke(self, size):
        """The stroke dict for the drag that just ended (decision D2).

        Points are canvas px over the base size, clamped to [0, 1]; the
        clone offset is the source's distance from the stroke's first
        point, clamped to [-1, 1]. The result is the op's own normalised
        stroke (its ``validate`` raises ValueError on anything else).
        """
        width, height = size
        points = [
            [_clamp(x / width, 0.0, 1.0), _clamp(y / height, 0.0, 1.0)]
            for x, y in self._points
        ]
        stroke = {
            "mode": self._mode,
            "points": points,
            "radius": self._radius,
            "hardness": self._hardness,
        }
        if self._mode == "clone":
            source_x, source_y = self._source
            start_x, start_y = self._points[0]
            stroke["offset"] = [
                _clamp((source_x - start_x) / width, -1.0, 1.0),
                _clamp((source_y - start_y) / height, -1.0, 1.0),
            ]
        return retouch.validate({"strokes": [stroke]})["strokes"][0]

    def _with_stroke(self, recipe, stroke):
        """A NEW Recipe with ``stroke`` appended to its ``retouch`` op.

        The op is created when missing and the ops list stays in
        ``ops.CANONICAL_ORDER``. ``Recipe`` re-validates everything, so
        the op's own limits (e.g. the 500-stroke cap) raise ValueError
        here instead of committing a recipe the engine would refuse.
        """
        ops_list = []
        seen = False
        for op in recipe.ops:
            if op["op"] != retouch.ID:
                ops_list.append(op)
                continue
            seen = True
            merged = dict(op)
            merged["strokes"] = list(op["strokes"]) + [stroke]
            ops_list.append(merged)
        if not seen:
            ops_list.append({
                "op": retouch.ID,
                "v": retouch.VERSION,
                "strokes": [stroke],
            })
        ops_list.sort(key=lambda op: oplib.CANONICAL_ORDER.index(op["op"]))
        return Recipe(
            ops=ops_list, source=recipe.source, output=recipe.output, app=recipe.app
        )

    # --- marks + pointer -------------------------------------------------

    def _on_motion(self, x, y):
        if self._previous_motion is not None:
            self._previous_motion(x, y)
        if self._mode == "off":
            return
        self._pointer = (float(x), float(y))
        self._sync_marks()

    def _sync_marks(self):
        """Redraw the ``source`` and ``brush`` marks for the current state."""
        canvas = self._page.canvas
        if self._mode == "off":
            canvas.clear_marks()
            return
        base = self._page.get_current_base()
        if base is None:
            canvas.clear_marks()
            return
        radius_px = self._radius * max(base.size)
        marks = []
        if self._source is not None:
            marks.append({
                "x": self._source[0],
                "y": self._source[1],
                "r": radius_px,
                "kind": "source",
            })
        if self._pointer is not None:
            marks.append({
                "x": self._pointer[0],
                "y": self._pointer[1],
                "r": radius_px,
                "kind": "brush",
            })
        if marks:
            canvas.set_marks(marks)
        else:
            canvas.clear_marks()
