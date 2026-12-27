"""Issue #407 — Scan, Convert, Export and Calibration scroll on a laptop screen.

Those four panes were one long column with no scroll bar, so on a
1366×768 screen their last controls sat below the bottom of the screen
and could not be reached. Each pane now scrolls up and down as a whole,
heading included, when the window is shorter than it. The new test also
found Queue too tall (issue #407, Assumption 3), so Queue scrolls too.

- ``ScrollIntoViewTests`` — acceptance box 1: in a window 700 px tall,
  and in the shortest window allowed, each pane's last control
  (``Start Scan``, the Convert Results, ``Export Archive``, ``Save
  darktable XMP preset``, and Queue's ``Run Queue``) can be scrolled
  into view, and the pane's heading scrolls with it (Assumption 2).
- ``FocusScrollTests`` — Assumption 4: when keyboard focus moves to a
  control below the edge, the pane scrolls it into view.
- ``PaneHeightTests`` — acceptance box 2: no pane needs more than 600 px
  of height, so none can push the window taller than a laptop screen.
- ``ControlsStayTests`` — acceptance box 3: the scroller hides nothing
  on its pane, and asks for the page's full width (Assumption 2: only
  up-and-down scrolling). The existing pane tests run unchanged.

GUI tests (skipped without a display). No window is ever presented: the
window is given a size with ``Gtk.Widget.allocate``, and a control's
place is what GTK lays out. Adapter discovery and the startup probes are
stubbed, ``subprocess`` is blocked and ``HOME`` and the XDG folders point
at a scratch folder, so no scanner, installed converter or real settings
file is touched.

Issue: https://github.com/NRC2021/densilume/issues/407

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_panes_scroll -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The converters every window in these tests "finds".
_ADAPTER_NAMES = ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")

#: The window height the issue asks about, and the most any pane may need.
WINDOW_HEIGHT = 700
PANE_HEIGHT_LIMIT = 600
#: A laptop screen's height.
LAPTOP_HEIGHT = 768

#: What the stubbed scanner probe "finds" for the focus test: a ready
#: V550, so ``Start Scan`` can take focus.
READY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041", model="Epson Perfection V550 Photo"
)

#: (sidebar shortcut position, pane, role and name of its last control).
LAST_CONTROLS = (
    (1, "Scan", "button", "Start Scan"),
    (3, "Convert", "list-item", "No results yet"),  # the Results
    (5, "Export", "button", "Export Archive"),
    (7, "Calibration", "button", "Save darktable XMP preset"),
    (6, "Queue", "button", "Run Queue"),
)


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def _fake_adapters():
    return [
        SimpleNamespace(name=name, description=f"stub {name}", is_available=lambda: True)
        for name in _ADAPTER_NAMES
    ]


def _no_subprocess(*_args, **_kwargs):
    raise OSError("tests/test_panes_scroll.py: subprocess is blocked")


class _WindowCase(unittest.TestCase):
    """Builds the real main window: stubbed probes, scratch HOME and settings."""

    #: What the stubbed ``scanimage -L`` finds; none unless a class says so.
    SCANNERS = ()

    @classmethod
    def setUpClass(cls):
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Gtk = Gtk

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-panes-scroll-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = self.tmp / "home"
        home.mkdir()

        import studio.ui.convert_page as convert_module
        import studio.ui.preview_window as preview_module
        import studio.ui.queue_page as queue_module

        for patcher in (
            mock.patch.dict(
                os.environ,
                {
                    "HOME": str(home),
                    "XDG_CONFIG_HOME": str(home / ".config"),
                    "XDG_CACHE_HOME": str(home / ".cache"),
                    "XDG_DATA_HOME": str(home / ".local" / "share"),
                },
            ),
            mock.patch.object(subprocess, "Popen", _no_subprocess),
            mock.patch.object(convert_module, "get_all_adapters", _fake_adapters),
            mock.patch.object(queue_module, "get_all_adapters", _fake_adapters),
            mock.patch.object(preview_module, "get_all_adapters", _fake_adapters),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self, scanners=self.SCANNERS)
        self.window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(self.window.destroy)
        self.assertTrue(wait_for_startup(self.window), "startup never finished")

    # --- helpers ----------------------------------------------------------

    def show_pane(self, position):
        """Show the pane at sidebar ``position`` (1-8) with its shortcut."""
        self.window.activate_action(f"win.page-{position}", None)
        harness.wait_idle()

    def minimum(self, widget, orientation):
        return widget.measure(orientation, -1)[0]

    def min_height(self, widget):
        return self.minimum(widget, self.Gtk.Orientation.VERTICAL)

    def min_width(self, widget):
        return self.minimum(widget, self.Gtk.Orientation.HORIZONTAL)

    def lay_out(self, height):
        """Give the window ``height`` px (and the width it needs) and lay it out."""
        needed = self.min_height(self.window)
        self.assertLessEqual(
            needed,
            height,
            f"the window cannot be made {height} px tall: it needs {needed} px",
        )
        width = max(1200, self.min_width(self.window))
        self.window.allocate(width, height, -1, None)
        return height

    def is_pane_stack(self, widget):
        """True for the window's stack of panes (it holds one per sidebar row)."""
        from studio.ui.window import PAGES

        return isinstance(widget, self.Gtk.Stack) and all(
            widget.get_child_by_name(page_id) is not None for page_id, _title, _icon in PAGES
        )

    def pane_of(self, control):
        """The widget the window's pane stack holds for ``control``'s pane."""
        widget = control
        while widget is not None and not self.is_pane_stack(widget.get_parent()):
            widget = widget.get_parent()
        self.assertIsNotNone(widget, "the control is not on a pane")
        return widget

    def page_of(self, control):
        """The pane's page itself (``ScanPage``, …), inside its scroller."""
        viewport = self.page_scroller(control).get_child()
        self.assertIsInstance(viewport, self.Gtk.Viewport)
        return viewport.get_child()

    def page_scroller(self, control):
        """The scroller that moves ``control``'s whole pane, or a failure."""
        scroller = harness.owner(control, self.Gtk.ScrolledWindow)
        self.assertIsNotNone(scroller, "nothing above the control scrolls")
        self.assertIs(
            scroller,
            self.pane_of(control),
            "the control scrolls inside its pane, but the pane itself does not",
        )
        self.assertNotEqual(
            scroller.get_policy()[1],
            self.Gtk.PolicyType.NEVER,
            "the pane's scroller never scrolls up and down",
        )
        return scroller

    def bounds_in(self, widget, ancestor):
        ok, rect = widget.compute_bounds(ancestor)
        self.assertTrue(ok, f"{type(widget).__name__} has no place in {type(ancestor).__name__}")
        return rect.get_y(), rect.get_y() + rect.get_height()

    def in_view(self, control, scroller, window_height):
        """True when ``control`` is wholly inside the scroller and the window."""
        top, bottom = self.bounds_in(control, scroller)
        window_top, window_bottom = self.bounds_in(control, self.window)
        return (
            top >= 0
            and bottom <= scroller.get_height()
            and window_top >= 0
            and window_bottom <= window_height
        )

    def heading(self, page):
        """The pane's title label (the one with the ``page-title`` style)."""
        titles = [
            widget
            for widget in harness.walk(page)
            if isinstance(widget, self.Gtk.Label) and widget.has_css_class("page-title")
        ]
        self.assertEqual(len(titles), 1, "the pane has no single heading")
        return titles[0]


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScrollIntoViewTests(_WindowCase):
    """Acceptance box 1: the last control can be reached (heading included)."""

    def test_each_panes_last_control_can_be_scrolled_into_view_in_a_700_px_window(self):
        self.check_last_controls_reachable(lambda: WINDOW_HEIGHT, must_scroll=False)

    def test_and_in_the_shortest_window(self):
        """As short as the window may be, every pane has to scroll to reach the foot."""
        self.check_last_controls_reachable(lambda: self.min_height(self.window), must_scroll=True)

    def check_last_controls_reachable(self, window_height, must_scroll):
        """``must_scroll``: the last control starts out of view (not every
        pane is taller than 700 px under the test's default theme)."""
        for position, pane, role, name in LAST_CONTROLS:
            with self.subTest(pane=pane, control=name):
                self.show_pane(position)
                control = harness.find(self.window, role, name)
                scroller = self.page_scroller(control)
                height = self.lay_out(window_height())
                scroller.get_vadjustment().set_value(0)
                self.lay_out(height)

                # The heading scrolls with the pane (Assumption 2).
                self.assertTrue(self.heading(self.page_of(control)).is_ancestor(scroller))
                if must_scroll:
                    self.assertFalse(
                        self.in_view(control, scroller, height),
                        f"{name!r} is in view without scrolling in a {height} px window",
                    )

                # Scroll the way the mouse wheel does: to the foot of the pane.
                adjustment = scroller.get_vadjustment()
                adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
                self.lay_out(height)
                self.assertTrue(
                    self.in_view(control, scroller, height),
                    f"{name!r} is still out of view at the foot of the {pane} pane: "
                    f"{self.bounds_in(control, self.window)} in a {height} px window",
                )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class FocusScrollTests(_WindowCase):
    """Assumption 4: focus moving below the edge scrolls the control into view.

    A ready scanner is stubbed, so ``Start Scan`` and ``Preview`` can take
    focus at the foot of the Scan pane.
    """

    SCANNERS = (READY_SCANNER,)

    def last_focus_target(self, page):
        """The last named control on ``page``, in tree order, that can take focus."""
        targets = [
            widget
            for widget in harness.walk(page)
            if widget.get_focusable()
            and widget.get_can_focus()
            and harness.is_usable(widget)
            and harness.accessible_name(widget)
        ]
        self.assertTrue(targets, "nothing on the pane can take focus")
        return targets[-1]

    def test_focus_moving_below_the_edge_scrolls_the_control_into_view(self):
        for position, pane, role, name in LAST_CONTROLS:
            with self.subTest(pane=pane):
                self.show_pane(position)
                control = harness.find(self.window, role, name)
                scroller = self.page_scroller(control)
                target = self.last_focus_target(self.page_of(control))
                label = f"{type(target).__name__} {harness.accessible_name(target)!r}"
                # As short as the window may be, scrolled to the top.
                height = self.lay_out(self.min_height(self.window))
                scroller.get_vadjustment().set_value(0)
                self.lay_out(height)
                self.assertFalse(
                    self.in_view(target, scroller, height),
                    f"{label} is already in view in a {height} px window",
                )

                self.assertTrue(target.grab_focus(), f"{label} took no focus")
                harness.wait_idle()
                self.lay_out(height)
                self.assertTrue(
                    self.in_view(target, scroller, height),
                    f"focus moved to {label} on the {pane} pane, but it stayed out of view",
                )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PaneHeightTests(_WindowCase):
    """Acceptance box 2: no pane can push the window taller than a laptop."""

    def page_classes(self):
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.compare_page import ComparePage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage

        return (
            ScanPage,
            LibraryPage,
            ConvertPage,
            ComparePage,
            ExportPage,
            QueuePage,
            CalibrationPage,
            EditPage,
        )

    def test_no_pane_needs_more_than_600_px_of_height(self):
        """The four panes of the issue, and the four that scroll their own lists."""
        for cls in self.page_classes():
            with self.subTest(pane=cls.__name__):
                pane = self.pane_of(harness.find_instance(self.window, cls))
                needed = self.min_height(pane)
                self.assertLessEqual(
                    needed,
                    PANE_HEIGHT_LIMIT,
                    f"the {cls.__name__} needs {needed} px of height",
                )

    def test_the_window_fits_a_laptop_screen_on_each_scrolling_pane(self):
        for position, pane, _role, _name in LAST_CONTROLS:
            with self.subTest(pane=pane):
                self.show_pane(position)
                self.assertLessEqual(self.min_height(self.window), LAPTOP_HEIGHT)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ControlsStayTests(_WindowCase):
    """Acceptance box 3: the scroller hides nothing and changes no width."""

    def test_the_scroller_hides_nothing_on_its_pane(self):
        """The page inside the scroller shows, and is usable, as before."""
        for position, pane, role, name in LAST_CONTROLS:
            with self.subTest(pane=pane):
                self.show_pane(position)
                control = harness.find(self.window, role, name)
                scroller = self.page_scroller(control)
                page = self.page_of(control)
                self.assertTrue(harness.is_usable(page), f"the {pane} page is hidden or insensitive")
                named = [
                    widget
                    for widget in harness.walk(page)
                    if harness.is_usable(widget) and harness.accessible_name(widget)
                ]
                self.assertTrue(named, f"no usable named control on the {pane} pane")
                self.assertTrue(all(widget.is_ancestor(scroller) for widget in named))

    def test_a_scrolling_pane_keeps_the_width_its_page_needs(self):
        """Only up-and-down scrolling: the scroller asks for the page's full width."""
        for position, pane, role, name in LAST_CONTROLS:
            with self.subTest(pane=pane):
                self.show_pane(position)
                control = harness.find(self.window, role, name)
                scroller = self.page_scroller(control)
                self.assertEqual(scroller.get_policy()[0], self.Gtk.PolicyType.NEVER)
                page = self.page_of(control)
                self.assertGreaterEqual(self.min_width(scroller), self.min_width(page))


if __name__ == "__main__":
    unittest.main()
