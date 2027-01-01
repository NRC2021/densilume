"""A workspace of the main window, and the one that hosts today's panes (issue #257).

:class:`Workspace` is what every workspace builds on: its ``id``,
``title``, ``icon_name`` and ``place_name`` (how "see …" texts name it,
``kit.place_name``), and the ``shown()``/``hidden()`` hooks the window
calls when it switches to it or away.

:class:`LegacyWorkspace` hosts one or more of today's panes unchanged
(ADR-0012 D2), so the app stays usable while the workspaces are rebuilt
one per issue. With two panes it shows a small switch of named toggle
buttons over them (Capture: ``Scan`` | ``Calibration``; River R2,
2026-12-30) and remembers the chosen view while the app runs. Each pane
sits in ``kit.pane_scroller``, a scroller that scrolls both ways, so the
pane is laid out whole and scrolls in a smaller window (Luz,
2027-01-01).

Issue: https://github.com/NRC2021/densilume/issues/257
"""

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .. import kit  # noqa: E402


class Workspace(Gtk.Box):
    """The base of every workspace (see the module doc)."""

    def __init__(self, workspace_id, title, icon_name, place_name=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.id = workspace_id
        self.title = title
        self.icon_name = icon_name
        self.place_name = place_name or title
        self.set_hexpand(True)
        self.set_vexpand(True)

    def shown(self):
        """The window switched to this workspace."""

    def hidden(self):
        """The window switched away from this workspace."""


class LegacyWorkspace(Workspace):
    """Today's panes, unchanged, as views of one workspace.

    ``spec`` is a ``registry.WorkspaceSpec``; ``panes`` maps each of its
    view ids to the pane widget.
    """

    def __init__(self, spec, panes):
        super().__init__(spec.id, spec.title, spec.icon_name, spec.place_name)
        self._views = [(view_id, title) for view_id, title in spec.views]
        self._stack = Gtk.Stack()
        self._stack.set_hhomogeneous(False)
        self._stack.set_vhomogeneous(False)
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_hexpand(True)
        self._stack.set_vexpand(True)
        self._buttons = {}
        if len(self._views) > 1:
            self.append(self._build_view_switch())
        for view_id, title in self._views:
            self._stack.add_titled(kit.pane_scroller(panes[view_id]), view_id, title)
        self.append(self._stack)
        self.show_view(self._views[0][0])

    def _build_view_switch(self):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        row.add_css_class("linked")
        row.add_css_class("view-switch")
        row.set_halign(Gtk.Align.CENTER)
        row.set_margin_top(6)
        row.set_margin_bottom(6)
        first = None
        for view_id, title in self._views:
            button = Gtk.ToggleButton(label=title)
            if first is None:
                first = button
            else:
                button.set_group(first)
            button.connect("toggled", self._on_view_toggled, view_id)
            row.append(button)
            self._buttons[view_id] = button
        return row

    def _on_view_toggled(self, button, view_id):
        if button.get_active() and self._stack.get_visible_child_name() != view_id:
            self._stack.set_visible_child_name(view_id)

    def views(self):
        """``[(view id, title)]`` in order."""
        return list(self._views)

    def show_view(self, view_id):
        """Show the view ``view_id`` (``KeyError`` when there is none)."""
        if view_id not in dict(self._views):
            raise KeyError(view_id)
        self._stack.set_visible_child_name(view_id)
        button = self._buttons.get(view_id)
        if button is not None and not button.get_active():
            button.set_active(True)

    def visible_view(self):
        """The id of the view on screen."""
        return self._stack.get_visible_child_name()

    def view_of(self, widget):
        """The id of the view that holds ``widget``, or None."""
        for view_id, _title in self._views:
            page = self._stack.get_child_by_name(view_id)
            if widget is page or widget.is_ancestor(page):
                return view_id
        return None
