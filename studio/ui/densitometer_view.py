"""The densitometer on the Edit pane: pinned points + readouts (issue #81).

An Edit-pane extension (issue #75's ``attach_to_edit_page`` seam):

- the canvas toolbar gains a ``Pick`` toggle. With it on, the cursor
  line reads under the pointer (and goes back to ``—`` when the pointer
  leaves the canvas) and **Shift+click pins** the point (up to
  :data:`studio.ops.densitometer.MAX_POINTS`, 8). Pick shares the canvas
  with the Retouch brush through ``tools._common.claim_canvas``, so
  turning one on turns the other off;
- the settings column gains a ``Densitometer`` section: ``Units``
  (RGB 0–255, RGB %, HSL, LAB (D50), Density) and ``Sample`` (the
  1 × 1, 3 × 3 or 5 × 5 preview px averaging box for new points and the cursor
  readout), the cursor readout, and one row per pinned point showing
  ``before → after`` with a remove button.

Pinning or removing a point is ONE ``page.commit_recipe`` call — one
undo step — on the ``densitometer`` op, which stores the points
(normalised, see :mod:`studio.ops.densitometer`) and never renders. The
points therefore follow undo/redo and survive Save Edited Copy with the
file's settings sidecar. They are file-specific (decision D4): copy,
paste and presets never carry them.

**Before** is the file as opened, **after** the current live render.
Both are read at preview size — ``render.proxy_image``, the reduction
``render_proxy`` renders the live preview from (long edge at most
1200 px) — so a point's two
readings always cover the same part of the photo. The Edit pane works
on an 8-bit image, so a 16-bit file is read at its 8-bit preview
values (0–255), never its own 16-bit ones; the section's note says so
(River, 2026-12-21). All maths is in :mod:`studio.measure`.

The point rows are rebuilt only when the pinned points change (or on a
file switch); a live render or a ``Units`` change rewrites their
readings in place (Luz, PR #164 review).

Only :func:`attach_to_edit_page` is public (the page's extension entry
point); everything else is private to this module.

Issue: https://github.com/NRC2021/densilume/issues/81

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_densitometer_view -v
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, Gtk  # noqa: E402

from .. import measure  # noqa: E402
from .. import ops as oplib  # noqa: E402
from .. import render  # noqa: E402
from ..ops import densitometer  # noqa: E402
from ..recipe import Recipe  # noqa: E402
from .tools._common import (  # noqa: E402
    claim_canvas,
    release_canvas,
    set_accessible_label,
)

# --- fixed UI strings (issue #81 — quote these into the manual verbatim) ---

PICK_LABEL = "Pick"
PICK_TOOLTIP = (
    "Pick: Shift+click pins a densitometer point (up to 8); "
    "the Cursor line reads under the pointer"
)
SECTION_TITLE = "Densitometer"
UNITS_LABEL = "Units"
SAMPLE_LABEL = "Sample"
#: The ``Sample`` choices, one per ``measure.RADII`` entry.
#: Preview px, because readings are taken at preview size: on a scan
#: above 1200 px one preview pixel already averages several file pixels
#: (honest labelling; River's answer on PR #164).
SAMPLE_LABELS = {1: "1 × 1 preview px", 3: "3 × 3 preview px", 5: "5 × 5 preview px"}
CURSOR_TEXT = "Cursor: {before} → {after}"
POINT_TEXT = "{number}: {before} → {after}"
REMOVE_TOOLTIP = "Remove point {number}"
NO_POINTS_TEXT = "No pinned points. Turn on Pick and Shift+click the image to pin up to 8."
FULL_TEXT = "Up to 8 points can be pinned — remove one first"
#: Always shown: it is true of every file (an 8-bit file's preview values
#: are its own), and the page has no bit-depth probe to show it only for
#: 16-bit files (River, 2026-12-21: say a 16-bit file is read at its
#: 8-bit preview values).
NOTE_TEXT = (
    "Before is the file as opened, after is the current render, both read "
    "at preview size. A 16-bit file is read at its 8-bit preview values "
    "(0–255), not at its own 16-bit values. LAB is relative to D50."
)
#: Shown where a reading cannot be made (off the image, or no render).
NO_READING = "—"


def _notify(widget, title):
    """Raise a toast on the main window's overlay (issue #56).

    The overlay lives on ``StudioWindow`` (issue #14); the page reaches
    it through its toplevel. Test roots without the overlay are a
    silent no-op.
    """
    root = widget.get_ancestor(Gtk.Window)
    if root is not None and hasattr(root, "_show_toast"):
        root._show_toast(title)


def _modifier_state(widget):
    """The keyboard's current modifier mask, or 0 when it cannot be read.

    The canvas's Pick callback carries only the point, so Shift is read
    from the seat's keyboard at the click (tests patch this function).
    """
    try:
        seat = widget.get_display().get_default_seat()
        keyboard = seat.get_keyboard() if seat is not None else None
        return keyboard.get_modifier_state() if keyboard is not None else 0
    except Exception:
        return 0


def attach_to_edit_page(page):
    """Add the densitometer to ``page`` (issue #75 extension entry point)."""
    _Densitometer(page)


class _Densitometer:
    """The densitometer state; one instance per Edit page.

    Canvas coordinates are PREVIEW px (``page.canvas`` promises preview
    px == full-res base px); points leave normalised.
    """

    def __init__(self, page):
        self._page = page
        self._units = measure.UNITS[0]
        self._radius = measure.DEFAULT_RADIUS
        self._pointer = None        # last canvas point, preview px
        self._before = None         # the file at preview size
        self._before_source = None  # the base image _before was made from
        self._after = None          # the latest live render, or None
        self._previous_pick = None
        self._expander = None       # the section, built on the first file open
        #: The points the current rows were built for (None: rebuild), and
        #: each row's reading label, updated in place between rebuilds.
        self._row_points = None
        self._row_labels = []
        self._build_toolbar()
        canvas = page.canvas
        self._previous_motion = canvas.on_motion
        canvas.on_motion = self._on_motion
        self._previous_leave = canvas.on_leave
        canvas.on_leave = self._on_leave
        page.add_current_changed_callback(self._on_current_changed)
        page.add_render_callback(self._on_render)

    # --- widgets ----------------------------------------------------------

    def _build_toolbar(self):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self._pick_button = Gtk.ToggleButton(label=PICK_LABEL)
        self._pick_button.set_tooltip_text(PICK_TOOLTIP)
        set_accessible_label(self._pick_button, PICK_TOOLTIP)
        self._pick_button.connect("toggled", self._on_pick_toggled)
        box.append(self._pick_button)
        self._page.add_canvas_tool(box)

    def _ensure_section(self):
        """Build the Densitometer section once, on the first file open.

        Built lazily like the Guide's widgets (``studio/ui/guide.py``),
        so it sits below them in the page's header slot.
        """
        if self._expander is not None:
            return
        self._expander = Gtk.Expander(label=SECTION_TITLE)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        content.set_margin_top(4)
        content.set_margin_start(6)

        choices = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        choices.append(Gtk.Label(label=UNITS_LABEL))
        self._units_dropdown = Gtk.DropDown.new_from_strings(
            [measure.UNIT_LABELS[units] for units in measure.UNITS]
        )
        self._units_dropdown.set_tooltip_text(UNITS_LABEL)
        set_accessible_label(self._units_dropdown, UNITS_LABEL)
        self._units_dropdown.connect("notify::selected", self._on_units_changed)
        choices.append(self._units_dropdown)
        choices.append(Gtk.Label(label=SAMPLE_LABEL))
        self._sample_dropdown = Gtk.DropDown.new_from_strings(
            [SAMPLE_LABELS[radius] for radius in measure.RADII]
        )
        self._sample_dropdown.set_selected(measure.RADII.index(self._radius))
        self._sample_dropdown.set_tooltip_text(SAMPLE_LABEL)
        set_accessible_label(self._sample_dropdown, SAMPLE_LABEL)
        self._sample_dropdown.connect("notify::selected", self._on_sample_changed)
        choices.append(self._sample_dropdown)
        content.append(choices)

        self._cursor_label = self._wrapping_label()
        content.append(self._cursor_label)
        self._points_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        content.append(self._points_box)
        note = self._wrapping_label(NOTE_TEXT)
        note.add_css_class("dim-label")
        content.append(note)

        self._expander.set_child(content)
        self._page.add_header_widget(self._expander)

    @staticmethod
    def _wrapping_label(text=""):
        label = Gtk.Label(label=text)
        label.set_halign(Gtk.Align.START)
        label.set_xalign(0.0)
        label.set_wrap(True)
        label.set_selectable(True)
        return label

    # --- the Pick tool (shares the canvas with the Retouch brush) --------

    def _on_pick_toggled(self, button):
        canvas = self._page.canvas
        if button.get_active():
            claim_canvas(canvas, self)  # the Retouch brush goes Off first
            self._previous_pick = canvas.on_pick
            canvas.on_pick = self._on_pick
            canvas.set_tool("pick")
            if self._expander is not None:
                self._expander.set_expanded(True)
            return
        release_canvas(canvas, self)
        if canvas.on_pick == self._on_pick:
            canvas.on_pick = self._previous_pick
        self._previous_pick = None
        if canvas.get_tool() == "pick":
            canvas.set_tool("pan")

    def release_canvas(self):
        """Another canvas tool took the canvas: turn Pick off (issue #81)."""
        self._pick_button.set_active(False)

    def _on_pick(self, x, y):
        """A Pick click: Shift pins the point, a plain click reads it."""
        if _modifier_state(self._page.canvas) & Gdk.ModifierType.SHIFT_MASK:
            self.pin(x, y)
            return
        self._pointer = (float(x), float(y))
        self._update_cursor()

    # --- pin / remove: one commit_recipe each (one undo step) ------------

    def _points(self):
        """The current file's pinned points (a NEW list), or []."""
        recipe = self._page.get_current_recipe()
        if recipe is None:
            return []
        for op in recipe.ops:
            if op["op"] == densitometer.ID:
                return [list(point) for point in op["points"]]
        return []

    def pin(self, x, y):
        """Pin the preview-px point ``(x, y)``; True when it was pinned."""
        base = self._page.get_current_base()
        recipe = self._page.get_current_recipe()
        if base is None or recipe is None:
            return False
        width, height = base.size
        if not (0.0 <= x < width and 0.0 <= y < height):
            return False
        points = self._points()
        if len(points) >= densitometer.MAX_POINTS:
            _notify(self._page, FULL_TEXT)
            return False
        u, v = measure.normalise_point(x, y, base.size)
        return self._commit(recipe, points + [[u, v, self._radius]])

    def remove(self, index):
        """Remove pinned point ``index`` (0-based); True when one was removed."""
        recipe = self._page.get_current_recipe()
        points = self._points()
        if recipe is None or not 0 <= index < len(points):
            return False
        del points[index]
        return self._commit(recipe, points)

    def _commit(self, recipe, points):
        """ONE ``commit_recipe`` with the op holding ``points`` (none: no op)."""
        ops_list = [op for op in recipe.ops if op["op"] != densitometer.ID]
        if points:
            ops_list.append(
                {"op": densitometer.ID, "v": densitometer.VERSION, "points": points}
            )
        ops_list.sort(key=lambda op: oplib.CANONICAL_ORDER.index(op["op"]))
        try:
            new = Recipe(
                ops=ops_list, source=recipe.source, output=recipe.output, app=recipe.app
            )
        except ValueError as exc:
            _notify(self._page, str(exc))
            return False
        committed = self._page.commit_recipe(new)
        self._refresh()
        return committed

    # --- readings ---------------------------------------------------------

    def _before_image(self):
        """The current file at preview size (cached per base image)."""
        base = self._page.get_current_base()
        if base is None:
            self._before = None
            self._before_source = None
            return None
        if base is not self._before_source:
            self._before = render.proxy_image(base)
            self._before_source = base
        return self._before

    def _after_image(self):
        """The latest render; the file itself while nothing renders."""
        if self._after is not None:
            return self._after
        recipe = self._page.get_current_recipe()
        if recipe is not None and not oplib.step_labels(recipe.ops):
            return self._before_image()
        return None

    def _reading(self, image, u, v, radius):
        if image is None:
            return NO_READING
        try:
            rgb = measure.sample_normalised(image, u, v, radius)
            return measure.format_reading(rgb, self._units)
        except ValueError:
            return NO_READING

    def _readings(self, u, v, radius):
        """``(before_text, after_text)`` at the normalised point."""
        return (
            self._reading(self._before_image(), u, v, radius),
            self._reading(self._after_image(), u, v, radius),
        )

    # --- refresh ------------------------------------------------------------

    def _refresh(self):
        """Show the point rows and canvas squares; update the cursor line.

        The rows are rebuilt only when the pinned points differ from the
        ones they were built for (pin, remove, undo, redo, file switch).
        Otherwise — a live render, a ``Units`` change — each row keeps its
        widgets and only its reading text is rewritten.
        """
        if self._expander is None:
            return
        points = self._points()
        base = self._page.get_current_base()
        before = self._before_image()
        texts = []
        for index, (u, v, radius) in enumerate(points):
            before_text, after_text = self._readings(u, v, radius)
            texts.append(
                POINT_TEXT.format(number=index + 1, before=before_text, after=after_text)
            )
        key = tuple(tuple(point) for point in points)
        if key != self._row_points:
            self._rebuild_rows(texts)
            self._row_points = key
            if points:
                self._expander.set_expanded(True)
        else:
            for label, text in zip(self._row_labels, texts):
                if label.get_text() != text:
                    label.set_text(text)
        self._update_marks(points, base, before)
        self._update_cursor()

    def _rebuild_rows(self, texts):
        """Replace every point row: one per text, or the no-points line."""
        while (child := self._points_box.get_first_child()) is not None:
            self._points_box.remove(child)
        self._row_labels = []
        if not texts:
            empty = self._wrapping_label(NO_POINTS_TEXT)
            empty.add_css_class("dim-label")
            self._points_box.append(empty)
        for index, text in enumerate(texts):
            self._points_box.append(self._point_row(index, text))

    def _point_row(self, index, text):
        number = index + 1
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        label = self._wrapping_label(text)
        label.set_hexpand(True)
        self._row_labels.append(label)
        row.append(label)
        button = Gtk.Button(icon_name="list-remove-symbolic")
        tooltip = REMOVE_TOOLTIP.format(number=number)
        button.set_tooltip_text(tooltip)
        set_accessible_label(button, tooltip)
        button.set_valign(Gtk.Align.START)
        button.connect("clicked", lambda _button: self.remove(index))
        row.append(button)
        return row

    def _update_marks(self, points, base, before):
        """One square per point, numbered, sized like its sampled box."""
        canvas = self._page.canvas
        if base is None or not points:
            canvas.set_measure_points([])
            return
        width, height = base.size
        # The readings come from the preview-size image, so each square is
        # centred on the preview pixel actually sampled, scaled back to file
        # px. Centring on the clicked file pixel instead put it up to half a
        # preview pixel off on a large scan (Luz, PR #164 review).
        grid = before if before is not None and before.width and before.height else base
        scale_x = width / grid.width
        scale_y = height / grid.height
        marks = []
        for index, (u, v, radius) in enumerate(points):
            column, row = measure.pixel_of(u, v, grid.size)
            marks.append({
                "x": (column + 0.5) * scale_x,
                "y": (row + 0.5) * scale_y,
                "size": radius * scale_x,
                "label": str(index + 1),
            })
        canvas.set_measure_points(marks)

    def _update_cursor(self):
        if self._expander is None:
            return
        base = self._page.get_current_base()
        if self._pointer is None or base is None:
            self._cursor_label.set_text(
                CURSOR_TEXT.format(before=NO_READING, after=NO_READING)
            )
            return
        x, y = self._pointer
        width, height = base.size
        if not (0.0 <= x < width and 0.0 <= y < height):
            before_text = after_text = NO_READING
        else:
            u, v = measure.normalise_point(x, y, base.size)
            before_text, after_text = self._readings(u, v, self._radius)
        self._cursor_label.set_text(
            CURSOR_TEXT.format(before=before_text, after=after_text)
        )

    # --- page / canvas events ---------------------------------------------

    def _on_motion(self, x, y):
        if self._previous_motion is not None:
            self._previous_motion(x, y)
        self._pointer = (float(x), float(y))
        self._update_cursor()

    def _on_leave(self):
        """The pointer left the canvas: the cursor line goes back to ``—``."""
        if self._previous_leave is not None:
            self._previous_leave()
        self._pointer = None
        self._update_cursor()

    def _on_render(self, image):
        self._after = image
        self._refresh()

    def _on_current_changed(self, path):
        """A file switch: drop the old file's images; show its points."""
        self._after = None
        self._pointer = None
        self._before = None
        self._before_source = None
        self._row_points = None  # a new file: its rows are built afresh
        if path is not None:
            self._ensure_section()
        self._refresh()

    def _on_units_changed(self, dropdown, _param):
        index = dropdown.get_selected()
        if 0 <= index < len(measure.UNITS):
            self._units = measure.UNITS[index]
        self._refresh()

    def _on_sample_changed(self, dropdown, _param):
        index = dropdown.get_selected()
        if 0 <= index < len(measure.RADII):
            self._radius = measure.RADII[index]
        self._update_cursor()
