"""Shared set-up for tests that build the real main window (issue #257).

Not a test module itself; test files import it as
``from tests import window_support``.

- :class:`WindowCase` builds the real ``StudioWindow`` the way a test
  may: adapter discovery and the startup probes are stubbed,
  ``subprocess`` is blocked, and ``HOME`` and the XDG folders point at a
  scratch folder, so no scanner, installed converter or real settings
  file is touched. The window is never presented. It came from
  ``tests/test_names_match_screen.py`` (issue #384).
- :func:`build_on_first_use` opens the widgets that only exist once a
  person has used them: the Edit pane's Guide and Densitometer (a file
  is opened), the Convert pane's detected-frame rows (detection is
  stubbed) and a Preview window exposure row (``+ Add Exposure`` is
  clicked). It returns the Preview window.
- :func:`show_home` shows the pane a test wants through the window's
  public navigation only, the way a person would. Every GUI test that
  switches panes goes through it, so a change to the window's
  navigation changes this one helper.
- :func:`home_classes` lists today's pane classes and the Preview
  window, the "homes" a control can have.

GTK is imported lazily, so a test file that imports this still loads
where PyGObject is missing (the filmscan venv); its GUI classes skip.

Issue: https://github.com/NRC2021/densilume/issues/257
Issue: https://github.com/NRC2021/densilume/issues/384

Run the tests that use it from the repo root, e.g.:

    GTK_A11Y=none python3 -m unittest tests.test_names_match_screen tests.test_control_census -v
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import gui_harness as harness

SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The converters every window in these tests "finds".
ADAPTER_NAMES = ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")


def gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = gtk_available()


def fake_adapters():
    """Five stub converters, all "available"."""
    return [
        SimpleNamespace(name=name, description=f"stub {name}", is_available=lambda: True)
        for name in ADAPTER_NAMES
    ]


def no_subprocess(*_args, **_kwargs):
    raise OSError("tests/window_support.py: subprocess is blocked")


def require_display():
    """Skip the calling test class unless GTK can open a display."""
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Gtk
    except Exception as exc:  # pragma: no cover - env dependent
        raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
    if not Gtk.init_check():
        raise unittest.SkipTest("no display available for GUI tests")
    try:
        Gtk.Window()  # canary: some setups pass init_check but fail here
    except RuntimeError as exc:
        raise unittest.SkipTest(f"display unusable: {exc}")
    return Gtk


def isolate(test_case, prefix="pn-window-"):
    """Scratch ``HOME``/XDG folders, blocked ``subprocess``, stub adapters.

    Returns the scratch folder (removed when the test ends).
    """
    tmp = Path(tempfile.mkdtemp(prefix=prefix, dir=SCRATCH_BASE)).resolve()
    test_case.addCleanup(shutil.rmtree, tmp, True)
    home = tmp / "home"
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
        mock.patch.object(subprocess, "Popen", no_subprocess),
        mock.patch.object(convert_module, "get_all_adapters", fake_adapters),
        mock.patch.object(queue_module, "get_all_adapters", fake_adapters),
        mock.patch.object(preview_module, "get_all_adapters", fake_adapters),
    ):
        patcher.start()
        test_case.addCleanup(patcher.stop)
    return tmp


def build_window(test_case, tmp, scanners=()):
    """The real main window, started up, destroyed when the test ends."""
    from studio.settings import Settings
    from studio.ui.window import StudioWindow
    from tests.startup_support import stub_startup_probes, wait_for_startup

    stub_startup_probes(test_case, scanners=scanners)
    window = StudioWindow(settings=Settings(path=tmp / "settings.json"))
    test_case.addCleanup(window.destroy)
    test_case.assertTrue(wait_for_startup(window), "startup never finished")
    return window


class WindowCase(unittest.TestCase):
    """Builds the real main window: stubbed probes, scratch HOME and settings."""

    @classmethod
    def setUpClass(cls):
        cls.Gtk = require_display()

    def setUp(self):
        from studio.settings import Settings

        self.Settings = Settings
        self.tmp = isolate(self)
        self.window = build_window(self, self.tmp)


def home_classes():
    """Today's pane classes and the Preview window, in sidebar order."""
    from studio.ui.calibration_page import CalibrationPage
    from studio.ui.compare_page import ComparePage
    from studio.ui.convert_page import ConvertPage
    from studio.ui.edit_page import EditPage
    from studio.ui.export_page import ExportPage
    from studio.ui.library_page import LibraryPage
    from studio.ui.preview_window import PreviewWindow
    from studio.ui.queue_page import QueuePage
    from studio.ui.scan_page import ScanPage

    return (
        ScanPage, LibraryPage, ConvertPage, ComparePage, ExportPage,
        QueuePage, CalibrationPage, EditPage, PreviewWindow,
    )


def show_home(window, pane_class):
    """Show the pane ``pane_class`` in ``window``; return it.

    The window's ``reveal`` shows the workspace and view that hold the
    pane, or opens the Jobs drawer for the pane it hosts (issue #257).
    A pane in a workspace is shown with the drawer closed, so exactly
    one pane is in view. Raises ``AssertionError`` when the pane is not
    shown afterwards.
    """
    from studio.ui.shell import registry

    harness.wait_idle()
    page = harness.find_instance(window, pane_class)
    if not window.reveal(page):
        raise AssertionError(f"the window has no home for {pane_class.__name__}")
    if any(
        page.is_ancestor(window.get_workspace(workspace_class.id))
        for workspace_class in registry.WORKSPACES
    ):
        window.close_jobs()
    harness.wait_idle()
    if not harness.is_reachable(page):
        raise AssertionError(f"{pane_class.__name__} is not shown after reveal")
    return page


def write_tiff(folder, name, size=(96, 64)):
    """A small RGB TIFF in ``folder``."""
    from PIL import Image

    path = Path(folder) / name
    Image.new("RGB", size, (150, 110, 80)).save(path, dpi=(300, 300))
    return path


def showing(root, role, text):
    """The one reachable control with ``role`` that shows ``text``.

    Found by its words, not its name, so building the windows never
    depends on the names a test checks.
    """
    matches = [
        widget
        for widget in harness.find_all(root, role, reachable=True)
        if harness.shown_text(widget) == text
    ]
    if len(matches) != 1:
        raise AssertionError(f"{len(matches)} {role} showing {text!r}")
    return matches[0]


def build_on_first_use(test_case, window, tmp):
    """Open the widgets that only exist once a person has used them.

    Returns the Preview window (destroyed when the test ends).
    """
    from studio.settings import Settings
    from studio.ui.convert_page import ConvertPage
    from studio.ui.preview_window import PreviewWindow
    import studio.ui.convert_page as convert_module

    # Opening a file starts worker threads: they land before the
    # test's stubs go (issue #403).
    harness.finish_work_before_cleanup(test_case)

    # Edit pane: the Guide and the Densitometer are built when the
    # first file opens.
    test_case.assertEqual(window.open_in_edit([str(write_tiff(tmp, "edit.tif"))]), 1)
    test_case.assertTrue(
        harness.wait_until(
            lambda: any(
                harness.shown_text(widget) == "Guide"
                for widget in harness.find_all(window, "toggle-button")
            ),
            timeout=20,
        ),
        "the Edit pane never built its Guide",
    )
    harness.wait_idle()

    # Convert pane: the detected-frame rows and Convert Selected
    # Frames appear after detection (stubbed: two frames).
    convert = show_home(window, ConvertPage)
    window.on_scan_complete(str(write_tiff(tmp, "strip.tif")))
    frames = {
        "frames": [
            {"x0": 0, "y0": 0, "x1": 40, "y1": 64},
            {"x0": 48, "y0": 0, "x1": 96, "y1": 64},
        ],
        "axis": "horizontal",
    }
    with mock.patch.object(convert_module, "detect_frames", lambda *_a, **_k: frames):
        harness.click(showing(convert, "list-item", "Detect frames"))
    harness.wait_idle()

    # Preview window: an exposure row appears once a box exists.
    preview = PreviewWindow(settings=Settings(path=tmp / "preview.json"))
    test_case.addCleanup(preview.destroy)
    harness.click(showing(preview, "button", "+ Add Exposure"))
    harness.wait_idle()
    return preview
