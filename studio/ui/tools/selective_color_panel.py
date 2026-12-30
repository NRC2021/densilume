"""Selective colour tool: change one range of colours (issue #83, PAR-16).

The ``Selective colour`` rows of the reusable AdjustmentPanel:

- ``Colour range`` picks the range the rows below edit: ``Reds``,
  ``Yellows``, ``Greens``, ``Cyans``, ``Blues``, ``Magentas``,
  ``Custom 1`` or ``Custom 2``. Choosing a range is view-only — it
  never emits a change;
- ``Hue shift`` (degrees), ``Saturation`` and ``Lightness`` (percent)
  edit the selected range. ``Hue shift`` reaches only
  ``±hue_shift_cap(width)``
  (:func:`studio.ops.selective_color.hue_shift_cap`; 34° at the
  default width 60°), the largest shift the op applies, which keeps
  neighbouring hues from crossing;
- ``Custom hue`` (degrees) sets a custom range's centre; it shows only
  while ``Custom 1`` or ``Custom 2`` is selected;
- ``Pick Hue``, on that row, is a pipette (issue #179): the page samples
  the clicked spot where ``selective_color`` acts and calls
  :meth:`SelectiveColorTool.set_range_center`, ONE change. Choosing
  another range, Beginner or a grey file ends a pick that is still
  waiting, since each hides or locks its button;
- ``Range width`` (degrees) is the falloff shared by every range.
  Changing it moves the ``Hue shift`` bounds; narrowing it below a
  range's stored shift clamps that shift to the new cap, in the same
  single change;
- ``Show affected area`` is a view-only switch: while it is on, the
  live preview shows the selected range's weight as grey levels (white
  = fully affected, black = untouched). It never changes the recipe or
  a saved file.

The mask is computed on the image the op actually receives: the live
crop rendered through the recipe's ops that run BEFORE
``selective_color`` (cached until that crop or those ops change). That
render can take most of a second (Smart Heal), so it runs on the
live-preview worker, never on the GTK thread: ``affected_area_view``
snapshots the settings on the GTK thread and returns the drawing for the
worker (issue #295).

A custom range's centre is kept in the recipe as soon as it differs from
its default, even while the range changes no colour yet (issue #179):
picking or typing the hue is the first step of using a custom range, so
it can be undone and is still there when the file is opened again.

Issue: https://github.com/NRC2021/densilume/issues/83
Issue: https://github.com/NRC2021/densilume/issues/179
"""

import json

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import ops, render  # noqa: E402
from ...ops import selective_color as sc  # noqa: E402
from ...recipe import Recipe  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_row,
    spin_value,
)

#: The group heading row's title.
TITLE = "Selective colour"

#: ``Colour range`` items, in :data:`studio.ops.selective_color.RANGES` order.
RANGE_LABELS = (
    "Reds",
    "Yellows",
    "Greens",
    "Cyans",
    "Blues",
    "Magentas",
    "Custom 1",
    "Custom 2",
)

RANGE_TOOLTIP = "The range of colours the rows below change"
SINGLE_BAND_TOOLTIP = "This file has one grey channel, so there is no colour to select"

#: The view-only mask switch, documented verbatim in the user manual.
MASK_LABEL = "Show affected area"
MASK_SUBTITLE = "View only — saved files never carry it"
MASK_TOOLTIP = (
    "Show the selected range's reach on the live preview: white where a "
    "pixel is fully affected, black where it is untouched"
)

#: The custom ranges (the only ones with a settable centre).
CUSTOM_RANGES = tuple(name for name, _ in sc.CUSTOM_DEFAULTS)

#: The custom range's pipette (issue #179), documented verbatim in the
#: user manual.
PICK_HUE_LABEL = "Pick Hue"
PICK_HUE_TOOLTIP = "Click a colour in the image to centre this custom range on it"


class _UpstreamCache:
    """One crop's render through the ops before ``selective_color`` (issue #295).

    Live-preview workers read and fill it. The ``(key, image)`` pair is
    replaced as one tuple, so a reader never pairs one key with another
    key's image; two workers that both miss just render twice. Cached
    until those ops change; ``set_source_image`` starts a new cache.
    """

    def __init__(self):
        self.entry = None

    def render(self, source, upstream):
        """``source`` rendered through the ``upstream`` ops (proxy size)."""
        key = json.dumps(upstream, sort_keys=True)
        entry = self.entry
        if entry is not None and entry[0] == key:
            return entry[1]
        image = render.render_proxy(source, Recipe(ops=upstream))
        self.entry = (key, image)
        return image


def _numeric_controls():
    """Every range's params map to the shared rows (issue #87).

    The rows edit the range ``Colour range`` selects, so Expert mode
    builds no per-range rows: :meth:`SelectiveColorTool.show_param`
    selects the range a param belongs to.
    """
    controls = {}
    for name in sc.RANGES:
        controls[f"{name}_hue"] = ("hue_row",)
        controls[f"{name}_saturation"] = ("saturation_row",)
        controls[f"{name}_lightness"] = ("lightness_row",)
    for name in CUSTOM_RANGES:
        controls[f"{name}_center"] = ("center_row",)
    controls["width"] = ("width_row",)
    return controls


class SelectiveColorTool(Tool):
    OP_ID = sc.ID
    NUMERIC_CONTROLS = _numeric_controls()
    #: Saturation and Lightness show percent (the op stores -1..1).
    CONTROL_SCALES = {
        f"{name}_{key}": 100
        for name in sc.RANGES
        for key in ("saturation", "lightness")
    }

    def __init__(self, on_changed):
        super().__init__(on_changed)
        #: Every op param (validated defaults = identity).
        self._values = sc.validate({})
        #: The live crop the panel was fed and the cached pre-op render.
        self._source = None
        self._upstream_cache = _UpstreamCache()
        #: ``Show affected area`` was on when Beginner hid it (issue #87):
        #: Expert turns it back on.
        self._mask_suspended = False

        self.range_row = Adw.ComboRow(title=TITLE)
        self.range_row.set_subtitle("Colour range")
        self.range_row.set_model(Gtk.StringList.new(list(RANGE_LABELS)))
        self.range_row.set_tooltip_text(RANGE_TOOLTIP)
        set_accessible_label(self.range_row, "Selective colour range")
        self.range_row.connect("notify::selected", self._on_range_selected)

        # Bounds are ±hue_shift_cap(width), set by _sync_rows.
        cap = sc.hue_shift_cap(sc.DEFAULT_WIDTH)
        self.hue_row = spin_row(
            "Hue shift", "Degrees; positive turns red toward yellow",
            0, -cap, cap, 1, 10,
        )
        self.hue_row.set_tooltip_text(
            "Rotate the selected range's hue; the wider the range, the further it can turn"
        )
        set_accessible_label(self.hue_row, "Hue shift (selective colour)")
        self.saturation_row = spin_row(
            "Saturation", "Percent; -100 turns the range grey", 0, -100, 100, 1, 10
        )
        self.saturation_row.set_tooltip_text(
            "Change the selected range's saturation, -100 to 100 percent"
        )
        set_accessible_label(self.saturation_row, "Saturation (selective colour)")
        self.lightness_row = spin_row(
            "Lightness", "Percent; toward white or black", 0, -100, 100, 1, 10
        )
        self.lightness_row.set_tooltip_text(
            "Lighten or darken the selected range, -100 to 100 percent"
        )
        set_accessible_label(self.lightness_row, "Lightness (selective colour)")
        for key, row in self._adjust_rows():
            row.connect("notify::value", self._make_adjust_handler(key))

        self.center_row = spin_row(
            "Custom hue", "Centre of the custom range, in degrees",
            0, 0, 359, 1, 10,
        )
        self.center_row.set_tooltip_text(
            "The hue this custom range is centred on: 0 red, 60 yellow, "
            "120 green, 180 cyan, 240 blue, 300 magenta"
        )
        set_accessible_label(self.center_row, "Custom hue (selective colour)")
        self.center_row.connect("notify::value", self._on_center_changed)
        self.pick_hue_button = self._make_pipette(
            "hue", PICK_HUE_LABEL, PICK_HUE_TOOLTIP,
            f"{PICK_HUE_LABEL} for selective colour",
        )
        self.center_row.add_suffix(self.pick_hue_button)

        self.width_row = spin_row(
            "Range width", "Degrees each range reaches from its centre",
            sc.DEFAULT_WIDTH, 10, 180, 5, 15,
        )
        self.width_row.set_tooltip_text(
            "How far around the colour wheel every range reaches, 10 to 180 degrees"
        )
        set_accessible_label(self.width_row, "Range width (selective colour)")
        self.width_row.connect("notify::value", self._on_width_changed)

        self.mask_row = Adw.SwitchRow(title=MASK_LABEL)
        self.mask_row.set_subtitle(MASK_SUBTITLE)
        self.mask_row.set_tooltip_text(MASK_TOOLTIP)
        set_accessible_label(self.mask_row, f"{MASK_LABEL} (selective colour)")
        self.mask_row.connect("notify::active", self._on_mask_toggled)

        self.rows = [
            self.range_row,
            self.hue_row,
            self.saturation_row,
            self.lightness_row,
            self.center_row,
            self.width_row,
            self.mask_row,
        ]
        self._sync_rows()

    # --- helpers ----------------------------------------------------------

    def _adjust_rows(self):
        return (
            ("hue", self.hue_row),
            ("saturation", self.saturation_row),
            ("lightness", self.lightness_row),
        )

    def selected_range(self):
        """The op's name for the selected range, e.g. ``"red"``."""
        index = int(self.range_row.get_selected())
        if not 0 <= index < len(sc.RANGES):
            index = 0
        return sc.RANGES[index]

    def selected_range_label(self):
        """The selected range as ``Colour range`` names it, e.g. ``"Custom 1"``."""
        return RANGE_LABELS[sc.RANGES.index(self.selected_range())]

    def range_center(self, name):
        """The centre hue of range ``name`` in degrees."""
        return sc.range_center(self._values, name)

    def set_range_center(self, name, hue):
        """Centre custom range ``name`` on ``hue`` degrees (a pick); emits ONCE."""
        if name not in CUSTOM_RANGES:
            raise ValueError(f"only a custom range has a settable hue, got {name!r}")
        self._values = sc.validate({**self._values, f"{name}_center": hue})
        self._sync_rows()
        self._emit()

    def _sync_rows(self, sender=None):
        """Show the selected range's values in the rows (never emits).

        ``sender`` is the row whose own handler is running: it is not
        written back when it already shows its stored value
        (:func:`load_spin`).
        """
        was_loading = self._loading
        self._loading = True
        try:
            name = self.selected_range()
            # Bounds first, so the value is shown inside them. A loaded
            # shift beyond the cap shows as the cap (what renders) and
            # stays stored as it is: loading never rewrites a recipe.
            cap = sc.hue_shift_cap(self._values["width"])
            self.hue_row.set_range(-cap, cap)
            load_spin(self.hue_row, max(-cap, min(cap, self._values[f"{name}_hue"])))
            load_spin(self.saturation_row, self._values[f"{name}_saturation"] * 100.0)
            load_spin(self.lightness_row, self._values[f"{name}_lightness"] * 100.0)
            custom = name in CUSTOM_RANGES
            self.center_row.set_visible(custom)
            if custom:
                load_spin(self.center_row, self._values[f"{name}_center"] % 360.0)
            load_spin(self.width_row, self._values["width"], sender)
        finally:
            self._loading = was_loading

    # --- Expert mode (issue #87) -------------------------------------------

    def show_param(self, name):
        """Select the range ``name`` belongs to (view only; never emits)."""
        range_name = name.rsplit("_", 1)[0]
        if range_name in sc.RANGES:
            self.range_row.set_selected(sc.RANGES.index(range_name))

    def _add_control_reset(self, row, action=None):
        """``Custom hue`` resets to the selected custom range's own centre."""
        if row is self.center_row:
            action = self._reset_center
        super()._add_control_reset(row, action)

    def _reset_center(self, _button):
        default = dict(sc.CUSTOM_DEFAULTS).get(self.selected_range())
        if default is not None:
            self._reset_control(self.center_row, default)

    # --- state I/O --------------------------------------------------------

    def set_params(self, params):
        """Show ``params`` (or identity when None); never emits.

        The selected range is a view setting and stays as it is.
        """
        self._loading = True
        try:
            values = sc.validate({})
            for key, value in (params or {}).items():
                if key in values:
                    values[key] = value
            self._values = sc.validate(values)
            self._sync_rows()
        finally:
            self._loading = False

    def _params(self):
        if sc.is_identity(self._values) and all(
            self._values[f"{name}_center"] == default
            for name, default in sc.CUSTOM_DEFAULTS
        ):
            return None
        return dict(self._values)

    def set_single_band(self, single_band):
        """Lock the tool on a grey file (no colour to select); never emits."""
        if single_band:
            self._cancel_pipette()
        self._loading = True
        try:
            if single_band:
                self.mask_row.set_active(False)
                # A grey file has no colour range to show: Expert must not
                # bring back a mask Beginner suspended on a colour file.
                self._mask_suspended = False
            self._set_rows_locked(single_band)
            self.range_row.set_tooltip_text(
                SINGLE_BAND_TOOLTIP if single_band else RANGE_TOOLTIP
            )
        finally:
            self._loading = False

    def set_expert(self, expert):
        """Beginner hides this tool, ``Show affected area`` included (issue #87).

        It must not leave the mask on with no way to turn it off: suspend
        it and bring it back in Expert, as Levels does for ``Show
        clipping`` (Luz, PR #166 review). View only: never emits a recipe
        change; the toggle's handler sends ``view-changed``. A waiting
        ``Pick Hue`` ends too (issue #179).
        """
        was_expert = self.is_expert()
        super().set_expert(expert)
        if was_expert and not self.is_expert():
            self._cancel_pipette()
            self._mask_suspended = self.mask_row.get_active()
            self.mask_row.set_active(False)
        elif not was_expert and self.is_expert() and self._mask_suspended:
            self._mask_suspended = False
            self.mask_row.set_active(True)

    # --- the affected-area mask (view only) -------------------------------

    def set_source_image(self, image):
        """The live crop (a PIL image or None); never emits."""
        self._source = image
        # A new cache: a worker still drawing the old crop fills only the old one.
        self._upstream_cache = _UpstreamCache()

    def show_affected_area(self):
        """True while ``Show affected area`` is on (view only)."""
        return bool(self.mask_row.get_active())

    def affected_area_view(self, recipe):
        """The mask drawing for a live result, safe to run on a worker thread.

        Called on the GTK thread: it snapshots the crop, the op's values,
        the selected range and the ops before ``selective_color`` in
        ``recipe`` (the panel's recipe), and returns ``draw(image)``, which
        gives a NEW RGB image: the selected range's weight mask at
        ``image``'s size, ``image`` being the live result. ``draw`` reads
        no widget and no later edit, so the live-preview worker runs it
        (issue #295). With no crop, ``image`` itself is weighed. Display
        only — the recipe and every saved file are unaffected.
        """
        source = self._source
        cache = self._upstream_cache
        values = dict(self._values)
        ranges = (self.selected_range(),)
        position = ops.CANONICAL_ORDER.index(self.OP_ID)
        upstream = [
            op for op in recipe.ops if ops.CANONICAL_ORDER.index(op["op"]) < position
        ]

        def draw(image):
            base = image if source is None else cache.render(source, upstream)
            shown = sc.mask_preview(base, values, ranges=ranges)
            if shown.size != image.size:
                shown = shown.resize(image.size)
            return shown

        return draw

    def affected_area_preview(self, image, recipe):
        """:meth:`affected_area_view` drawn at once, on the calling thread."""
        return self.affected_area_view(recipe)(image)

    # --- handlers ---------------------------------------------------------

    def _on_range_selected(self, _row, _pspec):
        if self._loading:
            return
        # Issue #179: a waiting pick was for the range that was selected.
        self._cancel_pipette()
        self._sync_rows()
        # View-only: the recipe is unchanged; the mask follows the range.
        if self.show_affected_area():
            self._emit_view_changed()

    def _make_adjust_handler(self, key):
        scale = 1.0 if key == "hue" else 100.0

        def handler(row, _pspec):
            if self._loading or not spin_edited(row):
                return
            name = self.selected_range()
            self._values[f"{name}_{key}"] = spin_value(row) / scale
            self._emit()

        return handler

    def _on_center_changed(self, row, _pspec):
        if self._loading or not spin_edited(row):
            return
        name = self.selected_range()
        if name not in CUSTOM_RANGES:
            return
        self._values[f"{name}_center"] = spin_value(row)
        self._emit()

    def _on_width_changed(self, row, _pspec):
        if self._loading or not spin_edited(row):
            return
        width = spin_value(row)
        self._values["width"] = width
        # A narrower width lowers every range's hue cap: clamp the stored
        # shifts with it, so this stays ONE change (_sync_rows moves the
        # Hue shift bounds under the loading guard).
        cap = sc.hue_shift_cap(width)
        for name in sc.RANGES:
            key = f"{name}_hue"
            self._values[key] = max(-cap, min(cap, self._values[key]))
        self._sync_rows(sender=row)
        self._emit()

    def _on_mask_toggled(self, _row, _pspec):
        # A view setting, not a recipe change: never _emit().
        self._emit_view_changed()
