"""Film-look tool: creative stock-inspired profiles (issue #73, PAR-03).

The tool has no strength control. A look loaded at partial strength
(from a settings file or a preset) keeps that strength: ``_params``
hands back the strength ``set_params`` was given, so opening and
saving never turns the look up to full strength (issue #202), and
switching from one look to another keeps it. Off, or a recipe without a
look, means full strength for the next look chosen: a look picked while
the dropdown shows ``None`` starts at full strength.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import filmprofiles  # noqa: E402
from ._common import Tool, set_accessible_label  # noqa: E402


class FilmLookTool(Tool):
    OP_ID = "film_look"

    #: The strength a newly chosen look gets (no control for it yet).
    DEFAULT_STRENGTH = 1.0

    def __init__(self, on_changed):
        super().__init__(on_changed)
        #: The strength set_params loaded, kept unchanged (issue #202).
        self._strength = self.DEFAULT_STRENGTH
        #: The dropdown index before the latest change (0 is "None").
        self._previous_selected = 0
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
        self.dropdown.connect("notify::selected", self._on_selected)
        self.row.add_suffix(self.dropdown)
        self.rows = [self.row]

    def set_params(self, params):
        self._loading = True
        try:
            profile = (params or {}).get("profile")
            try:
                selected = self.profile_ids.index(profile)
            except ValueError:
                selected = 0
            strength = (params or {}).get("strength", self.DEFAULT_STRENGTH)
            self._strength = strength if selected > 0 else self.DEFAULT_STRENGTH
            self.dropdown.set_selected(selected)
        finally:
            self._loading = False

    def _on_selected(self, _dropdown, _param):
        """A look picked while the film look was off gets full strength."""
        selected = self.dropdown.get_selected()
        if not self._loading and self._previous_selected <= 0:
            self._strength = self.DEFAULT_STRENGTH
        self._previous_selected = selected
        self._emit()

    def _params(self):
        selected = self.dropdown.get_selected()
        if selected <= 0 or selected >= len(self.profile_ids):
            return None
        return {"profile": self.profile_ids[selected], "strength": self._strength}
