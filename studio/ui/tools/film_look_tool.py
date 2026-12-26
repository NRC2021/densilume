"""Film-look tool: creative stock-inspired profiles (issues #73, #87, #202).

``Profile strength`` (issue #87, PAR-20) is the op's ``strength``
param as a numeric row: 1.0 (the default) is the full look, lower
values blend it back toward the unprofiled image. A look loaded at
partial strength (from a settings file or a preset) keeps that
strength: the row shows it and ``_params`` hands it back, so opening
and saving never turns the look up to full strength (issue #202). Any
look the user picks starts at full strength, also when it replaces a
partial-strength look (River's option B, 2026-12-21). Undo brings the
loaded look back at its own strength.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import filmprofiles  # noqa: E402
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

#: The strength a newly chosen profile starts at (the scan-time value).
DEFAULT_STRENGTH = 1.0


class FilmLookTool(Tool):
    OP_ID = "film_look"
    NUMERIC_CONTROLS = {"strength": ("strength_row",)}

    def __init__(self, on_changed):
        super().__init__(on_changed)
        self.row = Adw.ActionRow(
            title="Film profile",
            subtitle="Inspired by stock characteristics — not manufacturer data",
        )
        profile_names = ["None"] + [
            profile["name"] for profile in filmprofiles.list_profiles()
        ]
        self.profile_ids = [None] + [
            profile["id"] for profile in filmprofiles.list_profiles()
        ]
        self.dropdown = Gtk.DropDown.new_from_strings(profile_names)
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

    def _update_sensitivity(self):
        """The strength row only means something with a profile chosen."""
        self.strength_row.set_sensitive(self.dropdown.get_selected() > 0)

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
            profile = (params or {}).get("profile")
            try:
                selected = self.profile_ids.index(profile)
            except ValueError:
                selected = 0
            self.dropdown.set_selected(selected)
            load_spin(
                self.strength_row,
                float((params or {}).get("strength", DEFAULT_STRENGTH)),
            )
            self._update_sensitivity()
        finally:
            self._loading = False

    def _params(self):
        selected = self.dropdown.get_selected()
        if selected <= 0 or selected >= len(self.profile_ids):
            return None
        return {
            "profile": self.profile_ids[selected],
            "strength": spin_value(self.strength_row),
        }
