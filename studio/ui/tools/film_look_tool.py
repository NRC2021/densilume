"""Film-look tool: creative stock-inspired profiles (issue #73, PAR-03)."""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import filmprofiles  # noqa: E402
from ._common import Tool, set_accessible_label  # noqa: E402


class FilmLookTool(Tool):
    OP_ID = "film_look"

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
        self.dropdown.connect("notify::selected", lambda row, param: self._emit())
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
            self.dropdown.set_selected(selected)
        finally:
            self._loading = False

    def _params(self):
        selected = self.dropdown.get_selected()
        if selected <= 0 or selected >= len(self.profile_ids):
            return None
        return {"profile": self.profile_ids[selected], "strength": 1.0}
