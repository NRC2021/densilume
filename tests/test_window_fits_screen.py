"""Issue #406 — the window fits a laptop screen, and a hidden pane no longer sets its size.

On a 1366×768 laptop the main window opened taller than the screen, and
it could not be made smaller than the widest pane (Edit) and the tallest
(Convert) even while another pane was in view. The Preview window opened
1280×800.

- ``HiddenPaneTests`` — acceptance box 1: with Library showing, the
  main window's minimum width is below the Edit pane's and its minimum
  height below the Convert pane's (both failed before the fix), and it
  fits a 1366×768 screen.
- ``OpeningSizeTests`` — acceptance box 2: on a 1366×768 screen
  (stubbed) the main window and the Preview window open no wider and no
  taller than the screen; on a 2560×1440 screen (stubbed) they open at
  today's 1200×800 and 1280×800.
- ``PanesStillShowTests`` — acceptance box 3: each of the eight panes
  shows when its sidebar shortcut is used, and the loading overlay still
  covers every pane while the app starts.
- ``ScreenSizeTests`` — how ``studio.ui.screen_fit`` reads the screens
  (the smallest width and height across them) and caps a size.

GUI tests (skipped without a display). No window is ever presented:
minimum sizes are what GTK measures. The screen size is always stubbed,
so the result does not depend on the screen the tests run on. Adapter
discovery and the startup probes are stubbed, ``subprocess`` is blocked
and ``HOME`` and the XDG folders point at a scratch folder, so no
scanner, installed converter or real settings file is touched.

Issue: https://github.com/NRC2021/densilume/issues/406

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_window_fits_screen -v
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

LAPTOP = (1366, 768)
LARGE = (2560, 1440)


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

    def show_pane(self, window, position):
        """Show the pane at sidebar ``position`` (1-8) with its shortcut."""
        window.activate_action(f"win.page-{position}", None)
        harness.wait_idle()

    def minimum(self, widget):
        """``(width, height)``: the smallest size GTK lets ``widget`` have."""
        width = widget.measure(self.Gtk.Orientation.HORIZONTAL, -1)[0]
        height = widget.measure(self.Gtk.Orientation.VERTICAL, -1)[0]
        return width, height


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class HiddenPaneTests(_WindowCase):
    """Acceptance box 1: a pane out of view no longer sets the window's size."""

    def test_with_library_showing_the_window_needs_less_than_edit_and_convert(self):
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.library_page import LibraryPage

        self.stub_screen(LARGE)
        window = self.build_main_window()
        self.show_pane(window, 2)  # Ctrl+2: Library
        self.assertTrue(harness.is_reachable(harness.find_instance(window, LibraryPage)))

        window_width, window_height = self.minimum(window)
        edit_width, _edit_height = self.minimum(harness.find_instance(window, EditPage))
        _convert_width, convert_height = self.minimum(harness.find_instance(window, ConvertPage))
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
                convert_height,
                f"with Library showing the window still needs {window_height} px of "
                f"height; the hidden Convert pane needs {convert_height} px",
            )
        # So, on a laptop, Library can be made smaller than the screen.
        self.assertLessEqual(window_width, LAPTOP[0])
        self.assertLessEqual(window_height, LAPTOP[1])

    def test_switching_back_to_a_small_pane_lowers_the_minimum_again(self):
        """Edit makes the window wide; back on Library it may be narrow again."""
        from studio.ui.edit_page import EditPage

        self.stub_screen(LARGE)
        window = self.build_main_window()
        self.show_pane(window, 8)  # Ctrl+8: Edit
        edit_width, _height = self.minimum(harness.find_instance(window, EditPage))
        self.assertGreaterEqual(self.minimum(window)[0], edit_width)

        self.show_pane(window, 2)  # Ctrl+2: Library
        self.assertLess(self.minimum(window)[0], edit_width)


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
    """Acceptance box 3: every pane still shows; the overlay still covers them."""

    def page_classes(self):
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.compare_page import ComparePage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage

        # In sidebar order: Ctrl+1 is Scan, ... Ctrl+8 is Edit.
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
        from studio.ui.window import PAGES

        self.stub_screen(LAPTOP)
        window = self.build_main_window()
        classes = self.page_classes()
        self.assertEqual(len(classes), len(PAGES))
        pages = [harness.find_instance(window, cls) for cls in classes]
        for position, page in enumerate(pages, start=1):
            with self.subTest(pane=PAGES[position - 1][1]):
                self.show_pane(window, position)
                self.assertTrue(harness.is_reachable(page), f"{type(page).__name__} is hidden")
                self.assertTrue(harness.is_usable(page))
                others = [other for other in pages if other is not page]
                self.assertFalse(
                    any(harness.is_reachable(other) for other in others),
                    "another pane shows at the same time",
                )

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


if __name__ == "__main__":
    unittest.main()
