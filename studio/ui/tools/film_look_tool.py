"""Film-look tool: creative stock-inspired profiles (issues #73, #87, #91, #202).

``Profile strength`` (issue #87, PAR-20) is the op's ``strength``
param as a numeric row: 1.0 (the default) is the full look, lower
values blend it back toward the unprofiled image. A look loaded at
partial strength (from a settings file or a preset) keeps that
strength: the row shows it and ``_params`` hands it back, so opening
and saving never turns the look up to full strength (issue #202). Any
look the user picks starts at full strength, also when it replaces a
partial-strength look (River's option B, 2026-12-21). Undo brings the
loaded look back at its own strength.

The photographer's own looks (issue #91) follow the eight in the list;
the panel hands them over (:meth:`FilmLookTool.set_own_looks`). Their
values travel in the recipe, so a recipe can hold a look the list does
not have: one from another computer, or one whose profile was changed or
deleted since. The list then shows it as ``<name> (from this file)`` and
hands it back exactly as it came.
"""

import copy

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import filmprofiles  # noqa: E402
from ...ops.film_look import LOOK_PARAM  # noqa: E402
from ._common import (  # noqa: E402
    Tool,
    load_spin,
    set_accessible_label,
    spin_edited,
    spin_value,
)


#: The strength row (issue #87), documented verbatim in the user manual.
STRENGTH_TITLE = "Profile strength"
STRENGTH_SUBTITLE = "1.00 = the full look; lower blends it out"

ROW_SUBTITLE = "Inspired by stock characteristics — not manufacturer data"
#: The row's subtitle while a photographer's own look is chosen (issue #91).
OWN_LOOK_SUBTITLE = "A photographer's own look — not manufacturer data"
#: How the list shows a look that is in the recipe but not in the list.
FROM_FILE_LABEL = "{name} (from this file)"

#: The strength a newly chosen profile starts at (the scan-time value).
DEFAULT_STRENGTH = 1.0


class FilmLookTool(Tool):
    OP_ID = "film_look"
    NUMERIC_CONTROLS = {"strength": ("strength_row",)}

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.row = Adw.ActionRow(
            title="Film profile",
            subtitle=ROW_SUBTITLE,
        )
        #: What the list shows, as (label, the op's params without a
        #: strength); "None" has no params.
        self._choices = [("None", None)] + [
            (profile["name"], {"profile": profile["id"]})
            for profile in filmprofiles.list_profiles()
        ]
        self._shipped_count = len(self._choices)
        self._own_looks = []
        self.dropdown = Gtk.DropDown.new_from_strings(
            [label for label, _look in self._choices]
        )
        self.dropdown.set_valign(Gtk.Align.CENTER)
        self.dropdown.set_tooltip_text(
            "Film-stock-inspired profile applied at scan time"
        )
        set_accessible_label(self.dropdown, "Film profile")
        self.dropdown.connect("notify::selected", self._on_profile_selected)
        self.row.add_suffix(self.dropdown)

        self.strength_row = Adw.SpinRow(title=STRENGTH_TITLE)
        self.strength_row.set_adjustment(
            Gtk.Adjustment(
                value=DEFAULT_STRENGTH, lower=0, upper=1,
                step_increment=0.05, page_increment=0.25, page_size=0,
            )
        )
        self.strength_row.set_digits(2)
        self.strength_row.set_subtitle(STRENGTH_SUBTITLE)
        self.strength_row.set_tooltip_text("Film profile strength, 0 to 1")
        set_accessible_label(self.strength_row, f"{STRENGTH_TITLE} (film profile)")
        self.strength_row.connect("notify::value", self._on_strength)
        self.rows = [self.row, self.strength_row]
        #: False in the Preview window: its scans apply a profile at full
        #: strength only, so it does not offer the row (River, 2026-12-07).
        self._strength_offered = True
        self._update_sensitivity()

    def set_strength_offered(self, offered):
        """Show or hide ``Profile strength``; never emits, keeps the value.

        The Preview window hides it: an exposure stores only a
        full-strength profile, so a lower strength would vanish from
        the exposure and be left out of the scan. The Edit pane keeps
        it. Expert mode re-applies this through
        :meth:`refresh_visibility`, so a mode switch cannot bring the
        row back.
        """
        self._strength_offered = bool(offered)
        self.refresh_visibility()
        if self._strength_offered:
            self.strength_row.set_visible(True)

    def refresh_visibility(self):
        if not self._strength_offered:
            self.strength_row.set_visible(False)

    @property
    def profile_ids(self):
        """The id behind each entry of the list; None for "None"."""
        return [look and look["profile"] for _label, look in self._choices]

    def set_own_looks(self, looks):
        """List the photographer's own looks after the eight; never emits.

        ``looks`` are op params without a strength (``profile`` and
        ``look``). The chosen look stays chosen with its values, also when
        it is no longer among them (issue #91).
        """
        self._own_looks = copy.deepcopy(list(looks))
        self._loading = True
        try:
            self._show_look(self._get_chosen_look())
        finally:
            self._loading = False

    def _get_chosen_look(self):
        """The chosen entry's params without a strength, or None for "None"."""
        selected = self.dropdown.get_selected()
        if not 0 < selected < len(self._choices):
            return None
        return copy.deepcopy(self._choices[selected][1])

    def _show_look(self, look):
        """List every look, ``look`` included, and choose it (None: "None").

        The caller handles ``_loading``. An id that is neither in the list
        nor comes with its values shows as "None", as it always has.
        """
        choices = self._choices[: self._shipped_count] + [
            (own[LOOK_PARAM]["name"], own) for own in self._own_looks
        ]
        looks = [entry for _label, entry in choices]
        if look not in looks:
            if LOOK_PARAM in look:
                name = FROM_FILE_LABEL.format(name=look[LOOK_PARAM]["name"])
                choices.append((name, copy.deepcopy(look)))
                looks.append(look)
            else:
                look = None
        if choices != self._choices:
            self._choices = choices
            self.dropdown.set_model(
                Gtk.StringList.new([label for label, _look in choices])
            )
        self.dropdown.set_selected(looks.index(look))
        self._update_sensitivity()

    def _update_sensitivity(self):
        """The rows for the chosen entry: "None" has no strength to set."""
        look = self._get_chosen_look()
        self.strength_row.set_sensitive(look is not None)
        is_own = look is not None and LOOK_PARAM in look
        self.row.set_subtitle(OWN_LOOK_SUBTITLE if is_own else ROW_SUBTITLE)

    def _on_profile_selected(self, _dropdown, _param):
        if not self._loading:
            # A newly chosen profile starts at full strength (the manual's
            # promise), never at the previous profile's leftover value.
            # Under the loading guard: the choice stays ONE change.
            self._loading = True
            try:
                load_spin(self.strength_row, DEFAULT_STRENGTH)
            finally:
                self._loading = False
        self._update_sensitivity()
        self._emit()

    def _on_strength(self, row, _pspec):
        # GTK writes the rounded display back on focus-out: a loaded 0.333
        # must stay 0.333, with no change (Luz, PR #166 review; issue #296).
        if self._loading or not spin_edited(row):
            return
        self._emit()

    def set_params(self, params):
        self._loading = True
        try:
            look = {
                key: value
                for key, value in (params or {}).items()
                if key in ("profile", LOOK_PARAM)
            }
            self._show_look(look or None)
            load_spin(
                self.strength_row,
                float((params or {}).get("strength", DEFAULT_STRENGTH)),
            )
        finally:
            self._loading = False

    def _params(self):
        look = self._get_chosen_look()
        if look is None:
            return None
        return {**look, "strength": spin_value(self.strength_row)}
