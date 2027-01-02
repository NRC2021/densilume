"""The workspace switcher: one model, a header row and a bottom bar (issue #257).

:class:`WorkspaceSwitcher` holds the workspaces (id, title, icon, key)
and shows them twice:

- :attr:`WorkspaceSwitcher.header`: a linked row of toggle buttons for
  the window's header;
- :attr:`WorkspaceSwitcher.bottom`: the same buttons in a bar along the
  bottom, for a window narrower than 900 px (ADR-0012, Layout options).

Both rows always show the same workspace as active, exactly one. The
window decides which row is visible (its narrow breakpoint). #258 adds a
sidebar presentation from the same model.

Each button shows its icon and title, is named with its title (so a
screen reader and the GUI tests find "Capture") and has the tooltip
"Switch to Capture (Ctrl+1)", as today's sidebar rows do. These are our
own buttons rather than ``Adw.ViewSwitcher`` (Luz, L1-A, 2027-01-01):
their names are recorded, and one model gives every presentation.

A click on the button of the workspace already active counts as picking
it again. Grouped toggle buttons emit no "toggled" for it, so each
button reports that click itself (:class:`_WorkspaceButton`); the window
then closes a Jobs drawer that lies over the workspace, as picking
another workspace does.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

from ..a11y import set_accessible_label  # noqa: E402

#: A switcher button's tooltip.
TOOLTIP = "Switch to {title} ({key})"


class _WorkspaceButton(Gtk.ToggleButton):
    """A workspace button that also reports a click while it is the active one.

    In a group, GTK ignores a click on the active toggle button: it stays
    on and emits no "toggled". ``on_clicked_again()`` runs for exactly
    that click.
    """

    def __init__(self, on_clicked_again):
        super().__init__()
        self._on_clicked_again = on_clicked_again

    def do_clicked(self):
        was_active = self.get_active()
        Gtk.ToggleButton.do_clicked(self)
        if was_active and self.get_active():
            self._on_clicked_again()


class WorkspaceSwitcher:
    """The workspace buttons, in a header row and a bottom bar.

    ``workspaces`` is a sequence of ``(id, title, icon_name, key)`` in
    switcher order. ``on_selected(id)`` runs when a person picks a
    workspace, the active one included (not when :meth:`set_active` is
    called).
    """

    def __init__(self, workspaces, on_selected=None):
        self._order = [workspace_id for workspace_id, _t, _i, _k in workspaces]
        if len(set(self._order)) != len(self._order) or not self._order:
            raise ValueError("a switcher needs distinct workspace ids")
        self._on_selected = on_selected
        self._syncing = False
        self._active = self._order[0]
        self.header = self._build_row(workspaces, "workspace-switcher")
        self.bottom = self._build_row(workspaces, "workspace-switcher-bottom")
        self.bottom.set_halign(Gtk.Align.FILL)
        self.bottom.set_homogeneous(True)
        self.set_active(self._active)

    def _build_row(self, workspaces, css_class):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        row.add_css_class("linked")
        row.add_css_class(css_class)
        row.set_halign(Gtk.Align.CENTER)
        row.buttons = {}
        first = None
        for workspace_id, title, icon_name, key in workspaces:
            button = _WorkspaceButton(
                lambda workspace_id=workspace_id: self._on_picked_again(workspace_id)
            )
            button.set_child(Adw.ButtonContent(icon_name=icon_name, label=title))
            button.set_tooltip_text(TOOLTIP.format(title=title, key=key))
            set_accessible_label(button, title)
            if first is None:
                first = button
            else:
                button.set_group(first)
            button.connect("toggled", self._on_toggled, workspace_id)
            row.append(button)
            row.buttons[workspace_id] = button
        return row

    def _on_toggled(self, button, workspace_id):
        if self._syncing or not button.get_active():
            return
        self.set_active(workspace_id)
        if self._on_selected is not None:
            self._on_selected(workspace_id)

    def _on_picked_again(self, workspace_id):
        """A person clicked the button of the workspace already active."""
        if not self._syncing and self._on_selected is not None:
            self._on_selected(workspace_id)

    def set_active(self, workspace_id):
        """Show ``workspace_id`` as the active workspace in both rows."""
        if workspace_id not in self._order:
            raise KeyError(workspace_id)
        self._active = workspace_id
        self._syncing = True
        try:
            for row in (self.header, self.bottom):
                row.buttons[workspace_id].set_active(True)
        finally:
            self._syncing = False

    def get_active(self):
        """The active workspace's id."""
        return self._active

    def buttons(self, row=None):
        """``{id: button}`` of ``row`` (the header row by default)."""
        return dict((row or self.header).buttons)
