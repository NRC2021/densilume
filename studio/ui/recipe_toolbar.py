"""Copy, paste and presets toolbar for recipes (issue #75, PAR-05).

One horizontal toolbar, shared by the Edit pane (:mod:`studio.ui.edit_page`)
and the Preview window (issue #73's AdjustmentPanel neighbourhood):

- ``Copy Settings`` / ``Copy Selected Settings…`` / ``Paste Settings`` —
  the recipe clipboard (:data:`studio.recipe_edit.CLIPBOARD`, decision
  E5: no Ctrl+C/V, toolbar buttons only);
- ``Presets`` — apply, save and delete named partial recipes under
  ``~/.config/densilume/presets/`` (:mod:`studio.presets`, backlog APP-006).

The host passes ``get_recipe``/``set_recipe`` callables and a ``notify``
sink; the widget never raises into GTK. Every ``ValueError`` from
:mod:`studio.recipe_edit` / :mod:`studio.presets` becomes a
``notify(str(exc))``.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_recipe_toolbar -v
"""

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .. import ops as oplib  # noqa: E402
from .. import presets  # noqa: E402
from .. import recipe as recipes  # noqa: E402
from ..recipe_edit import (
    CLIPBOARD,
    NON_TRANSFERABLE_OPS,
    merge_transferable_ops,
    pick_ops,
)  # noqa: E402

#: Toolbar button labels (plan §3, used verbatim).
COPY_ALL_LABEL = "Copy Settings"
COPY_SELECTED_LABEL = "Copy Selected Settings…"
PASTE_LABEL = "Paste Settings"
PRESETS_LABEL = "Presets"
POPOVER_COPY_LABEL = "Copy"
SAVE_PRESET_LABEL = "Save as Preset…"
DELETE_PRESET_LABEL = "Delete Preset…"

#: Dialog text (plan §3, used verbatim).
SAVE_DIALOG_TITLE = "Save as Preset"
SAVE_ENTRY_PLACEHOLDER = "Preset name"
CANCEL_LABEL = "Cancel"
SAVE_LABEL = "Save"
DELETE_LABEL = "Delete"

#: Notifications (plan §3 where given; the rest are minimal honest ones).
EMPTY_PASTE_TEXT = "Nothing to paste — copy settings first"


def _set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


class RecipeToolbar(Gtk.Box):
    """Copy/paste/presets for ONE recipe, edited through callables.

    ``get_recipe()`` returns the recipe being edited and
    ``set_recipe(recipe)`` replaces it. ``notify(str)`` surfaces a
    message (toast or status line); it defaults to a no-op. The
    clipboard and presets directory are injectable for tests.
    """

    def __init__(
        self,
        get_recipe,
        set_recipe,
        notify=None,
        clipboard=None,
        presets_dir=None,
        **kwargs,
    ):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, **kwargs)
        self._get_recipe = get_recipe
        self._set_recipe = set_recipe
        self._notify = notify if callable(notify) else (lambda message: None)
        self._clipboard = clipboard if clipboard is not None else CLIPBOARD
        self._presets_dir = (
            presets_dir if presets_dir is not None else presets.default_presets_dir()
        )
        self._copy_checks = []
        self._preset_buttons = []
        self._preset_labels = []
        self._preset_files = []
        self._build_buttons()
        self.refresh_presets()

    # --- widget construction ---------------------------------------------

    def _build_buttons(self):
        self.copy_button = Gtk.Button(label=COPY_ALL_LABEL)
        self.copy_button.connect("clicked", self._on_copy_all_clicked)
        _set_accessible_label(self.copy_button, COPY_ALL_LABEL)
        self.append(self.copy_button)

        self.copy_selected_button = Gtk.Button(label=COPY_SELECTED_LABEL)
        self.copy_selected_button.connect("clicked", self._on_copy_selected_open)
        _set_accessible_label(self.copy_selected_button, COPY_SELECTED_LABEL)
        self.append(self.copy_selected_button)

        self.paste_button = Gtk.Button(label=PASTE_LABEL)
        self.paste_button.connect("clicked", self._on_paste_clicked)
        _set_accessible_label(self.paste_button, PASTE_LABEL)
        self.append(self.paste_button)

        self.presets_button = Gtk.MenuButton(label=PRESETS_LABEL)
        _set_accessible_label(self.presets_button, PRESETS_LABEL)
        self.append(self.presets_button)

        # "Copy Selected Settings…" popover: one checkbox per op + Copy.
        self._copy_popover = Gtk.Popover()
        self._copy_popover.set_parent(self.copy_selected_button)
        copy_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        for margin in ("top", "bottom", "start", "end"):
            getattr(copy_box, f"set_margin_{margin}")(6)
        self._copy_check_box = copy_box
        self._copy_popover.set_child(copy_box)

        copy_button = Gtk.Button(label=POPOVER_COPY_LABEL)
        copy_button.add_css_class("suggested-action")
        copy_button.connect("clicked", self._on_copy_selected_clicked)
        self._copy_go_button = copy_button

        # "Presets" menu popover.
        self._presets_popover = Gtk.Popover()
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        for margin in ("top", "bottom", "start", "end"):
            getattr(outer, f"set_margin_{margin}")(6)
        self._preset_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        outer.append(self._preset_box)
        outer.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        self.save_preset_button = Gtk.Button(label=SAVE_PRESET_LABEL)
        self.save_preset_button.connect("clicked", self._on_save_preset_clicked)
        outer.append(self.save_preset_button)
        self.delete_preset_button = Gtk.Button(label=DELETE_PRESET_LABEL)
        self.delete_preset_button.connect("clicked", self._on_delete_preset_clicked)
        outer.append(self.delete_preset_button)
        self._presets_popover.set_child(outer)
        # Re-read the presets folder every time the menu opens (issue
        # #204): the Edit pane and the Preview window share the folder,
        # so a preset saved or deleted in one must show in the other.
        self._presets_popover.connect("show", lambda _popover: self.refresh_presets())
        self.presets_button.set_popover(self._presets_popover)

    # --- methods the buttons call (also called by tests directly) --------

    def copy_all(self) -> int:
        """Copy the whole recipe; return the number of ops copied."""
        try:
            count = self._clipboard.copy(self._get_recipe())
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
            return 0
        self._notify(f"Copied {count} setting(s)")
        return count

    def copy_selected(self, op_ids) -> int:
        """Copy only ``op_ids``; return the number of ops copied."""
        try:
            count = self._clipboard.copy(self._get_recipe(), op_ids)
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
            return 0
        self._notify(f"Copied {count} setting(s)")
        return count

    def paste(self) -> bool:
        """Paste the held ops onto the current recipe.

        False plus the §3 "Nothing to paste…" message when nothing was
        copied; otherwise the recipe is replaced and the paste count is
        notified.
        """
        if not self._clipboard.has_content:
            self._notify(EMPTY_PASTE_TEXT)
            return False
        try:
            pasted = self._clipboard.paste_onto(self._get_recipe())
            self._set_recipe(pasted)
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
            return False
        self._notify(f"Pasted {len(self._clipboard.op_ids())} setting(s)")
        return True

    def apply_preset(self, name, file=None) -> bool:
        """Merge the named preset into the current recipe; toast the result.

        ``file`` is the menu entry's own preset file (issue #304), so a
        click always loads the file it lists. Retouch strokes in a
        hand-written preset are never applied, and the current recipe keeps
        its own (decision D4, issue #165).
        """
        try:
            loaded = presets.load_preset(self._presets_dir, name, file=file)
            merged = merge_transferable_ops(self._get_recipe(), loaded["ops"])
            self._set_recipe(merged)
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
            return False
        self._notify(f'Applied preset "{loaded["name"]}"')
        return True

    def save_preset(self, name, op_ids=None) -> "Path | None":
        """Save the chosen ops (default: all) as the named preset."""
        try:
            ops = pick_ops(self._get_recipe(), op_ids)
            path, backup = presets.save_preset_keeping(self._presets_dir, name, ops)
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
            return None
        self.refresh_presets()
        message = f'Saved preset "{str(name).strip()}"'
        if backup is not None:
            message += (
                f" — the preset {recipes.NEWER_VERSION} was kept as {backup.name}"
            )
        self._notify(message)
        return path

    def delete_preset(self, name, file=None) -> bool:
        """Delete the named preset (``file``: that entry's own file, #304)."""
        try:
            removed = presets.delete_preset(self._presets_dir, name, file=file)
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
            return False
        self.refresh_presets()
        if removed:
            self._notify(f'Deleted preset "{name}"')
            return True
        self._notify(f'No preset named "{name}"')
        return False

    def refresh_presets(self) -> list:
        """Rebuild the Presets menu from disk; return the display names."""
        try:
            entries = presets.list_preset_entries(self._presets_dir)
        except (ValueError, OSError):
            entries = []
        names = [entry["name"] for entry in entries]
        self._preset_labels = [presets.preset_label(entry) for entry in entries]
        # Each entry acts on its own file, even when two share a name (#304).
        self._preset_files = [entry["file"] for entry in entries]
        for button in self._preset_buttons:
            self._preset_box.remove(button)
        self._preset_buttons = []
        for name, label, file in zip(names, self._preset_labels, self._preset_files):
            button = Gtk.Button(label=label)
            button.set_halign(Gtk.Align.FILL)
            button.connect("clicked", self._on_preset_clicked, name, file)
            self._preset_box.append(button)
            self._preset_buttons.append(button)
        return names

    # --- popover / dialog wiring ------------------------------------------

    def _on_copy_all_clicked(self, _button):
        self.copy_all()

    def _on_paste_clicked(self, _button):
        self.paste()

    def _on_copy_selected_open(self, _button):
        """Fill the checkbox popover from the current recipe, then open it."""
        self._rebuild_copy_checks()
        self._copy_popover.popup()

    def _rebuild_copy_checks(self):
        """(Re)build one checked box per copyable op of the current recipe.

        Steps in :data:`NON_TRANSFERABLE_OPS` (retouch strokes,
        densitometer points) are left out: they stay with their own file,
        so a box for them would copy nothing (issue #319). A recipe of
        only those steps gives an empty list, and Copy then copies 0.

        Split from the popup so tests can drive the checkboxes without
        putting the popover on screen (a popup needs a toplevel window).
        """
        while True:
            child = self._copy_check_box.get_first_child()
            if child is None:
                break
            self._copy_check_box.remove(child)
        self._copy_checks = []
        try:
            recipe = self._get_recipe()
            for op in recipe.ops:
                if op["op"] in NON_TRANSFERABLE_OPS:
                    continue
                check = Gtk.CheckButton(label=oplib.get(op["op"]).LABEL)
                check.set_active(True)
                self._copy_check_box.append(check)
                self._copy_checks.append((op["op"], check))
        except (ValueError, OSError) as exc:
            self._notify(str(exc))
        self._copy_check_box.append(self._copy_go_button)

    def _on_copy_selected_clicked(self, _button):
        op_ids = [op_id for op_id, check in self._copy_checks if check.get_active()]
        self.copy_selected(op_ids)
        self._copy_popover.popdown()

    def _on_preset_clicked(self, _button, name, file=None):
        self.apply_preset(name, file=file)
        self._presets_popover.popdown()

    def _on_save_preset_clicked(self, _button):
        dialog = Adw.AlertDialog(heading=SAVE_DIALOG_TITLE)
        entry = Gtk.Entry()
        entry.set_placeholder_text(SAVE_ENTRY_PLACEHOLDER)
        _set_accessible_label(entry, SAVE_ENTRY_PLACEHOLDER)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", CANCEL_LABEL)
        dialog.add_response("save", SAVE_LABEL)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_save_preset_response, entry)
        self._present(dialog)
        self._presets_popover.popdown()

    def _on_save_preset_response(self, dialog, response, entry):
        try:
            if response == "save":
                self.save_preset(entry.get_text())
        finally:
            self._close_dialog(dialog)

    def _on_delete_preset_clicked(self, _button):
        self._presets_popover.popdown()
        names = self.refresh_presets()
        if not names:
            self._notify("There are no presets to delete")
            return
        dialog = Adw.AlertDialog(heading=f'Delete preset "{names[0]}"?')
        dropdown = Gtk.DropDown.new_from_strings(list(self._preset_labels))
        dialog.set_extra_child(dropdown)
        dialog.add_response("cancel", CANCEL_LABEL)
        dialog.add_response("delete", DELETE_LABEL)
        dialog.set_response_appearance(
            "delete", Adw.ResponseAppearance.DESTRUCTIVE
        )
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dropdown.connect("notify::selected", self._on_delete_dropdown_selected, dialog, names)
        dialog.connect(
            "response", self._on_delete_preset_response, dropdown, names,
            list(self._preset_files),
        )
        self._present(dialog)

    def _on_delete_dropdown_selected(self, dropdown, _pspec, dialog, names):
        """The heading always names what Delete would remove (§3)."""
        index = dropdown.get_selected()
        if 0 <= index < len(names):
            dialog.set_heading(f'Delete preset "{names[index]}"?')

    def _on_delete_preset_response(self, dialog, response, dropdown, names, files=None):
        try:
            if response == "delete":
                index = dropdown.get_selected()
                if 0 <= index < len(names):
                    file = files[index] if files is not None else None
                    self.delete_preset(names[index], file=file)
        finally:
            self._close_dialog(dialog)

    @staticmethod
    def _close_dialog(dialog):
        """Close a presented dialog; a no-op on one that never opened.

        Closing an un-presented Adw.AlertDialog logs an
        Adwaita-CRITICAL, and tests drive the response signal without
        ever putting the dialog on screen.
        """
        if dialog.get_root() is not None:
            dialog.close()

    def _present(self, dialog):
        """Show a dialog over the toolbar's window, when there is one.

        The dialog is kept on ``self._dialog`` so tests can drive its
        ``response`` signal without a window (the preview window's
        layout dialogs do the same).
        """
        self._dialog = dialog
        root = self.get_root()
        if root is not None:
            dialog.present(root)
