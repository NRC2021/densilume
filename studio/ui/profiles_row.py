"""The ``Saved profiles`` row: use, save, import, export and delete (issue #91).

One row of the Adjustments panel, so the Edit pane and the Preview window
both have it. Its ``Profiles`` menu lists the negative conversions that
come with the app and every profile of the photographer's own; clicking
one sets the tools below, as one change. The files are
:mod:`studio.profile_files`'s work; this module only asks and shows.

What happened is said in the row's own subtitle, like ``Auto tone``'s, so
the row needs nothing from the window around it. No error leaves it: a
``ValueError`` or ``OSError`` becomes that text.

Both windows share the folder. The row reads it again whenever its menu
opens, when it comes on screen, and when its window becomes the active
one, and hands the looks to the ``Film profile`` list each time they
changed.

Issue: https://github.com/NRC2021/densilume/issues/91

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_profiles_row -v
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .. import profile_files  # noqa: E402
from ..profile_schema import KIND_INVERSION, KIND_LOOK  # noqa: E402
from .a11y import set_accessible_label  # noqa: E402

ROW_TITLE = "Saved profiles"
ROW_SUBTITLE = "Your own negative conversions and film looks, as files you can share"
MENU_LABEL = "Profiles"
MENU_TOOLTIP = "Use, save, import, export or delete a film profile"
EMPTY_LABEL = "No profiles of your own yet"

SAVE_LABEL = "Save as Profile…"
IMPORT_LABEL = "Import Profile…"
EXPORT_LABEL = "Export Profile…"
DELETE_LABEL = "Delete Profile…"

#: What each kind is called in the menu and in the save dialog.
KIND_LABELS = {KIND_LOOK: "film look", KIND_INVERSION: "negative conversion"}
SAVE_KIND_LABELS = {KIND_LOOK: "Film look", KIND_INVERSION: "Negative conversion"}

SAVE_HEADING = "Save as Profile"
SAVE_BODY = "A negative conversion is saved with its curves, a film look with its strength."
SAVE_KIND_TITLE = "What to save"
SAVE_NAME_TITLE = "Profile name"
SAVE_CONTRIBUTOR_TITLE = "Made by (optional)"
SAVE_NOTE_TITLE = "Where the values come from"
REPLACE_HEADING = 'Replace profile "{name}"?'
REPLACE_BODY = (
    "You already have a {kind} with this name. The new one takes its place, "
    "as version {version}. Pictures already edited with it keep their settings."
)
EXPORT_HEADING = "Export Profile"
DELETE_HEADING = 'Delete profile "{name}"?'
DELETE_BODY = "Pictures already edited with it keep their settings."
CHOOSE_TITLE = "Profile"
CANCEL_BUTTON = "Cancel"
SAVE_BUTTON = "Save"
REPLACE_BUTTON = "Replace"
EXPORT_BUTTON = "Export…"
DELETE_BUTTON = "Delete"
FILTER_NAME = "Film profiles"

NOTHING_TO_SAVE = (
    "Nothing to save yet: turn on Negative conversion or choose a Film profile first"
)
NOTHING_TO_DELETE = "There are no profiles of your own to delete"
APPLIED = 'Set from "{name}"'
SAVED = 'Saved "{name}", version {version}'
IMPORTED = 'Imported "{name}"'
ALREADY_THERE = 'You already have "{name}"'
EXPORTED = 'Exported "{name}" to {file}'
DELETED = 'Deleted "{name}"'
NOT_LOCAL = "That place can't be used: choose a folder on this computer"
FAILED = "Nothing was changed: {reason}"

#: The menu scrolls above this height, in pixels.
_MENU_HEIGHT = 320


def get_menu_label(profile) -> str:
    """``Name — film look``: how the menu and the lists show a profile."""
    return f"{profile['name']} — {KIND_LABELS[profile['kind']]}"


def _get_menu_tooltip(profile) -> str:
    made_by = f"By {profile['contributor']}. " if profile["contributor"] else ""
    return f"{made_by}Version {profile['version']}: {profile['note']}"


class ProfilesRow(Adw.ActionRow):
    """Manages the profiles for ONE recipe, edited through callables.

    ``get_recipe()`` returns the recipe being edited;
    ``apply_ops(steps)`` sets those recipe steps as one change and may
    raise ``ValueError`` to refuse them. ``on_looks_changed(looks)`` gets
    the photographer's own looks as ``film_look`` params, now and each
    time they change.
    """

    def __init__(self, get_recipe, apply_ops, on_looks_changed, directory=None):
        super().__init__(title=ROW_TITLE)
        # Names and errors are other people's text, never markup.
        self.set_use_markup(False)
        self.set_subtitle(ROW_SUBTITLE)
        self._get_recipe = get_recipe
        self._apply_ops = apply_ops
        self._on_looks_changed = on_looks_changed
        self._directory = (
            directory if directory is not None else profile_files.default_profiles_dir()
        )
        self._shipped = profile_files.load_shipped_profiles()
        self._entries = None
        self._window = None
        self._window_handler = 0
        self._build_menu()
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    # --- widgets ----------------------------------------------------------

    def _build_menu(self):
        self.menu_button = Gtk.MenuButton(label=MENU_LABEL)
        self.menu_button.set_valign(Gtk.Align.CENTER)
        self.menu_button.set_tooltip_text(MENU_TOOLTIP)
        set_accessible_label(self.menu_button, MENU_LABEL)
        self.add_suffix(self.menu_button)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        for margin in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{margin}")(6)
        self._list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        scroller = Gtk.ScrolledWindow(child=self._list_box)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(_MENU_HEIGHT)
        box.append(scroller)
        box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        for label, handler in (
            (SAVE_LABEL, self._on_save_clicked),
            (IMPORT_LABEL, self._on_import_clicked),
            (EXPORT_LABEL, self._on_export_clicked),
            (DELETE_LABEL, self._on_delete_clicked),
        ):
            button = Gtk.Button(label=label)
            button.connect("clicked", handler)
            box.append(button)
        self._popover = Gtk.Popover(child=box)
        self._popover.connect("show", lambda _popover: self.refresh())
        self.menu_button.set_popover(self._popover)

    def _rebuild_list(self):
        while (child := self._list_box.get_first_child()) is not None:
            self._list_box.remove(child)
        for profile in self._list_usable_profiles():
            button = Gtk.Button(label=get_menu_label(profile))
            button.set_tooltip_text(_get_menu_tooltip(profile))
            button.connect("clicked", self._on_profile_clicked, profile)
            self._list_box.append(button)
        if not self._entries:
            label = Gtk.Label(label=EMPTY_LABEL)
            label.add_css_class("dim-label")
            self._list_box.append(label)

    def _list_usable_profiles(self):
        """What the menu offers: the app's looks are in ``Film profile`` already."""
        shipped = [p for p in self._shipped if p["kind"] == KIND_INVERSION]
        return shipped + [profile for _path, profile in self._entries or ()]

    # --- what the menu does (public: a caller needs no dialog) ------------

    def refresh(self):
        """Read the folder again; tell the film look list when it changed."""
        try:
            entries = profile_files.list_profiles(self._directory)
        except OSError as exc:
            self._show_failure(exc)
            return
        if entries == self._entries:
            return
        self._entries = entries
        self._rebuild_list()
        self._on_looks_changed(
            [
                profile_files.get_look_params(profile)
                for _path, profile in entries
                if profile["kind"] == KIND_LOOK
            ]
        )

    def list_own_profiles(self) -> list:
        """The photographer's own profiles, as the menu shows them."""
        return [profile for _path, profile in self._entries or ()]

    def apply_profile(self, profile) -> bool:
        """Set the tools from ``profile``, as one change."""
        try:
            self._apply_ops(profile_files.get_profile_ops(profile))
        except (ValueError, OSError) as exc:
            return self._show_failure(exc)
        return self._show_done(APPLIED.format(name=profile["name"]))

    def save_profile(
        self, kind, name, contributor="", note=profile_files.DEFAULT_NOTE
    ) -> bool:
        """Save the current settings of ``kind`` under ``name``."""
        try:
            saved = profile_files.save_profile(
                self._directory, self._get_recipe(), kind, name, contributor, note
            )
        except (ValueError, OSError) as exc:
            return self._show_failure(exc)
        self.refresh()
        return self._show_done(SAVED.format(name=saved["name"], version=saved["version"]))

    def import_profile(self, path) -> bool:
        """Copy a profile file into the folder; the file itself is only read."""
        try:
            profile, is_new = profile_files.import_profile(self._directory, path)
        except (ValueError, OSError) as exc:
            return self._show_failure(exc)
        self.refresh()
        text = IMPORTED if is_new else ALREADY_THERE
        return self._show_done(text.format(name=profile["name"]))

    def export_profile(self, profile, path) -> bool:
        """Write ``profile`` to a file for sharing."""
        try:
            written = profile_files.export_profile(profile, path)
        except (ValueError, OSError) as exc:
            return self._show_failure(exc)
        return self._show_done(EXPORTED.format(name=profile["name"], file=written.name))

    def delete_profile(self, profile) -> bool:
        """Delete one of the photographer's own profiles."""
        path = next((path for path, known in self._entries or () if known == profile), None)
        try:
            if path is not None:
                profile_files.delete_profile(self._directory, path)
        except (ValueError, OSError) as exc:
            return self._show_failure(exc)
        self.refresh()
        return self._show_done(DELETED.format(name=profile["name"]))

    def _show_done(self, text) -> bool:
        self.set_subtitle(text)
        return True

    def _show_failure(self, exc) -> bool:
        self.set_subtitle(FAILED.format(reason=exc))
        return False

    # --- keeping up with the other window ---------------------------------

    def _on_map(self, _row):
        self.refresh()
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            self._window = root
            self._window_handler = root.connect(
                "notify::is-active", self._on_window_active
            )

    def _on_unmap(self, _row):
        if self._window is not None:
            self._window.disconnect(self._window_handler)
            self._window = None

    def _on_window_active(self, window, _pspec):
        if window.is_active():
            self.refresh()

    # --- menu entries and their dialogs -----------------------------------

    def _on_profile_clicked(self, _button, profile):
        self._popover.popdown()
        self.apply_profile(profile)

    def _on_save_clicked(self, _button):
        self._popover.popdown()
        kinds = profile_files.list_savable_kinds(self._get_recipe())
        if not kinds:
            self.set_subtitle(NOTHING_TO_SAVE)
            return
        group = Adw.PreferencesGroup()
        kind_row = Adw.ComboRow(title=SAVE_KIND_TITLE)
        kind_row.set_model(Gtk.StringList.new([SAVE_KIND_LABELS[kind] for kind in kinds]))
        # The conversion is what a film profile usually means, so it is
        # the one offered first when there is something of both.
        kind_row.set_selected(len(kinds) - 1)
        name_row = Adw.EntryRow(title=SAVE_NAME_TITLE)
        contributor_row = Adw.EntryRow(title=SAVE_CONTRIBUTOR_TITLE)
        note_row = Adw.EntryRow(title=SAVE_NOTE_TITLE, text=profile_files.DEFAULT_NOTE)
        for row in (kind_row, name_row, contributor_row, note_row):
            group.add(row)

        def save():
            self._save_or_ask(
                kinds[kind_row.get_selected()],
                name_row.get_text(),
                contributor_row.get_text(),
                note_row.get_text(),
            )

        self._ask(SAVE_HEADING, group, SAVE_BUTTON, save, body=SAVE_BODY)

    def _save_or_ask(self, kind, name, contributor, note):
        """Save; when that replaces a profile of the photographer's, ask first."""

        def save():
            self.save_profile(kind, name, contributor, note)

        replaced = profile_files.find_replaced_profile(self._directory, kind, name)
        if replaced is None:
            save()
            return
        self._ask(
            REPLACE_HEADING.format(name=replaced["name"]),
            None,
            REPLACE_BUTTON,
            save,
            body=REPLACE_BODY.format(
                kind=KIND_LABELS[kind], version=replaced["version"] + 1
            ),
            is_destructive=True,
        )

    def _on_import_clicked(self, _button):
        self._popover.popdown()
        dialog = Gtk.FileDialog(title=IMPORT_LABEL)
        dialog.set_filters(self._make_filters())
        dialog.open(self._get_window(), None, self._on_import_chosen)

    def _on_import_chosen(self, dialog, result):
        path = self._get_chosen_path(dialog.open_finish, result)
        if path is not None:
            self.import_profile(path)

    def _on_export_clicked(self, _button):
        self._popover.popdown()
        self.refresh()
        profiles = self.list_own_profiles() + self._shipped
        group, chooser = self._make_chooser(profiles)
        self._ask(
            EXPORT_HEADING,
            group,
            EXPORT_BUTTON,
            lambda: self._choose_export_file(profiles[chooser.get_selected()]),
        )

    def _choose_export_file(self, profile):
        dialog = Gtk.FileDialog(title=EXPORT_LABEL)
        dialog.set_filters(self._make_filters())
        dialog.set_initial_name(f"{profile['id']}.json")

        def on_chosen(source, result):
            path = self._get_chosen_path(source.save_finish, result)
            if path is not None:
                self.export_profile(profile, path)

        dialog.save(self._get_window(), None, on_chosen)

    def _on_delete_clicked(self, _button):
        self._popover.popdown()
        self.refresh()
        profiles = self.list_own_profiles()
        if not profiles:
            self.set_subtitle(NOTHING_TO_DELETE)
            return
        group, chooser = self._make_chooser(profiles)
        dialog = self._ask(
            DELETE_HEADING.format(name=profiles[0]["name"]),
            group,
            DELETE_BUTTON,
            lambda: self.delete_profile(profiles[chooser.get_selected()]),
            body=DELETE_BODY,
            is_destructive=True,
        )
        # The heading always names what Delete would remove.
        chooser.connect(
            "notify::selected",
            lambda row, _pspec: dialog.set_heading(
                DELETE_HEADING.format(name=profiles[row.get_selected()]["name"])
            ),
        )

    def _make_chooser(self, profiles):
        group = Adw.PreferencesGroup()
        chooser = Adw.ComboRow(title=CHOOSE_TITLE)
        chooser.set_model(Gtk.StringList.new([get_menu_label(p) for p in profiles]))
        group.add(chooser)
        return group, chooser

    def _ask(self, heading, child, button, on_accept, body="", is_destructive=False):
        """An alert dialog, with ``child`` in it; ``on_accept()`` runs on its button."""
        dialog = Adw.AlertDialog(heading=heading, body=body)
        dialog.set_extra_child(child)
        dialog.add_response("cancel", CANCEL_BUTTON)
        dialog.add_response("accept", button)
        dialog.set_response_appearance(
            "accept",
            Adw.ResponseAppearance.DESTRUCTIVE
            if is_destructive
            else Adw.ResponseAppearance.SUGGESTED,
        )
        dialog.set_default_response("cancel" if is_destructive else "accept")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response",
            lambda _dialog, response: on_accept() if response == "accept" else None,
        )
        dialog.present(self)
        return dialog

    def _make_filters(self):
        profiles_filter = Gtk.FileFilter()
        profiles_filter.set_name(FILTER_NAME)
        profiles_filter.add_pattern("*.json")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(profiles_filter)
        return filters

    def _get_window(self):
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def _get_chosen_path(self, finish, result):
        """The chosen file's path, or None (cancelled, or not on this computer)."""
        try:
            chosen = finish(result)
        except GLib.Error:
            return None  # the chooser was cancelled
        path = chosen.get_path() if chosen is not None else None
        if path is None:
            self.set_subtitle(NOT_LOCAL)
        return path
