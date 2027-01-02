"""Issue #406 — the window fits a laptop screen, and a hidden pane no longer sets its size.

On a 1366×768 laptop the main window opened taller than the screen, and
it could not be made smaller than the widest pane (Edit) and the tallest
(Convert) even while another pane was in view. The Preview window opened
1280×800. The Edit pane and the Preview window were also wider than the
screen, because their toolbars never went on to a second line.

- ``HiddenPaneTests`` — acceptance box 1: with Library showing, the
  main window's minimum width is below the Edit pane's and its minimum
  height below the tallest hidden pane's (both failed before the fix),
  and it fits a 1366×768 screen. The tallest pane is Calibration or
  Convert on today's main and Edit once the long panes scroll (#407),
  so the height check compares with whichever is tallest. Since #257
  the window has breakpoints, so its smallest size is libadwaita's
  360×200 whichever pane shows, and each pane is laid out whole inside
  its own two-way scroller (Luz, 2027-01-01).
- ``BreakpointTests`` (issue #257) — laid out 1,600 px wide the Jobs
  drawer sits beside the workspace; 1,200 px wide it lies over it;
  800 px wide it does too and the switcher moves to the bottom bar.
  Jobs stays open or closed as the person left it. A click on the
  button of the workspace on screen closes Jobs lying over it. Below
  900 px the status bar, which doesn't scroll, fits the window's 360 px
  smallest width in the app's look (the window's own minimum is
  declared, so measuring the window can't show that); the bottom
  switcher does not yet (about 408 px: marked as a known failure until
  the layout is decided).
- ``OpeningSizeTests`` — acceptance box 2: on a 1366×768 screen
  (stubbed) the main window and the Preview window open no wider and no
  taller than the screen; on a 2560×1440 screen (stubbed) they open at
  today's 1200×800 and 1280×800.
- ``WidthOnALaptopTests`` — acceptance box 3: with a picture open (its
  name long, as the app's own file names are), the Edit pane (in the
  main window) and the Preview window need no more than 1366 px of
  width (both failed before the fix); laid out 2560 px wide, the
  settings column beside the picture is at most 520 px wide and the
  picture gets the rest; laid out 1366 px wide, every control on their
  toolbars shows, inside the window, and none covers another.
- ``PanesStillShowTests`` — acceptance box 4: each of the eight panes
  shows where the window keeps it (its workspace and view, or the Jobs
  drawer; issue #257), and the loading overlay still covers every pane
  while the app starts.
- ``ScreenSizeTests`` — how ``studio.ui.screen_fit`` reads the screens
  (the smallest width and height across them) and caps a size.

GUI tests (skipped without a display). No window is ever presented:
minimum sizes are what GTK measures, and a layout is what GTK allocates
when asked. The screen size is always stubbed, so the result does not
depend on the screen the tests run on. Adapter discovery and the startup
probes are stubbed, ``subprocess`` is blocked and ``HOME`` and the XDG
folders point at a scratch folder, so no scanner, installed converter or
real settings file is touched. The picture the Edit pane opens is a
small TIFF made in the scratch folder.

``WidthOnALaptopTests`` measures with the app's own look, because a test
process otherwise runs without libadwaita's stylesheet and its widths
come out smaller than the app's. It calls ``Adw.init()`` (what the app's
``Adw.Application`` does at startup; it stays for the rest of the
process, so the class sorts last in the last test module), adds
``studio/ui/style.css`` and sets an 11 pt desktop font, and puts the
stylesheet and the font back afterwards.

Issue: https://github.com/NRC2021/densilume/issues/406
Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_window_fits_screen -v
"""

import contextlib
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
from tests import window_support  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The converters every window in these tests "finds".
_ADAPTER_NAMES = ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")

LAPTOP = (1366, 768)
LARGE = (2560, 1440)

#: The settings column beside the picture is at most this wide (#406).
SETTINGS_COLUMN_MAX = 520

#: The desktop font the width tests measure with: Ubuntu 26.04's
#: interface font, at the size GNOME uses. Where it is not installed,
#: fontconfig puts another sans font of the same size in its place.
APP_FONT = "Ubuntu Sans 11"

#: libadwaita's smallest size for a window with breakpoints (issue #257).
WINDOW_MINIMUM = (360, 200)


@contextlib.contextmanager
def app_style(Gtk):
    """The app's look while the block runs: libadwaita, the app's CSS, the desktop font.

    The same look ``WidthOnALaptopTests`` measures in. ``Adw.init()``
    can't be undone, and starting it twice is harmless.
    """
    from gi.repository import Adw, Gdk

    from studio.main import STYLE_CSS

    Adw.init()
    provider = Gtk.CssProvider()
    provider.load_from_path(str(STYLE_CSS))
    display = Gdk.Display.get_default()
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    Gtk.Settings.get_default().set_property("gtk-font-name", APP_FONT)
    try:
        yield
    finally:
        Gtk.Settings.get_default().reset_property("gtk-font-name")
        Gtk.StyleContext.remove_provider_for_display(display, provider)

#: Two controls may overlap by this much: linked buttons share a border.
SHARED_BORDER = 1.0

#: The picture the width tests open: a long name of the kind the app
#: gives a file (a batch's first scan, adjusted, then saved from the Edit
#: pane). The file list must not grow wider to show it.
PICTURE_NAME = "Kodachrome_box_3_Christmas_1962_001_adjusted_edited.tiff"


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
    raise OSError("tests/test_window_fits_screen.py: subprocess is blocked")


class _WindowCase(unittest.TestCase):
    """Builds real windows: stubbed probes, scratch HOME and settings."""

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
        self.tmp = Path(
            tempfile.mkdtemp(prefix="pn-window-fits-screen-", dir=_SCRATCH_BASE)
        ).resolve()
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

        from tests.startup_support import stub_startup_probes

        stub_startup_probes(self)

    def stub_screen(self, size):
        """Make every window built from now on see one screen of ``size``."""
        from studio.ui import screen_fit

        patcher = mock.patch.object(screen_fit, "screen_size", return_value=size)
        patcher.start()
        self.addCleanup(patcher.stop)

    def build_main_window(self, wait=True):
        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import wait_for_startup

        window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(window.destroy)
        if wait:
            self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def build_preview_window(self):
        from studio.settings import Settings
        from studio.ui.preview_window import PreviewWindow

        window = PreviewWindow(
            settings=Settings(path=self.tmp / "preview.json"),
            presets_dir=self.tmp / "presets",
        )
        self.addCleanup(window.destroy)
        return window

    def show_pane(self, window, pane_class):
        """Show the pane ``pane_class`` as a person would (issue #257)."""
        return window_support.show_home(window, pane_class)

    def minimum(self, widget):
        """``(width, height)``: the smallest size GTK lets ``widget`` have."""
        width = widget.measure(self.Gtk.Orientation.HORIZONTAL, -1)[0]
        height = widget.measure(self.Gtk.Orientation.VERTICAL, -1)[0]
        return width, height


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class HiddenPaneTests(_WindowCase):
    """Acceptance box 1: a pane out of view no longer sets the window's size."""

    def test_with_library_showing_the_window_needs_less_than_the_hidden_panes(self):
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.compare_page import ComparePage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage

        self.stub_screen(LARGE)
        window = self.build_main_window()
        self.show_pane(window, LibraryPage)
        self.assertTrue(harness.is_reachable(harness.find_instance(window, LibraryPage)))

        window_width, window_height = self.minimum(window)
        edit_width, _edit_height = self.minimum(harness.find_instance(window, EditPage))
        # The tallest pane out of view: Calibration on today's main, Edit once
        # the long panes scroll (#407), so the check doesn't name one pane.
        hidden = (
            ScanPage, ConvertPage, ComparePage, ExportPage, QueuePage, CalibrationPage, EditPage
        )
        tallest_height, tallest = max(
            (self.minimum(harness.find_instance(window, page))[1], page.__name__) for page in hidden
        )
        with self.subTest("width"):
            self.assertLess(
                window_width,
                edit_width,
                f"with Library showing the window still needs {window_width} px of "
                f"width; the hidden Edit pane needs {edit_width} px",
            )
        with self.subTest("height"):
            self.assertLess(
                window_height,
                tallest_height,
                f"with Library showing the window still needs {window_height} px of "
                f"height; the tallest hidden pane, {tallest}, needs {tallest_height} px",
            )
        # So, on a laptop, Library can be made smaller than the screen.
        self.assertLessEqual(window_width, LAPTOP[0])
        self.assertLessEqual(window_height, LAPTOP[1])

    def test_no_pane_sets_the_window_minimum_and_each_is_laid_out_whole(self):
        """Whichever pane shows, the window may be 360×200; the pane scrolls inside it.

        Since #257 the window has breakpoints, so libadwaita gives it a
        smallest size of its own (Luz, 2027-01-01). Each pane sits in a
        scroller that scrolls both ways: laid out on a laptop screen, the
        pane gets at least its own smallest size and the scroller scrolls
        the rest.
        """
        from gi.repository import Gdk

        self.stub_screen(LARGE)
        window = self.build_main_window()
        content = window.get_content()
        for cls in window_support.home_classes()[:-1]:  # every pane; not the Preview window
            with self.subTest(pane=cls.__name__):
                page = self.show_pane(window, cls)
                # The window's own declared minimum: no pane raises it. What
                # must fit inside it is checked by BreakpointTests.
                self.assertEqual(self.minimum(window), WINDOW_MINIMUM)
                scroller = harness.owner(page, self.Gtk.ScrolledWindow)
                self.assertEqual(
                    scroller.get_policy(),
                    (self.Gtk.PolicyType.AUTOMATIC, self.Gtk.PolicyType.AUTOMATIC),
                )
                rect = Gdk.Rectangle()
                rect.x = rect.y = 0
                rect.width, rect.height = LAPTOP
                content.size_allocate(rect, -1)
                least_width = page.measure(self.Gtk.Orientation.HORIZONTAL, -1)[0]
                self.assertGreaterEqual(page.get_width(), least_width)
                least_height = page.measure(self.Gtk.Orientation.VERTICAL, page.get_width())[0]
                self.assertGreaterEqual(page.get_height(), least_height)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class BreakpointTests(_WindowCase):
    """Issue #257: the drawer lies over the workspace below 1,500 px; the switcher moves below 900 px."""

    def lay_out(self, window, width, height=700):
        """Lay the window out ``width`` px wide, as resizing it does.

        The breakpoints are checked where the window keeps them: on the
        box that holds its content.
        """
        from gi.repository import Gdk

        rect = Gdk.Rectangle()
        rect.x = rect.y = 0
        rect.width, rect.height = width, height
        window.get_content().get_parent().size_allocate(rect, -1)

    def rows(self, window):
        """``(header row, bottom bar)``: the two rows of workspace buttons."""
        from gi.repository import Adw

        header = bottom = None
        for button in harness.find_all(window, "toggle-button", "Capture"):
            if harness.owner(button, Adw.HeaderBar) is not None:
                header = button.get_parent()
            else:
                bottom = button.get_parent()
        return header, bottom

    def test_the_drawer_and_the_switcher_follow_the_width(self):
        from studio.ui.shell.jobs_drawer import JobsDrawer

        self.stub_screen(LARGE)
        window = self.build_main_window()
        drawer = harness.find_instance(window, JobsDrawer)
        header, bottom = self.rows(window)
        cases = (
            (1600, True, True),  # beside; switcher in the header
            (1200, False, True),  # over the workspace; switcher in the header
            (800, False, False),  # over the workspace; switcher at the bottom
            (1600, True, True),  # and back
        )
        for width, beside, in_header in cases:
            with self.subTest(width=width):
                self.lay_out(window, width)
                self.assertIs(drawer.is_beside(), beside)
                self.assertIs(header.get_visible(), in_header)
                self.assertIs(bottom.get_visible(), not in_header)

    def test_jobs_stays_as_the_person_left_it(self):
        self.stub_screen(LARGE)
        window = self.build_main_window()
        self.lay_out(window, 1600)
        window.open_jobs()
        for width in (1200, 800, 1600):
            self.lay_out(window, width)
            self.assertTrue(window.is_jobs_open(), f"{width} px wide closed Jobs")
        window.close_jobs()
        for width in (1200, 1600):
            self.lay_out(window, width)
            self.assertFalse(window.is_jobs_open(), f"{width} px wide opened Jobs")

    def test_a_click_on_the_workspace_on_screen_closes_jobs_lying_over_it(self):
        """Below 1,500 px, the button of the workspace on screen also closes Jobs.

        Picking another workspace closes a Jobs drawer that lies over the
        workspace. A click on the button of the workspace already on
        screen did nothing (grouped toggle buttons emit no "toggled"
        then); now it closes the drawer too, in the header and in the
        bottom bar. Beside the workspace, Jobs stays open.
        """
        self.stub_screen(LARGE)
        window = self.build_main_window()
        header, bottom = self.rows(window)
        cases = (
            (1200, header, False),  # over the workspace; the header's button
            (800, bottom, False),  # over the workspace; the bottom bar's button
            (1600, header, True),  # beside the workspace: Jobs stays open
        )
        for width, row, stays_open in cases:
            with self.subTest(width=width):
                self.lay_out(window, width)
                window.open_jobs()
                # Found and clicked without the reachability check: in a
                # window never presented, a breakpoint change leaves its
                # content unreachable (no frame clock; see lay_out).
                button = harness.find(row, "toggle-button", "Capture", reachable=None)
                self.assertTrue(button.get_active(), "Capture is not the workspace on screen")
                button.emit("clicked")
                harness.wait_idle()
                self.assertEqual(window.visible_workspace(), "capture")
                self.assertTrue(button.get_active(), "the button of the workspace on screen went off")
                self.assertIs(window.is_jobs_open(), stays_open)
        window.close_jobs()

    def narrow_rows(self):
        """``(window, bottom switcher, status bar)``, laid out 800 px wide in the app's look.

        With breakpoints the window declares its own smallest size,
        360 × 200 (Luz, 2027-01-01), so measuring the window says nothing
        about what fits inside it. The panes scroll; the bottom switcher
        and the status bar don't, so each must fit the window's smallest
        width on its own. They are measured in the app's look
        (:func:`app_style`): GTK's plain theme, which a test gets unless
        libadwaita was started first, draws them narrower.
        """
        from studio.ui.shell.status_bar import StatusBar

        self.enterContext(app_style(self.Gtk))
        self.stub_screen(LARGE)
        window = self.build_main_window()
        self.lay_out(window, 800)  # below 900 px: the switcher moves to the bottom
        _header, bottom = self.rows(window)
        self.assertTrue(bottom.get_visible(), "below 900 px the bottom switcher is not shown")
        return window, bottom, harness.find_instance(window, StatusBar)

    def assert_fits_the_smallest_window(self, name, row):
        least = row.measure(self.Gtk.Orientation.HORIZONTAL, -1)[0]
        smallest = WINDOW_MINIMUM[0]
        self.assertLessEqual(
            least, smallest, f"the {name} needs {least} px; the window may be {smallest} px wide"
        )

    def test_below_900_px_the_status_bar_fits_the_smallest_window(self):
        """The status bar fits in 360 px, with the scanner's words and its longest sentence."""
        from studio.session import KIND_SCANNER, KIND_WORK

        window, _bottom, status_bar = self.narrow_rows()
        window.session.set_scanner("ok", "Epson Perfection V550 — Ready", "Device: epkowa:001")
        states = (
            ("a conversion", "convert pane", KIND_WORK, "10 of 10 conversions finished…"),
            # The longest sentence the bar shows: the Preview window's Stop.
            (
                "the Preview window stopping", "scan session", KIND_SCANNER,
                "Stopping — the scan in progress will finish, then the session ends.",
            ),
        )
        for label, key, kind, text in states:
            with self.subTest(state=label):
                window.session.report_activity(key, kind, text, True)
                self.assert_fits_the_smallest_window(f"status bar ({label})", status_bar)

    @unittest.expectedFailure
    def test_below_900_px_the_bottom_switcher_fits_the_smallest_window(self):
        """The bottom switcher fits in 360 px. KNOWN TO FAIL: it needs about 408 px.

        Found in the #257 review fixes (2027-01-01). In the app's look
        (libadwaita, the app's CSS, the desktop font) its four buttons
        are as wide as the widest, about 99 px each, plus the bar's
        padding; in GTK's plain theme it is 344 px, which is why it
        looked as if it fitted. So a window 360 to about 408 px wide cuts
        the bar off. How to make it fit (icons only in a very narrow
        window, less padding, or a larger smallest window) is a layout
        decision, asked of Luz and River. Remove this marker when it
        fits: until then an unexpected pass fails the suite.
        """
        _window, bottom, _status_bar = self.narrow_rows()
        self.assert_fits_the_smallest_window("bottom switcher", bottom)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class OpeningSizeTests(_WindowCase):
    """Acceptance box 2: both windows open no bigger than the screen."""

    def assert_fits(self, size, screen, which):
        width, height = size
        self.assertLessEqual(width, screen[0], f"the {which} opens wider than the screen")
        self.assertLessEqual(height, screen[1], f"the {which} opens taller than the screen")
        # Room is left for the desktop's top bar.
        self.assertLess(height, screen[1], f"the {which} leaves no room for the top bar")

    def test_on_a_laptop_screen_the_main_window_opens_inside_it(self):
        self.stub_screen(LAPTOP)
        main = self.build_main_window(wait=False)
        self.assert_fits(tuple(main.get_default_size()), LAPTOP, "main window")

    def test_on_a_laptop_screen_the_preview_window_opens_inside_it(self):
        self.stub_screen(LAPTOP)
        preview = self.build_preview_window()
        self.assert_fits(tuple(preview.get_default_size()), LAPTOP, "Preview window")

    def test_on_a_large_screen_both_windows_keep_todays_size(self):
        self.stub_screen(LARGE)
        main = self.build_main_window(wait=False)
        self.assertEqual(tuple(main.get_default_size()), (1200, 800))
        preview = self.build_preview_window()
        self.assertEqual(tuple(preview.get_default_size()), (1280, 800))

    def test_with_no_screen_known_both_windows_keep_todays_size(self):
        self.stub_screen(None)
        main = self.build_main_window(wait=False)
        self.assertEqual(tuple(main.get_default_size()), (1200, 800))
        preview = self.build_preview_window()
        self.assertEqual(tuple(preview.get_default_size()), (1280, 800))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PanesStillShowTests(_WindowCase):
    """Acceptance box 4: every pane still shows; the overlay still covers them."""

    def page_classes(self):
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.compare_page import ComparePage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage

        # The eight panes, in the order the old sidebar listed them.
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

    def test_every_pane_shows_when_selected(self):
        """Each pane shows in its workspace and view, or in the Jobs drawer (issue #257)."""
        from studio.ui.shell import registry

        self.stub_screen(LAPTOP)
        window = self.build_main_window()
        classes = self.page_classes()
        homes = sum(len(spec.views) for spec in registry.WORKSPACES) + 1  # and Jobs
        self.assertEqual(len(classes), homes)
        pages = [harness.find_instance(window, cls) for cls in classes]
        for page in pages:
            with self.subTest(pane=type(page).__name__):
                self.show_pane(window, type(page))
                self.assertTrue(harness.is_reachable(page), f"{type(page).__name__} is hidden")
                self.assertTrue(harness.is_usable(page))
                in_view = [other for other in pages if harness.is_reachable(other)]
                if window.is_jobs_open():
                    # Jobs sits beside or over the one workspace pane in view.
                    self.assertEqual(len(in_view), 2, "more than one workspace pane shows")
                    self.assertIn(page, in_view)
                else:
                    self.assertEqual(in_view, [page], "another pane shows at the same time")

    def test_the_loading_overlay_covers_every_pane_while_starting(self):
        from studio.ui.loading_overlay import LoadingOverlay
        from tests.startup_support import wait_for_startup

        self.stub_screen(LAPTOP)
        window = self.build_main_window(wait=False)
        self.assertTrue(window.is_starting_up())
        overlay = window.get_loading_overlay()
        self.assertIsInstance(overlay, LoadingOverlay)
        self.assertTrue(harness.is_reachable(overlay))
        host = overlay.get_parent()
        self.assertIsInstance(host, self.Gtk.Overlay)
        covered = host.get_child()  # what the overlay is laid over
        self.assertIsNot(covered, overlay)
        for cls in self.page_classes():
            with self.subTest(pane=cls.__name__):
                page = harness.find_instance(window, cls)
                self.assertTrue(page.is_ancestor(covered), f"{cls.__name__} is not under the overlay")
                self.assertFalse(page.is_sensitive(), f"{cls.__name__} is usable while starting")

        self.assertTrue(wait_for_startup(window), "startup never finished")
        self.assertIsNone(overlay.get_parent())


class _FakeMonitors:
    """A ``Gio.ListModel`` of monitors, as ``Gdk.Display.get_monitors`` gives."""

    def __init__(self, sizes):
        self._monitors = [
            SimpleNamespace(
                get_geometry=lambda w=w, h=h: SimpleNamespace(x=0, y=0, width=w, height=h)
            )
            for w, h in sizes
        ]

    def get_n_items(self):
        return len(self._monitors)

    def get_item(self, index):
        return self._monitors[index]


def _fake_display(*sizes):
    monitors = _FakeMonitors(sizes)
    return SimpleNamespace(get_monitors=lambda: monitors)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScreenSizeTests(unittest.TestCase):
    """``screen_fit``: the screens it reads and the size it gives."""

    def setUp(self):
        from studio.ui import screen_fit

        self.screen_fit = screen_fit

    def test_one_screen_is_its_own_size(self):
        self.assertEqual(self.screen_fit.screen_size(_fake_display(LAPTOP)), LAPTOP)

    def test_several_screens_give_the_smallest_width_and_height(self):
        display = _fake_display((1920, 1080), (1080, 1920), (1600, 1200))
        self.assertEqual(self.screen_fit.screen_size(display), (1080, 1080))

    def test_screens_without_a_size_are_ignored(self):
        display = _fake_display((0, 0), (1366, 768))
        self.assertEqual(self.screen_fit.screen_size(display), LAPTOP)
        self.assertIsNone(self.screen_fit.screen_size(_fake_display((0, 0))))
        self.assertIsNone(self.screen_fit.screen_size(_fake_display()))

    def test_a_size_is_capped_by_the_screen_less_the_margin(self):
        margin = self.screen_fit.SCREEN_MARGIN
        with mock.patch.object(self.screen_fit, "screen_size", return_value=LAPTOP):
            self.assertEqual(self.screen_fit.fit_to_screen(1200, 800), (1200, 768 - margin))
            self.assertEqual(
                self.screen_fit.fit_to_screen(1400, 900), (1366 - margin, 768 - margin)
            )
            self.assertEqual(self.screen_fit.fit_to_screen(600, 400), (600, 400))

    def test_a_large_or_unknown_screen_leaves_the_size_alone(self):
        for screen in (LARGE, None):
            with self.subTest(screen=screen):
                with mock.patch.object(self.screen_fit, "screen_size", return_value=screen):
                    self.assertEqual(self.screen_fit.fit_to_screen(1280, 800), (1280, 800))

    def test_the_real_display_is_read_without_error(self):
        """Whatever the test machine's screens are, the answer has a usable shape."""
        size = self.screen_fit.screen_size()
        if size is not None:
            width, height = size
            self.assertGreater(width, 0)
            self.assertGreater(height, 0)


# --- widths with the app's own look (acceptance box 3) ----------------------


def _common_ancestor(first, second):
    """The nearest widget that holds both ``first`` and ``second``."""
    holders = set()
    node = first
    while node is not None:
        holders.add(node)
        node = node.get_parent()
    node = second
    while node is not None and node not in holders:
        node = node.get_parent()
    return node


def _child_holding(ancestor, widget):
    """The child of ``ancestor`` that holds ``widget``."""
    node = widget
    while node.get_parent() is not ancestor:
        node = node.get_parent()
    return node


def _beside_the_picture(root, canvas, panel):
    """``(picture column, settings column)``: the two sides of the canvas."""
    row = _common_ancestor(canvas, panel)
    return _child_holding(row, canvas), _child_holding(row, panel)


def _allocate(widget, width):
    """Lay ``widget`` out ``width`` px wide and as tall as it then needs."""
    from gi.repository import Gdk, Gtk

    rect = Gdk.Rectangle()
    rect.x = rect.y = 0
    rect.width = width
    rect.height = widget.measure(Gtk.Orientation.VERTICAL, width)[0]
    widget.size_allocate(rect, -1)


def _controls(root):
    """The reachable controls under ``root``, outermost first.

    A control's own parts (the toggle inside a menu button or a
    dropdown) are not listed apart from it.
    """
    from gi.repository import Gtk

    kinds = (Gtk.Button, Gtk.MenuButton, Gtk.DropDown, Gtk.Range, Gtk.CheckButton)
    found = []

    def visit(widget):
        child = widget.get_first_child()
        while child is not None:
            if harness.is_reachable(child):
                if isinstance(child, kinds):
                    found.append(child)
                else:
                    visit(child)
            child = child.get_next_sibling()

    visit(root)
    return found


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WidthOnALaptopTests(_WindowCase):
    """Acceptance box 3: the Edit pane and the Preview window fit 1366 px.

    Measured with the app's look: libadwaita's stylesheet, the app's own
    stylesheet and an 11 pt font (see the module docstring).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from gi.repository import Adw, Gdk

        from studio.main import STYLE_CSS

        Adw.init()
        cls.style = cls.Gtk.CssProvider()
        cls.style.load_from_path(str(STYLE_CSS))
        cls.Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), cls.style, cls.Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        cls.Gtk.Settings.get_default().set_property("gtk-font-name", APP_FONT)

    @classmethod
    def tearDownClass(cls):
        from gi.repository import Gdk

        cls.Gtk.Settings.get_default().reset_property("gtk-font-name")
        cls.Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), cls.style)
        super().tearDownClass()

    def edit_with_a_picture(self):
        """``(main window, Edit pane)``: Edit showing, a small TIFF open in it.

        The TIFF is made in the scratch folder, under :data:`PICTURE_NAME`.
        """
        from PIL import Image

        from studio.ui.edit_page import EditPage

        self.stub_screen(LARGE)
        window = self.build_main_window()
        self.show_pane(window, EditPage)
        edit = harness.find_instance(window, EditPage)
        picture = self.tmp / PICTURE_NAME
        Image.new("RGB", (64, 48), (120, 90, 60)).save(picture)
        self.assertEqual(edit.open_files([str(picture)]), 1)
        self.assertTrue(
            harness.wait_until(lambda: edit.get_current_base() is not None, timeout=15),
            "the picture never opened",
        )
        harness.wait_idle()
        return window, edit

    def preview_window(self):
        self.stub_screen(LARGE)
        window = self.build_preview_window()
        harness.wait_idle()
        return window

    def assert_shown_whole(self, root, toolbars):
        """Every control on ``toolbars`` shows inside ``root``, none over another.

        Linked buttons (the Preview window's After / Before / Split)
        share their 1 px border by design, so an overlap of up to
        :data:`SHARED_BORDER` px is not counted.
        """
        width = root.get_width()
        placed = []
        for toolbar in toolbars:
            for control in _controls(toolbar):
                name = harness.accessible_name(control) or type(control).__name__
                ok, bounds = control.compute_bounds(root)
                self.assertTrue(ok, f"{name!r} is not laid out")
                left, top = bounds.get_x(), bounds.get_y()
                right, bottom = left + bounds.get_width(), top + bounds.get_height()
                self.assertGreater(bounds.get_width(), 0, f"{name!r} has no width")
                self.assertGreater(bounds.get_height(), 0, f"{name!r} has no height")
                self.assertGreaterEqual(left, -0.5, f"{name!r} starts left of the window")
                self.assertLessEqual(
                    right,
                    width + 0.5,
                    f"{name!r} ends at {right:.0f} px, past the {width} px window",
                )
                for other, (o_left, o_top, o_right, o_bottom) in placed:
                    overlap_x = min(right, o_right) - max(left, o_left)
                    overlap_y = min(bottom, o_bottom) - max(top, o_top)
                    self.assertFalse(
                        overlap_x > SHARED_BORDER and overlap_y > SHARED_BORDER,
                        f"{name!r} covers {other!r} ({overlap_x:.1f} x {overlap_y:.1f} px)",
                    )
                placed.append((name, (left, top, right, bottom)))
        self.assertTrue(placed, "no controls found on the toolbars")

    def test_the_edit_pane_with_a_picture_fits_a_laptop_screen(self):
        window, edit = self.edit_with_a_picture()
        window_width, _height = self.minimum(window)
        edit_width, _height = self.minimum(edit)
        # The window may be narrower (#257: the pane scrolls inside it), but
        # on a laptop screen the Edit pane must show whole, with no scrolling.
        for which, width in (("the window", window_width), ("the Edit pane", edit_width)):
            self.assertLessEqual(
                width,
                LAPTOP[0],
                f"on Edit {which} needs {width} px of width; a laptop screen is "
                f"{LAPTOP[0]} px wide",
            )

    def test_the_preview_window_fits_a_laptop_screen(self):
        window = self.preview_window()
        width, _height = self.minimum(window)
        self.assertLessEqual(
            width,
            LAPTOP[0],
            f"the Preview window needs {width} px of width; a laptop screen is "
            f"{LAPTOP[0]} px wide",
        )

    def test_the_settings_column_beside_the_picture_is_at_most_520_px(self):
        """Laid out 2560 px wide, the picture gets the spare width, not the column.

        The column is never wider than 520 px, or than its own minimum
        where that is more (a wider font than Ubuntu Sans can need a few
        px more); its minimum is reported in the message.
        """
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.preview_canvas import PreviewCanvas

        _window, edit = self.edit_with_a_picture()
        preview = self.preview_window()
        for which, root in (("Edit pane", edit), ("Preview window", preview.get_content())):
            with self.subTest(which):
                canvas = harness.find_instance(root, PreviewCanvas)
                panel = harness.find_instance(root, AdjustmentPanel)
                picture_side, settings_side = _beside_the_picture(root, canvas, panel)
                _allocate(root, LARGE[0])
                least = self.minimum(settings_side)[0]
                width = settings_side.get_width()
                self.assertLessEqual(
                    width,
                    max(SETTINGS_COLUMN_MAX, least),
                    f"{LARGE[0]} px wide, the {which}'s settings column takes {width} px "
                    f"(it needs {least} px); the picture's side gets "
                    f"{picture_side.get_width()} px",
                )
                self.assertGreater(picture_side.get_width(), width)

    def test_laid_out_on_a_laptop_screen_every_toolbar_control_shows(self):
        """1366 px wide, the toolbars go on to more lines; no control is lost.

        The main window's content and the Preview window's content are laid
        out 1366 px wide: every control on their toolbars has a size, lies
        inside the window and covers no other control.
        """
        from studio.ui.edit_page import SAVE_LABEL, UNDO_TOOLTIP, ZOOM_FIT_TOOLTIP
        from studio.ui.recipe_toolbar import RecipeToolbar
        from studio.ui.retouch_brush import HEAL_LABEL

        window, edit = self.edit_with_a_picture()
        content = window.get_content()
        _allocate(content, LAPTOP[0])
        canvas_toolbar = _common_ancestor(
            harness.find(edit, "button", ZOOM_FIT_TOOLTIP),
            harness.find(edit, "toggle-button", HEAL_LABEL),
        )
        buttons = _common_ancestor(
            harness.find(edit, "button", UNDO_TOOLTIP),
            harness.find(edit, "button", SAVE_LABEL),
        )
        with self.subTest("Edit pane"):
            self.assert_shown_whole(
                content, (canvas_toolbar, harness.find_instance(edit, RecipeToolbar), buttons)
            )

        preview = self.preview_window()
        content = preview.get_content()
        _allocate(content, LAPTOP[0])
        toolbar = _common_ancestor(
            harness.find(preview, "toggle-button", "Draw tool"),
            harness.find(preview, "button", "Delete layout"),
        )
        with self.subTest("Preview window"):
            self.assert_shown_whole(
                content, (toolbar, harness.find_instance(preview, RecipeToolbar))
            )


if __name__ == "__main__":
    unittest.main()
