"""The Jobs drawer: today's Queue pane, from any workspace (issue #257).

ADR-0012 D1 makes today's Queue pane (Convert, Apply Preset and Scan
Jobs) the Jobs drawer. It opens from any workspace with the header's
``Jobs`` button or Ctrl+J, and closes the same way or with its own close
button.

:class:`JobsDrawer` holds an ``Adw.OverlaySplitView`` (a final type, so
it is wrapped, not subclassed) with the drawer at the end (Luz, L5-A,
2027-01-01) and the workspaces as its content. It
sits beside the workspace when the window is at least 1,500 px wide;
below that it lies over the workspace (the window sets ``collapsed``
from its breakpoint). Open beside the Edit pane it would otherwise make
the window need 1,483 px (Luz, 2027-01-01; #265 can lower the point).

The hosted pane sits in ``kit.pane_scroller``, a scroller that scrolls
both ways, so it can never set the window's smallest size.

``is_child_shown(child)`` tells ``kit.is_out_of_view`` that the drawer's
contents are hidden while it is closed, so an error there still raises
its "see Jobs" toast. ``place_name`` is ``Jobs`` (``kit.place_name``).

#267 adds the drawer's own modes, a Stop per mode and the Jobs badge.

Issue: https://github.com/NRC2021/densilume/issues/257
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk  # noqa: E402

from .. import kit  # noqa: E402
from ..a11y import set_accessible_label  # noqa: E402
from .registry import JOBS_TITLE  # noqa: E402

#: The drawer's close button: its name and tooltip.
CLOSE_NAME = "Close Jobs"
CLOSE_TOOLTIP = "Close Jobs (Ctrl+J)"
#: Below this window width the drawer lies over the workspace (Luz, 2027-01-01).
BESIDE_FROM_WIDTH = 1500
#: The drawer's width: a fraction of the window, between these limits.
MIN_WIDTH = 360
MAX_WIDTH = 560
WIDTH_FRACTION = 0.4


class JobsDrawer(Adw.Bin):
    """The drawer at the window's end; ``set_content`` takes the workspaces."""

    place_name = JOBS_TITLE

    def __init__(self):
        super().__init__()
        self._split = Adw.OverlaySplitView()
        self._split.set_sidebar_position(Gtk.PackType.END)
        self._split.set_min_sidebar_width(MIN_WIDTH)
        self._split.set_max_sidebar_width(MAX_WIDTH)
        self._split.set_sidebar_width_fraction(WIDTH_FRACTION)
        self._split.set_show_sidebar(False)
        # Only a person opens or closes Jobs: unpinned, the split view
        # would close the drawer when the window narrows past 1,500 px
        # and open it when the window widens again.
        self._split.set_pin_sidebar(True)
        self._split.set_enable_show_gesture(False)
        self.set_child(self._split)

        self._panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._panel.add_css_class("jobs-drawer")
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(header, f"set_margin_{side}")(6)
        title = Gtk.Label(label=JOBS_TITLE)
        title.add_css_class("heading")
        title.set_hexpand(True)
        title.set_xalign(0.0)
        title.set_margin_start(6)
        header.append(title)
        close = Gtk.Button.new_from_icon_name("window-close-symbolic")
        close.add_css_class("flat")
        close.set_tooltip_text(CLOSE_TOOLTIP)
        set_accessible_label(close, CLOSE_NAME)
        close.connect("clicked", lambda _button: self.close())
        header.append(close)
        self._panel.append(header)
        self._panel.append(Gtk.Separator())
        self._hosted = None
        self._scroller = None
        self._split.set_sidebar(self._panel)

    def get_split_view(self):
        """The ``Adw.OverlaySplitView`` (the window's breakpoint sets ``collapsed``)."""
        return self._split

    def set_content(self, widget):
        """Lay the drawer beside or over ``widget`` (the workspaces)."""
        self._split.set_content(widget)

    def set_pane(self, pane):
        """Host ``pane`` (today's Queue pane) in the drawer, in its scroller."""
        if self._scroller is not None:
            self._panel.remove(self._scroller)
        self._hosted = pane
        self._scroller = kit.pane_scroller(pane)
        self._panel.append(self._scroller)

    def get_pane(self):
        """The pane the drawer hosts, or None."""
        return self._hosted

    def open(self):
        """Show the drawer."""
        self._split.set_show_sidebar(True)

    def close(self):
        """Hide the drawer."""
        self._split.set_show_sidebar(False)

    def toggle(self):
        """Show the drawer when hidden, hide it when shown."""
        self._split.set_show_sidebar(not self._split.get_show_sidebar())

    def is_open(self):
        """True while the drawer is shown."""
        return self._split.get_show_sidebar()

    def is_beside(self):
        """True when the open drawer sits beside the workspace, not over it."""
        return not self._split.get_collapsed()

    def is_child_shown(self, widget):
        """False for a widget in the drawer while it is closed (``kit.is_out_of_view``)."""
        inside = widget is self._panel or widget.is_ancestor(self._panel)
        return self.is_open() if inside else True
