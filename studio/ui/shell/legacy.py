"""Today's panes, and the widget that shows them as one workspace's views (issue #257).

``workspace.LegacyWorkspace`` builds its workspace from these:

- :func:`build_pane` makes one of today's panes, exactly as the window
  built it before #257 (the Jobs drawer's Queue pane is the window's
  own: it is in no workspace);
- :class:`LegacyWorkspaceWidget` shows a workspace's panes unchanged
  (ADR-0012 D2). With two panes it shows a small switch of named toggle
  buttons over them (Capture: ``Scan`` | ``Calibration``; River R2,
  2026-12-30) and remembers the chosen view while the app runs. Each
  pane sits in ``kit.pane_scroller``, a scroller that scrolls both ways,
  so the pane is laid out whole and scrolls in a smaller window (Luz,
  2027-01-01). Its ``place_name`` names the workspace in "see …" texts
  (``kit.place_name``), and ``kit.is_out_of_view`` finds a view not on
  screen through its inner ``Gtk.Stack``.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

from .. import kit  # noqa: E402
from ..calibration_page import CalibrationPage  # noqa: E402
from ..compare_page import ComparePage  # noqa: E402
from ..convert_page import ConvertPage  # noqa: E402
from ..edit_page import EditPage  # noqa: E402
from ..export_page import ExportPage  # noqa: E402
from ..library_page import LibraryPage  # noqa: E402
from ..scan_page import ScanPage  # noqa: E402


def build_pane(pane_id, settings):
    """Today's pane ``pane_id``, built with the shared ``settings`` as before #257.

    ``ValueError`` for a pane id that no workspace hosts (the Queue
    pane is the Jobs drawer's, which the window builds).
    """
    if pane_id == "scan":
        return ScanPage(settings=settings)
    if pane_id == "convert":
        return ConvertPage(settings=settings)
    if pane_id == "export":
        return ExportPage(settings=settings)
    if pane_id == "calibration":
        return CalibrationPage()
    if pane_id == "library":
        return LibraryPage(settings=settings)
    if pane_id == "compare":
        return ComparePage()
    if pane_id == "edit":
        return EditPage(settings=settings)
    raise ValueError(f"no workspace pane {pane_id!r}")


class LegacyWorkspaceWidget(Gtk.Box):
    """A workspace's panes as its views (see the module doc).

    ``workspace`` is anything with the workspace's ``id``, ``title``,
    ``icon_name``, ``place_name`` and ``views`` (``(view id, title)``,
    the view ids being pane ids); ``panes`` maps each view id to its pane.
    """

    def __init__(self, workspace, panes):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.id = workspace.id
        self.title = workspace.title
        self.icon_name = workspace.icon_name
        self.place_name = workspace.place_name or workspace.title
        self.set_hexpand(True)
        self.set_vexpand(True)
        self._views = [(view_id, title) for view_id, title in workspace.views]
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
