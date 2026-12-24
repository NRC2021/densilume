"""Levels tool: histogram views and numeric level rows (issues #73, #77).

The Levels card of the reusable AdjustmentPanel:

- the ``Channel:`` selector (``RGB`` overlay / ``R`` / ``G`` / ``B`` /
  ``Luma``) and the ``Stacked`` layout toggle drive the histogram's
  view (issue #77) — view-only controls, they never emit a change;
- the three markers stay draggable on the histogram (issue #73), and
  drag the SELECTED channel's levels when a ``R``/``G``/``B`` view is
  active;
- numeric ``Black point`` / ``Mid gamma`` / ``White point`` SpinRows
  always edit the master values (issue #77, PAR-10); choosing ``R``,
  ``G`` or ``B`` reveals that channel's own rows (``Red levels`` …)
  with a ``Use master levels`` checkbox — unticking it (or editing the
  rows) creates the per-channel override, ticking it clears it back to
  the master values, and so does each row's ``Reset to default`` button
  (issue #87).

- ``Pick Black Point`` / ``Pick White Point`` (issue #80) are pipettes:
  the page samples the clicked spot where ``levels`` acts and calls
  :meth:`LevelsTool.apply_pick`, which sets every channel's own black
  (or white) point — ordinary ``r``/``g``/``b`` overrides, ONE change.

- In Beginner (issue #378, River's option A), a master edit — a
  ``Black point`` / ``Mid gamma`` / ``White point`` row or a histogram
  marker — also moves each channel's own levels by the same amount
  (:func:`moved_levels`), so after ``Auto tone`` or a pick the controls
  Beginner shows still change the picture and keep the colour
  correction. Expert edits only the master, as before.

Every edit path funnels through ``_params()``: the master triple plus
any explicit ``r``/``g``/``b`` overrides, or ``None`` when nothing is
set — so an untouched tool contributes no levels op at all.

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/77
Issue: https://github.com/NRC2021/densilume/issues/378
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import pipettes  # noqa: E402
from ...adjust import clamp_levels  # noqa: E402
from ..histogram_widget import CHANNEL_VIEWS, HistogramWidget  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_value,
)

#: ``Channel:`` dropdown items, in ``CHANNEL_VIEWS`` order (issue #77).
CHANNEL_LABELS = ("RGB", "R", "G", "B", "Luma")

#: Dropdown index -> the histogram's channel view.
CHANNEL_BY_INDEX = dict(enumerate(CHANNEL_VIEWS))

#: The op's per-channel key for each widget channel view (issue #77).
CHANNEL_PAIRS = (("r", "red"), ("g", "green"), ("b", "blue"))

#: Display names for the per-channel row sections (issue #77).
CHANNEL_NAMES = {"red": "Red", "green": "Green", "blue": "Blue"}

#: The Channel: dropdown's tooltips (documented in the user manual). On
#: a single-band grey file the per-channel levels cannot render, so the
#: view stays on RGB and the per-channel rows stay hidden.
CHANNEL_TOOLTIP = "Histogram view: the RGB overlay, one channel on its own, or luma"
CHANNEL_SINGLE_BAND_TOOLTIP = (
    "This file has one grey channel, so only the master levels apply"
)

#: The clipping-overlay toggle (issue #77), documented verbatim in
#: the user manual.
CLIPPING_LABEL = "Show clipping"
#: The black/white-point pipettes (issue #80), documented verbatim in
#: the user manual.
PICK_BLACK_LABEL = "Pick Black Point"
PICK_WHITE_LABEL = "Pick White Point"
PICK_BLACK_TOOLTIP = (
    "Click the darkest spot that should be black: its red, green and blue "
    "become each channel's black point"
)
PICK_WHITE_TOOLTIP = (
    "Click the brightest spot that should be white: its red, green and blue "
    "become each channel's white point"
)

CLIPPING_TOOLTIP = (
    "Mark the pixels the live preview clips: red where a channel is at 0, "
    "blue where a channel is at 255. View only — saved files never carry it"
)


def moved_levels(triple, start, master):
    """One channel's levels moved as the master moved from ``start`` (#378).

    "The same amount" (River's option A, issue #378): the black and
    white points shift by the same number of levels as the master's,
    and the mid gamma scales by the master's factor (``master`` mid /
    ``start`` mid, so it is left exactly as it was when the master's
    gamma did not change). The result is clamped like every levels
    triple (:func:`studio.adjust.clamp_levels`): black 0..254, white
    1..255 and kept above the black, gamma 0.1..10.0 — what
    ``studio/ops/levels.py``'s ``validate`` accepts.
    """
    black, mid, white = triple
    black += master[0] - start[0]
    white += master[2] - start[2]
    if master[1] != start[1]:
        mid = mid * master[1] / start[1]
    return clamp_levels(black, mid, white)


class LevelsTool(Tool):
    OP_ID = "levels"
    #: Beginner shows the histogram card and the master rows (River's
    #: decisions, issue #87, PR #166): no per-channel rows, and the card's
    #: ``Channel:`` view row stays hidden (see :meth:`set_expert`).
    ESSENTIAL_ROWS = ("card", "black_row", "mid_row", "white_row")
    NUMERIC_CONTROLS = {
        "black": ("black_row",),
        "mid": ("mid_row",),
        "white": ("white_row",),
    }
    #: The tool's Reset button sits on the Channel: row of the card.
    RESET_ANCHOR = "view_row"

    def __init__(self, on_changed):
        super().__init__(on_changed)
        #: True on a grey file (``set_single_band``): only the master
        #: levels apply, so the pipettes set those (issue #80).
        self._single_band = False
        #: True while Beginner mode holds back a Show clipping that was on
        #: in Expert (issue #87); Expert turns it back on.
        self._clipping_suspended = False
        #: The master triple the rows show, recorded by ``_sync_rows``. A
        #: marker drag moves the widget's master before it calls the
        #: tool, so this is the master the drag update started from.
        self._shown_master = (0, 1.0, 255)
        #: Where a run of Beginner master edits started (issue #378), or
        #: None: see :meth:`_follow_master`.
        self._follow_basis = None
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.card.add_css_class("card")
        self.card.add_css_class("levels-card")
        self.card.set_margin_top(6)
        self.card.set_margin_bottom(6)
        self.card.set_margin_start(2)
        self.card.set_margin_end(2)

        # --- view row: channel selector + stacked toggle (issue #77) ------
        view_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.view_row = view_row
        channel_label = Gtk.Label(label="Channel:")
        channel_label.add_css_class("dim-label")
        view_row.append(channel_label)
        self.channel_dropdown = Gtk.DropDown.new_from_strings(list(CHANNEL_LABELS))
        self.channel_dropdown.set_tooltip_text(CHANNEL_TOOLTIP)
        set_accessible_label(self.channel_dropdown, "Histogram channel")
        self.channel_dropdown.connect("notify::selected", self._on_channel_selected)
        view_row.append(self.channel_dropdown)
        self.stacked_toggle = Gtk.ToggleButton(label="Stacked")
        self.stacked_toggle.set_tooltip_text(
            "Show R, G and B as three stacked rows instead of one overlay"
        )
        set_accessible_label(self.stacked_toggle, "Stacked histogram view")
        self.stacked_toggle.connect("toggled", self._on_stacked_toggled)
        view_row.append(self.stacked_toggle)
        self.clipping_toggle = Gtk.ToggleButton(label=CLIPPING_LABEL)
        self.clipping_toggle.set_tooltip_text(CLIPPING_TOOLTIP)
        set_accessible_label(self.clipping_toggle, "Show clipped pixels")
        self.clipping_toggle.connect("toggled", self._on_clipping_toggled)
        view_row.append(self.clipping_toggle)
        self.card.append(view_row)

        levels_label = Gtk.Label(
            label="Levels — drag the black / mid / white markers"
        )
        levels_label.set_halign(Gtk.Align.START)
        levels_label.add_css_class("dim-label")
        self.card.append(levels_label)

        self.histogram = HistogramWidget()
        self.histogram.set_hexpand(True)
        self.histogram.set_tooltip_text(
            "R/G/B histogram of this exposure's preview crop; drag the "
            "markers to set the black point, mid gamma and white point"
        )
        set_accessible_label(self.histogram, "Histogram with level markers")
        self.histogram.on_levels_changed = self._on_levels
        self.card.append(self.histogram)

        # --- black/white-point pipettes (issue #80, PAR-13) ---------------
        pipette_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.black_pipette = self._make_pipette(
            "black", PICK_BLACK_LABEL, PICK_BLACK_TOOLTIP, "Pick the black point"
        )
        self.white_pipette = self._make_pipette(
            "white", PICK_WHITE_LABEL, PICK_WHITE_TOOLTIP, "Pick the white point"
        )
        pipette_row.append(self.black_pipette)
        pipette_row.append(self.white_pipette)
        self.card.append(pipette_row)

        # --- numeric master rows (issue #77) ------------------------------
        self.black_row = self._spin_row(
            "Black point", 0.0, 0.0, 255.0, 1.0, 10.0, 0
        )
        self.mid_row = self._spin_row(
            "Mid gamma", 1.0, 0.1, 10.0, 0.1, 1.0, 2
        )
        self.white_row = self._spin_row(
            "White point", 255.0, 0.0, 255.0, 1.0, 10.0, 0
        )
        for row in (self.black_row, self.mid_row, self.white_row):
            row.connect("notify::value", self._on_master_row_changed)

        # --- per-channel rows, revealed for R/G/B views (issue #77) -------
        self.channel_rows = {}
        #: each per-channel row -> its channel view ("red"/"green"/"blue")
        self._channel_row_view = {}
        channel_sections = []
        for _op_key, view in CHANNEL_PAIRS:
            name = CHANNEL_NAMES[view]
            section = Gtk.Label(label=f"{name} levels")
            section.set_halign(Gtk.Align.START)
            section.add_css_class("dim-label")
            black = self._spin_row("Black point", 0.0, 0.0, 255.0, 1.0, 10.0, 0)
            mid = self._spin_row("Mid gamma", 1.0, 0.1, 10.0, 0.1, 1.0, 2)
            white = self._spin_row("White point", 255.0, 0.0, 255.0, 1.0, 10.0, 0)
            row_handler = self._make_channel_row_handler(view)
            for row in (black, mid, white):
                row.connect("notify::value", row_handler)
                self._channel_row_view[row] = view
            use_master = Gtk.CheckButton(label="Use master levels")
            use_master.set_tooltip_text(
                f"Let {name} follow the master black / mid / white "
                "values (no per-channel override)"
            )
            set_accessible_label(use_master, f"Use master levels for {name}")
            use_master.set_active(True)  # None = follow master by default
            use_master.connect(
                "toggled", self._make_use_master_handler(view)
            )
            self.channel_rows[view] = {
                "section": section,
                "black": black,
                "mid": mid,
                "white": white,
                "use_master": use_master,
            }
            channel_sections.extend((section, black, mid, white, use_master))

        self.rows = [self.card, self.black_row, self.mid_row, self.white_row]
        self.rows.extend(channel_sections)
        for widget in channel_sections:
            widget.set_visible(False)  # hidden until R/G/B is selected
        # Mirror the widget defaults (identity master, every channel
        # following it) into the rows — sensitivity first: the channel
        # rows start insensitive while "Use master levels" is ticked.
        self._sync_rows()
        self._sync_channel_visibility()

    @staticmethod
    def _spin_row(title, value, lower, upper, step, page, digits):
        """One numeric level row (issue #77)."""
        row = Adw.SpinRow(title=title)
        row.set_adjustment(
            Gtk.Adjustment(
                value=value, lower=lower, upper=upper,
                step_increment=step, page_increment=page, page_size=0,
            )
        )
        row.set_digits(digits)
        return row

    def set_single_band(self, single_band):
        """Lock the view to RGB on a grey file (no per-channel rows); never emits."""
        self._single_band = bool(single_band)
        self._loading = True
        try:
            if single_band:
                self.channel_dropdown.set_selected(0)   # RGB
                self.histogram.set_channel(CHANNEL_BY_INDEX[0])
            self.channel_dropdown.set_sensitive(not single_band)
            self.channel_dropdown.set_tooltip_text(
                CHANNEL_SINGLE_BAND_TOOLTIP if single_band else CHANNEL_TOOLTIP
            )
            self._sync_channel_visibility()
        finally:
            self._loading = False

    def show_clipping(self):
        """True while the ``Show clipping`` overlay is on (view only)."""
        return self.clipping_toggle.get_active()

    def _on_clipping_toggled(self, _button):
        # A view setting, not a recipe change: never _emit().
        self._emit_view_changed()

    # --- state I/O --------------------------------------------------------

    def set_source_image(self, image):
        self.histogram.set_source(image)

    def set_source_histogram(self, histogram):
        """Feed counts made elsewhere (issue #352; see set_counts); never emits."""
        self.histogram.set_counts(histogram)

    def set_params(self, params):
        """Load master + per-channel values; never emits."""
        self._follow_basis = None   # loaded levels start a new run (#378)
        self._loading = True
        try:
            values = params or {}
            self.histogram.set_levels(
                values.get("black", 0),
                values.get("mid", 1.0),
                values.get("white", 255),
            )
            self.histogram.set_channel_levels(
                {
                    "red": values.get("r"),
                    "green": values.get("g"),
                    "blue": values.get("b"),
                }
            )
            self._sync_rows()
        finally:
            self._loading = False

    def apply_pick(self, kind, rgb):
        """A black (``kind="black"``) or white pipette pick; emits ONCE.

        ``rgb`` is the colour sampled where ``levels`` acts (the page
        renders the ops before it). Each channel's own black (or white)
        point becomes that channel's value
        (:func:`studio.pipettes.levels_with_pick`), so the picked spot
        renders to 0 (or 255) on R, G and B. The result is ordinary
        per-channel levels, visible in the R/G/B rows. On a grey file
        (``set_single_band``) the pick sets the master black (or white)
        point instead: that file shows only the master rows.
        """
        params = pipettes.levels_with_pick(
            self._params(), kind, rgb, single_band=self._single_band
        )
        self.set_params(params)
        self._emit()

    def _params(self):
        black, mid, white = clamp_levels(*self.histogram.get_levels())
        params = {"black": black, "mid": mid, "white": white}
        channel_levels = self.histogram.get_channel_levels()
        for op_key, view in CHANNEL_PAIRS:
            triple = channel_levels.get(view)
            if triple is not None:
                params[op_key] = list(triple)
        if (black, mid, white) == (0, 1.0, 255) and len(params) == 3:
            return None
        return params

    # --- issue #87: the per-channel rows are numeric controls too ----------

    def numeric_controls(self):
        """Add the per-channel rows under their ``r``/``g``/``b`` keys.

        Those params are deliberately absent from the op's ``PARAMS``
        (``studio/ops/levels.py``: ``None`` is their valid "follow the
        master" default), so no automatic row covers them — they are
        this tool's own rows (issue #77). Registering them here brings
        them under Expert mode's numeric-entry and reset checks (issue
        #87 probe: "every number field has a reset").
        """
        controls = super().numeric_controls()
        for op_key, view in CHANNEL_PAIRS:
            entry = self.channel_rows[view]
            controls[op_key] = [entry["black"], entry["mid"], entry["white"]]
        return controls

    def _add_control_reset(self, row, action=None):
        """A per-channel row's reset puts its CHANNEL back on the master.

        A channel's default is to follow the master levels, so the
        button clears that channel's override (as ``Use master levels``
        does) instead of dropping one value to identity — which would
        show a change the user never asked for whenever the master is
        not the identity triple. One "changed", or none when the
        channel is already on the master.
        """
        view = self._channel_row_view.get(row)
        if view is not None:
            action = self._make_channel_reset_handler(view)
        super()._add_control_reset(row, action)
        if view is not None:
            set_accessible_label(
                self.control_reset_buttons[row],
                f"Reset {CHANNEL_NAMES[view]} levels to default",
            )

    def _make_channel_reset_handler(self, view):
        def handler(_button):
            if self._loading:
                return
            levels = self.histogram.get_channel_levels()
            if levels.get(view) is None:
                return          # already on the master: nothing to change
            levels[view] = None
            self.histogram.set_channel_levels(levels)
            self._sync_rows()
            self._emit()

        return handler

    # --- row <-> widget sync ---------------------------------------------

    def _sync_rows(self, sender=None):
        """Push the histogram's state into every row (no emit).

        ``sender`` is the row whose own handler is running: it is not
        written back when it already shows its stored value
        (:func:`load_spin`).
        """
        was_loading = self._loading
        self._loading = True
        try:
            black, mid, white = self.histogram.get_levels()
            load_spin(self.black_row, black, sender)
            load_spin(self.mid_row, mid, sender)
            load_spin(self.white_row, white, sender)
            channel_levels = self.histogram.get_channel_levels()
            for view, entry in self.channel_rows.items():
                triple = channel_levels.get(view)
                shown = triple if triple is not None else (black, mid, white)
                load_spin(entry["black"], shown[0], sender)
                load_spin(entry["mid"], shown[1], sender)
                load_spin(entry["white"], shown[2], sender)
                entry["use_master"].set_active(triple is None)
            self._shown_master = (black, mid, white)
        finally:
            self._loading = was_loading

    def refresh_visibility(self):
        """Show the selected channel's rows again after Beginner mode (#87)."""
        self._sync_channel_visibility()

    def set_expert(self, expert):
        """Beginner keeps the histogram but not its view row (issue #87).

        The ``Channel:`` / ``Stacked`` / ``Show clipping`` row stays
        Expert-only, and the histogram shows the RGB view so its markers
        drag the master levels, never a hidden per-channel override.
        Expert brings back the view the ``Channel:`` dropdown selects.
        View only: never emits.
        """
        was_expert = self.is_expert()
        super().set_expert(expert)
        self.view_row.set_visible(self.is_expert())
        self.histogram.set_channel(self._histogram_view())
        # Beginner hides Show clipping, so it must not leave the overlay
        # on with no way to turn it off: suspend it and bring it back in
        # Expert (issue #87, River Q4 default). The toggle's handler is
        # view-only (_emit_view_changed), never a recipe change.
        if was_expert and not self.is_expert():
            self._clipping_suspended = self.clipping_toggle.get_active()
            self.clipping_toggle.set_active(False)
        elif not was_expert and self.is_expert() and self._clipping_suspended:
            self._clipping_suspended = False
            self.clipping_toggle.set_active(True)

    def _histogram_view(self):
        """The histogram's view: the dropdown's in Expert, RGB in Beginner."""
        if not self.is_expert():
            return "rgb"
        return CHANNEL_BY_INDEX.get(int(self.channel_dropdown.get_selected()), "rgb")

    def _sync_channel_visibility(self):
        """Show only the selected channel's rows (issue #77)."""
        view = CHANNEL_BY_INDEX.get(
            int(self.channel_dropdown.get_selected()), "rgb"
        )
        for name, entry in self.channel_rows.items():
            visible = name == view
            entry["section"].set_visible(visible)
            for key in ("black", "mid", "white", "use_master"):
                entry[key].set_visible(visible)

    # --- handlers ---------------------------------------------------------

    def _on_channel_selected(self, dropdown, _pspec):
        if self._loading:
            return
        self.histogram.set_channel(self._histogram_view())
        self._sync_channel_visibility()
        # View-only: no _emit() — the recipe is unchanged.

    def _on_stacked_toggled(self, button):
        if self._loading:
            return
        self.histogram.set_stacked(button.get_active())
        # View-only: no _emit() — the recipe is unchanged.

    def _on_master_row_changed(self, row, _pspec):
        if self._loading or not spin_edited(row):
            return
        before = self.histogram.get_levels()
        self.histogram.set_levels(
            int(round(spin_value(self.black_row))),
            spin_value(self.mid_row),
            int(round(spin_value(self.white_row))),
        )
        self._follow_master(before)
        self._sync_rows(sender=row)
        self._emit()

    def _follow_master(self, before):
        """Beginner: move each channel's own levels with the master (#378).

        ``before`` is the master triple the edit started from; the
        histogram already holds the new one. In Expert, or with no
        per-channel levels set, nothing happens: the master alone
        changes. In Beginner, every channel with its own levels moves by
        the same amount (:func:`moved_levels`), and a channel following
        the master keeps following it. Never emits: the caller's one
        "changed" covers the whole edit, so it stays ONE undo step.

        A run of master edits moves the channels from where the run
        started, not from the last edit, so a channel a limit stopped
        (a black point at 0) comes back when the master moves back. The
        run ends — the next edit starts from what the tool shows — as
        soon as the levels change any other way (a load, an undo, Auto
        tone, a pick, any Expert edit).
        """
        if self.is_expert():
            return
        channels = self.histogram.get_channel_levels()
        if all(triple is None for triple in channels.values()):
            return
        basis = self._follow_basis
        if basis is None or basis["reached"] != (before, channels):
            basis = {"master": before, "channels": channels}
        master = self.histogram.get_levels()
        self.histogram.set_channel_levels(
            {
                view: None if triple is None
                else moved_levels(triple, basis["master"], master)
                for view, triple in basis["channels"].items()
            }
        )
        basis["reached"] = (master, self.histogram.get_channel_levels())
        self._follow_basis = basis

    def _make_channel_row_handler(self, view):
        def handler(row, _pspec):
            if self._loading or not spin_edited(row):
                return
            entry = self.channel_rows[view]
            levels = self.histogram.get_channel_levels()
            levels[view] = (
                int(round(spin_value(entry["black"]))),
                spin_value(entry["mid"]),
                int(round(spin_value(entry["white"]))),
            )
            # Editing a channel row materialises the override even when
            # "Use master levels" was still ticked; _sync_rows unticks
            # it under the loading guard, so this stays ONE change.
            self.histogram.set_channel_levels(levels)
            self._sync_rows(sender=row)
            self._emit()

        return handler

    def _make_use_master_handler(self, view):
        def handler(check):
            if self._loading:
                return
            levels = self.histogram.get_channel_levels()
            if check.get_active():
                levels[view] = None  # back to the master values
            else:
                # Materialise from what the rows currently show (the
                # master values unless the rows were already edited).
                entry = self.channel_rows[view]
                levels[view] = (
                    int(round(spin_value(entry["black"]))),
                    spin_value(entry["mid"]),
                    int(round(spin_value(entry["white"]))),
                )
            self.histogram.set_channel_levels(levels)
            self._sync_rows()
            self._emit()

        return handler

    def _on_levels(self, black, mid, white):
        """A marker drag already updated the widget; mirror it, then emit.

        In Beginner the drag moves the master markers (RGB view), so the
        channels' own levels move with it (:meth:`_follow_master`), from
        the master the rows still show.
        """
        self._follow_master(self._shown_master)
        self._sync_rows()
        self._emit()
