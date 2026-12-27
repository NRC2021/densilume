"""Negative conversion tool: the in-house ``invert`` op (issue #88, PAR-30).

One switch turns the conversion on. The first switch-on fills the
values from ``Auto`` when the panel has a frame to measure, otherwise
from the recipe source kind's starting values (``invert.default_params``).
Switching off and on again keeps the values (PR #155 review), so a
before/after toggle never throws edits away; only a recipe without the
conversion (another file, an undo to before it) measures afresh.
``Auto`` writes explicit numbers (decision P3): film base, black and
white density per channel, and the clip percentage it used. Every value
can then be edited. Editing one by hand makes the Auto row say the
values are the photographer's (and stops the recipe recording the clip
percentage), until ``Auto`` measures again. Each White density
box cannot go below its Black density + ``invert.MIN_RANGE``: raising
Black raises that floor (and the White value with it), and the box
itself refuses a lower White value; reading the recipe never changes
a widget. The subtitle says what this is: an in-house conversion with
no film manufacturer's data.

Issue #92 adds one choice, ``Film``: a colour negative, a black-and-white
negative or a slide (the op's ``kind``). It starts at the kind the
scan's Film Type recorded in the recipe (``source.kind``; a colour
negative when there is none), and like the values it can be changed
only while the conversion is on. Changing it sets the values again for
that film, as the first switch-on does (``Auto`` on the frame, or the
film's starting values), in one change. For a black-and-white negative
the three channels of each value move together; for a slide the density
rows are named the slide way round (the thinner density is shown as
white). No other screen or canvas mode is added.

Issue: https://github.com/NRC2021/densilume/issues/88
Issue: https://github.com/NRC2021/densilume/issues/92
Issue: https://github.com/NRC2021/densilume/issues/357
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ...ops import invert  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_value,
)

#: The tool's switch row: names the tool and states what it is.
TITLE = "Negative conversion"
SUBTITLE = "In-house conversion of a colour negative — no film manufacturer data"
SWITCH_TOOLTIP = (
    "Convert a scanned colour negative to a positive: per-channel density "
    "from the film base, normalised to black and white"
)

AUTO_TITLE = "Auto"
AUTO_IDLE_SUBTITLE = "Measure this frame's film base and density range"
AUTO_DONE_SUBTITLE = "Clip {clip:g}% — wrote explicit values"
AUTO_EDITED_SUBTITLE = "Edited by hand — values below are not from Auto"
AUTO_TOOLTIP = (
    "Measure the film base (the clearest film) and the density range of "
    "this frame, per channel, and write the values below"
)

BASE_TITLE = "Film base"
BASE_SUBTITLE = "Scanner value of the clear film (orange mask), per channel"
BLACK_TITLE = "Black density"
BLACK_SUBTITLE = "Density above the base shown as black, per channel"
WHITE_TITLE = "White density"
WHITE_SUBTITLE = "Density above the base shown as white, per channel"
GAMMA_TITLE = "Output gamma"
GAMMA_SUBTITLE = "1 = linear in density; higher brightens the midtones"

BASE_SUBTITLE_BW = (
    "Scanner value of the clear film (base and fog); the three channels "
    "move together"
)
BASE_SUBTITLE_SLIDE = "Scanner value of the clearest film, per channel"
GAMMA_SUBTITLE_SLIDE = "1 = no midtone change; higher brightens the midtones"

#: The film choice (issue #92): the op's ``kind``, in ``invert.KINDS`` order.
KIND_TITLE = "Film"
KIND_SUBTITLE = "What was scanned; a slide is not inverted"
KIND_TOOLTIP = (
    "Colour and black-and-white negatives are inverted, a slide is not. "
    "Changing the film sets the values below again for it"
)
KIND_LABELS = {
    "negative-color": "Colour negative",
    "negative-bw": "Black-and-white negative",
    "positive": "Slide (positive)",
}
#: The switch row's subtitle for each film: says what the tool does to it.
KIND_SUBTITLES = {
    "negative-color": SUBTITLE,
    "negative-bw": (
        "In-house conversion of a black-and-white negative — no film "
        "manufacturer data"
    ),
    "positive": "In-house tone mapping of a slide, not inverted — no film manufacturer data",
}
_BASE_SUBTITLES = {
    "negative-color": BASE_SUBTITLE,
    "negative-bw": BASE_SUBTITLE_BW,
    "positive": BASE_SUBTITLE_SLIDE,
}

#: Every row's tooltip while a grey (``L``) file is open.
SINGLE_BAND_TOOLTIP = (
    "This file has one grey channel; colour negative conversion needs a "
    "colour scan"
)

_CHANNELS = ("R", "G", "B")
#: White density's full range (the op's ``density_max`` bounds); each
#: box's lower end is raised to its Black + ``invert.MIN_RANGE``.
WHITE_LOWER = 0.05
WHITE_UPPER = 4.0
#: The op params the rows show (``auto_clip_pct`` is not a row).
_VALUE_KEYS = ("base_rgb", "density_min", "density_max", "gamma")
#: Float slack when comparing White with its floor (as the op's check).
_FLOOR_SLACK = 1e-9
#: Decimal places a triple row stores (``spin_value``): Film base keeps
#: one, the densities three. ``_params`` and the black-and-white
#: negative's channels moving together (issue #357) both use these.
_BASE_PLACES = 1
_DENSITY_PLACES = 3


def _white_density(value, low):
    """The White density to store: ``value``, or Black + ``MIN_RANGE`` if below.

    ``value`` comes from ``spin_value``, so an untouched loaded White is
    kept exactly, like Black (issue #296). Only a value under the floor
    changes: it becomes the floor, rounded to 3 places unless that would
    put it under the floor (a loaded 4-digit Black).
    """
    floor = low + invert.MIN_RANGE
    if value >= floor - _FLOOR_SLACK:
        return value
    rounded = round(floor, 3)
    return rounded if rounded >= floor - _FLOOR_SLACK else floor


def _label_triple(row, spins, title, subtitle, lower, upper):
    """Name a triple row and its three spin boxes (tooltips, screen reader)."""
    row.set_title(title)
    row.set_subtitle(subtitle)
    for name, spin in zip(_CHANNELS, spins):
        spin.set_tooltip_text(f"{title}, {name} channel ({lower:g} to {upper:g})")
        set_accessible_label(spin, f"{title} {name}")


def _triple_row(title, subtitle, lower, upper, step, digits):
    """An ActionRow with three SpinButtons (R, G, B) as its suffix."""
    row = Adw.ActionRow(title=title, subtitle=subtitle)
    row.set_activatable(False)
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
    box.set_valign(Gtk.Align.CENTER)
    spins = []
    for name in _CHANNELS:
        box.append(Gtk.Label(label=name))
        spin = Gtk.SpinButton.new_with_range(lower, upper, step)
        spin.set_digits(digits)
        spin.set_width_chars(5)
        box.append(spin)
        spins.append(spin)
    _label_triple(row, spins, title, subtitle, lower, upper)
    row.add_suffix(box)
    return row, spins


class InvertTool(Tool):
    """The ``invert`` op: a switch, Auto, and the explicit values."""

    OP_ID = "invert"
    #: Beginner keeps the switch and Auto, so a negative can still be
    #: converted (issue #87, River Q1 default); the values are Expert-only.
    ESSENTIAL_ROWS = ("switch_row", "auto_row")
    #: The 3-box rows map box by box (R, G, B); the boxes have no reset
    #: of their own, the tool's Reset covers them (River Q6 default).
    NUMERIC_CONTROLS = {
        "base_rgb": ("base_spins",),
        "density_min": ("black_spins",),
        "density_max": ("white_spins",),
        "gamma": ("gamma_row",),
    }
    #: Auto's record of the clip it used: written by Auto, never typed.
    INFO_PARAMS = ("auto_clip_pct",)

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self._source = None
        self._source_kind = None
        self._auto_clip_pct = 0.0
        #: True once a value was edited by hand (or loaded from a recipe
        #: with no Auto record): the shown values are no longer Auto's,
        #: so the Auto row must not claim they are and the recipe keeps
        #: no auto_clip_pct (PR #155 review).
        self._auto_edited = False
        #: True while a one-channel grey file is open (set_single_band);
        #: every sensitivity update respects it.
        self._single_band = False
        #: True once the values belong to this recipe (measured on the
        #: first switch-on, loaded by set_params, Auto, or edited); a
        #: later switch-on keeps them instead of measuring again. The
        #: generic starting values used while there is no frame do not
        #: count, so the first switch-on with a frame still measures it.
        self._values_set = False

        self.switch_row = Adw.SwitchRow(title=TITLE)
        self.switch_row.set_subtitle(SUBTITLE)
        self.switch_row.set_tooltip_text(SWITCH_TOOLTIP)
        set_accessible_label(self.switch_row, TITLE)
        self.switch_row.connect("notify::active", self._on_switch)

        # Issue #92: the film, i.e. the op's kind.
        self.kind_row = Adw.ComboRow(title=KIND_TITLE)
        self.kind_row.set_subtitle(KIND_SUBTITLE)
        self.kind_row.set_model(
            Gtk.StringList.new([KIND_LABELS[kind] for kind in invert.KINDS])
        )
        self.kind_row.set_tooltip_text(KIND_TOOLTIP)
        set_accessible_label(self.kind_row, KIND_TITLE)

        self.auto_row = Adw.ActionRow(title=AUTO_TITLE, subtitle=AUTO_IDLE_SUBTITLE)
        self.auto_row.set_tooltip_text(AUTO_TOOLTIP)
        self.auto_button = Gtk.Button(label="Auto")
        self.auto_button.set_valign(Gtk.Align.CENTER)
        self.auto_button.set_tooltip_text(AUTO_TOOLTIP)
        set_accessible_label(self.auto_button, "Auto negative conversion")
        self.auto_button.set_sensitive(False)
        self.auto_button.connect("clicked", self._on_auto)
        self.auto_row.add_suffix(self.auto_button)

        self.base_row, self.base_spins = _triple_row(
            BASE_TITLE, BASE_SUBTITLE, 1.0, 255.0, 1.0, 0
        )
        self.black_row, self.black_spins = _triple_row(
            BLACK_TITLE, BLACK_SUBTITLE, 0.0, 3.0, 0.01, 2
        )
        self.white_row, self.white_spins = _triple_row(
            WHITE_TITLE, WHITE_SUBTITLE, WHITE_LOWER, WHITE_UPPER, 0.01, 2
        )
        self.gamma_row = Adw.SpinRow(title=GAMMA_TITLE)
        self.gamma_row.set_adjustment(
            Gtk.Adjustment(
                value=1.0, lower=0.2, upper=5.0,
                step_increment=0.05, page_increment=0.5, page_size=0,
            )
        )
        self.gamma_row.set_digits(2)
        self.gamma_row.set_subtitle(GAMMA_SUBTITLE)
        set_accessible_label(self.gamma_row, GAMMA_TITLE)

        # Start at the generic values with the switch off; connect after,
        # so building the tool never emits.
        self._show_kind(invert.DEFAULT_KIND)
        self._show_values(invert.default_params(invert.DEFAULT_KIND))
        for spin in self.base_spins + self.black_spins + self.white_spins:
            spin.connect("value-changed", self._on_value_changed)
        self.gamma_row.connect("notify::value", self._on_value_changed)
        self.kind_row.connect("notify::selected", self._on_kind_changed)

        self.value_rows = [self.kind_row, self.auto_row, self.base_row,
                           self.black_row, self.white_row, self.gamma_row]
        self.rows = [self.switch_row] + self.value_rows
        self._sync_sensitivity()

    # --- helpers ----------------------------------------------------------

    def _kind(self):
        """The film the Film row shows (one of ``invert.KINDS``)."""
        index = self.kind_row.get_selected()
        if 0 <= index < len(invert.KINDS):
            return invert.KINDS[index]
        return invert.DEFAULT_KIND

    def _suggested_kind(self):
        """The recipe source's kind when it is a film, else a colour negative."""
        if self._source_kind in invert.KINDS:
            return self._source_kind
        return invert.DEFAULT_KIND

    def _show_kind(self, kind):
        """Select ``kind`` in the Film row and name the rows for it.

        The caller handles ``_loading``. A slide shows its thinner
        density as white, so the two density rows swap names; the rows
        stay in place and keep their params (issue #92).
        """
        self.kind_row.set_selected(invert.KINDS.index(kind))
        self._label_for_kind(kind)

    def _label_for_kind(self, kind):
        """Titles and subtitles for ``kind``; tooltips of rows are untouched."""
        self.switch_row.set_subtitle(KIND_SUBTITLES[kind])
        self.base_row.set_subtitle(_BASE_SUBTITLES[kind])
        self.gamma_row.set_subtitle(
            GAMMA_SUBTITLE_SLIDE if kind == "positive" else GAMMA_SUBTITLE
        )
        low = (BLACK_TITLE, BLACK_SUBTITLE)
        high = (WHITE_TITLE, WHITE_SUBTITLE)
        if kind == "positive":
            low, high = high, low
        _label_triple(self.black_row, self.black_spins, *low, 0.0, 3.0)
        _label_triple(
            self.white_row, self.white_spins, *high, WHITE_LOWER, WHITE_UPPER
        )

    def _show_values(self, params, edited=False):
        """Put normalised params into the widgets (caller handles _loading).

        ``edited`` is True when the params come from a recipe
        (``set_params``) rather than a measurement or the starting
        values: without a clip record those values are not Auto's, and
        the Auto row must not claim they are. Untouched starting values
        reloaded from a recipe are not a hand edit either, so the row
        does not claim one.
        """
        for spins, key in (
            (self.base_spins, "base_rgb"),
            (self.black_spins, "density_min"),
            (self.white_spins, "density_max"),
        ):
            for spin, value in zip(spins, params[key]):
                load_spin(spin, float(value))
            if spins is self.black_spins:
                # Before White is shown: an old floor above the new
                # value would otherwise clamp it.
                self._sync_white_floors()
        load_spin(self.gamma_row, float(params["gamma"]))
        self._auto_clip_pct = float(params.get("auto_clip_pct", 0.0))
        if self._auto_clip_pct > 0.0:
            self._auto_edited = False
        elif edited:
            defaults = self._kind_defaults()
            self._auto_edited = any(
                params[key] != defaults[key] for key in _VALUE_KEYS
            )
        self._refresh_auto_subtitle()

    def _refresh_auto_subtitle(self):
        """The Auto row states where the shown values came from."""
        if self._auto_clip_pct > 0.0 and not self._auto_edited:
            self.auto_row.set_subtitle(
                AUTO_DONE_SUBTITLE.format(clip=self._auto_clip_pct)
            )
        elif self._auto_edited:
            self.auto_row.set_subtitle(AUTO_EDITED_SUBTITLE)
        else:
            self.auto_row.set_subtitle(AUTO_IDLE_SUBTITLE)

    def _sync_sensitivity(self):
        """Row sensitivity from the switch, the frame and the grey lock.

        On a grey file the values stay locked, and the switch is locked
        too unless the conversion is on: a recipe pasted from a colour
        frame (or a preset, a sidecar, an undo) can still be switched
        off there, and once off it cannot be switched back on.
        """
        on = self.switch_row.get_active()
        editable = on and not self._single_band
        self.switch_row.set_sensitive(on or not self._single_band)
        for row in self.value_rows:
            row.set_sensitive(editable)
        self.auto_button.set_sensitive(editable and self._source is not None)

    def _starting_values(self):
        """Auto on the frame when there is one, else the film's starting values."""
        if self._source is not None:
            try:
                return invert.suggest_params(self._source, kind=self._kind())
            except ValueError:
                pass
        return self._kind_defaults()

    def _kind_defaults(self):
        """The starting values of the film the Film row shows."""
        return invert.default_params(self._kind())

    # --- wiring -----------------------------------------------------------

    def _on_switch(self, row, param):
        if self._loading:
            return
        if row.get_active() and not self._values_set:
            self._loading = True
            try:
                self._show_values(self._starting_values())
            finally:
                self._loading = False
            self._values_set = self._source is not None
        self._sync_sensitivity()
        self._emit()

    def _on_auto(self, button):
        if self._source is None:
            return
        try:
            suggested = invert.suggest_params(self._source, kind=self._kind())
        except ValueError:
            return
        self._loading = True
        try:
            self._show_values(suggested)
        finally:
            self._loading = False
        self._values_set = True
        self._emit()

    def _on_kind_changed(self, row, param):
        """A new film: name the rows for it and, while on, set the values again.

        The values come from ``Auto`` on the frame for that film, or from
        its starting values without a frame, exactly as on the first
        switch-on; it is one change (one undo step). While the conversion
        is off nothing is emitted (issue #92).
        """
        if self._loading:
            return
        kind = self._kind()
        self._label_for_kind(kind)
        if not self.switch_row.get_active():
            return
        self._loading = True
        try:
            self._auto_edited = False
            self._show_values(self._starting_values())
        finally:
            self._loading = False
        self._values_set = self._source is not None
        self._emit()

    def _on_value_changed(self, widget, *args):
        if not self._loading:
            if not spin_edited(widget):
                return
            self._values_set = True
            # A hand edit makes the shown values the photographer's,
            # no longer Auto's: the Auto row says so and the recipe
            # stops carrying the stale auto_clip_pct (PR #155 review).
            self._auto_edited = True
            self._refresh_auto_subtitle()
            if self._kind() == "negative-bw":
                self._move_channels_together(widget)
            if widget in self.black_spins:
                self._sync_white_floors()
        self._emit()

    def _move_channels_together(self, widget):
        """A black-and-white negative has one value per row (issue #92).

        The other two spin boxes of the edited row take exactly the value
        stored for it (``spin_value``, the places ``_params`` uses),
        loaded with ``load_spin`` so each also remembers that value: a
        box still holding an older loaded value (0.1234, shown 0.12)
        would otherwise take a move to the shown 0.12 for GTK's rounding
        and keep storing 0.1234 (issue #357). Under the ``_loading``
        guard, so the edit is one change. The edited box itself is never
        written from its own handler.
        """
        loading = self._loading
        self._loading = True
        try:
            for spins, places in (
                (self.base_spins, _BASE_PLACES),
                (self.black_spins, _DENSITY_PLACES),
                (self.white_spins, _DENSITY_PLACES),
            ):
                if widget in spins:
                    value = spin_value(widget, places)
                    for spin in spins:
                        if spin is not widget:
                            load_spin(spin, value)
        finally:
            self._loading = loading

    def _sync_white_floors(self):
        """Each White density box's lowest value: its Black + ``MIN_RANGE``.

        The spin box itself then refuses a White value below the floor
        (typed, arrowed or set), so it is never corrected afterwards
        from inside its own handler, which made GTK run the handler
        twice and emit two changes (PR #155 review). Raising a floor
        above the current White value moves that value up to it, and the
        box then remembers the new value as its loaded one: still
        remembering the old one, it would take the next small step on
        White for GTK's rounding write-back and ignore it (issue #392).
        A White value the floor does not push stays exactly as loaded.
        Runs when a Black value changes, under the ``_loading`` guard, so
        it emits nothing and adds no undo step; reading the recipe
        (``_params``) never writes a widget.
        """
        loading = self._loading
        self._loading = True
        try:
            for black, white in zip(self.black_spins, self.white_spins):
                floor = round(round(black.get_value(), 3) + invert.MIN_RANGE, 3)
                kept = spin_value(white, 3)
                white.set_range(max(WHITE_LOWER, floor), WHITE_UPPER)
                if kept < white.get_adjustment().get_lower():
                    load_spin(white, white.get_value())
        finally:
            self._loading = loading

    # --- panel hooks ------------------------------------------------------

    def set_source_image(self, image):
        """The frame ``Auto`` measures (a PIL image or None); never emits."""
        self._source = image
        self._sync_sensitivity()

    def set_source_kind(self, kind):
        """The recipe's source kind: the film the tool starts at; never emits.

        It takes effect when the tool shows its off state (``set_params``
        with None): a recipe that has the conversion shows its own film.
        """
        self._source_kind = kind

    def set_single_band(self, single_band):
        """Grey out the tool on a one-channel grey file; never emits.

        A colour-negative conversion needs a colour scan; the
        black-and-white and slide modes (issue #92) are for colour scans
        of that film too, so a grey file stays locked whatever the Film
        row shows. Values are kept. The lock
        is stored, so a later ``set_params`` (undo, paste, a preset)
        keeps it; while the conversion is on the switch stays usable so
        it can be switched off.
        """
        self._single_band = bool(single_band)
        # Tooltips only: _lock_rows would grey out the switch too, and
        # _sync_sensitivity keeps it usable while the conversion is on.
        self._set_lock_tooltips(self._single_band, SINGLE_BAND_TOOLTIP)
        self._sync_sensitivity()

    # --- Tool API ---------------------------------------------------------

    def set_params(self, params):
        """Show ``params`` (normalised op params) or the off state.

        The off state (a recipe without the conversion) forgets the
        shown values and their provenance, so the next switch-on
        measures this frame. Recipe values without an Auto record are
        the photographer's own, and the Auto row says so.
        """
        self._loading = True
        try:
            if params is None:
                self.switch_row.set_active(False)
                self._show_kind(self._suggested_kind())
                self._values_set = False
                self._auto_clip_pct = 0.0
                self._auto_edited = False
                self._refresh_auto_subtitle()
            else:
                normalised = invert.validate(params)
                # The film first: the hand-edit check compares with its
                # starting values.
                self._show_kind(invert.kind_of(normalised))
                self._show_values(normalised, edited=True)
                self.switch_row.set_active(True)
                self._values_set = True
            self._sync_sensitivity()
        finally:
            self._loading = False

    def _params(self):
        """The op params, or None while the switch is off.

        Read-only: it never writes a widget. ``_sync_white_floors`` keeps
        the spin boxes valid as they are edited; the same floor applied here
        keeps the result valid whatever the boxes hold, so a
        half-finished edit never produces an invalid recipe.
        ``auto_clip_pct`` rides along only while the shown values are
        still Auto's.
        """
        if not self.switch_row.get_active():
            return None
        black = [spin_value(spin, _DENSITY_PLACES) for spin in self.black_spins]
        white = [
            _white_density(spin_value(spin, _DENSITY_PLACES), low)
            for spin, low in zip(self.white_spins, black)
        ]
        params = {
            "base_rgb": [spin_value(spin, _BASE_PLACES) for spin in self.base_spins],
            "density_min": black,
            "density_max": white,
            "gamma": spin_value(self.gamma_row),
        }
        if self._auto_clip_pct > 0.0 and not self._auto_edited:
            params["auto_clip_pct"] = self._auto_clip_pct
        kind = self._kind()
        if kind != invert.DEFAULT_KIND:
            params[invert.KIND_PARAM] = kind
        return params
