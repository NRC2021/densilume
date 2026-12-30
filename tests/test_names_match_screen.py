"""Every control's hidden name begins with the words it shows (issue #384).

River decided on 2026-12-24 that a control's accessible name (what a
screen reader announces, and what the GUI tests find it by) uses exactly
the words and capitals shown on screen. A name may add context after
those words (``Reset`` named "Reset levels"), but it never says
something else. Icon-only controls show no words and keep a
descriptive name.

``NamesMatchScreenTests`` builds the real main window and the Preview
window, opens the parts that are only built on first use, walks every
widget in both, and fails with a list of every control whose name does
not begin with its words. It also checks that the Preview window's
``Sensitivity: N`` button, whose words change with its slider, keeps a
name that begins with them. ``StartScanNameTests`` finds ``Start Scan``
by the name "Start Scan".

**Which widgets count.** ``gui_harness.shown_text`` decides: a button
(plain, toggle, link), check box, menu button, split button, expander,
``Adw`` preferences row or list-box row shows words when it has a label
or title of its own, or a label drawn inside it (the sidebar rows hold
an icon and a label). A ``Gtk.Label`` is text, not a control; sliders,
number fields, dropdowns, switches and entries show a value, not words;
an icon-only button shows none. A label that sits beside a control in a
widget of its own (``Channel`` before the curve channel dropdown) is not
that control's words: GTK keeps no link between the two that a test can
read, so those names are left to #276. A control that has no recorded
name is named from its own words by GTK and by the harness, so it
always matches.

**What the walk covers.** Every pane of the main window, including what
is built but hidden (the other panes, the Queue modes, Expert-only rows
and popovers); the Preview window; and the widgets built on first use
that the test reaches through public calls: the Edit pane's Guide and
Densitometer (a file is opened), the Convert pane's detected-frame rows
(detection is stubbed) and a Preview window exposure row (``+ Add
Exposure`` is clicked). Not covered: dialogs and windows built only
when they open (file choosers, message dialogs, the Test Scan result,
the layout and preset name dialogs) and menu items GTK builds from a
menu model.

GUI tests (skipped without a display). No window is ever presented.
Adapter discovery, the startup probes and frame detection are stubbed,
``subprocess`` is blocked and ``HOME`` and the XDG folders point at a
scratch folder, so no scanner, installed converter or real settings
file is touched.

Issue: https://github.com/NRC2021/densilume/issues/384

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_names_match_screen -v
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

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: The converters every window in these tests "finds".
_ADAPTER_NAMES = ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")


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
    raise OSError("tests/test_names_match_screen.py: subprocess is blocked")


class _WindowCase(unittest.TestCase):
    """Builds the real main window: stubbed probes, scratch HOME and settings."""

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
            tempfile.mkdtemp(prefix="pn-names-match-screen-", dir=_SCRATCH_BASE)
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

        from studio.settings import Settings
        from studio.ui.window import StudioWindow
        from tests.startup_support import stub_startup_probes, wait_for_startup

        self.Settings = Settings
        stub_startup_probes(self)
        self.window = StudioWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(self.window.destroy)
        self.assertTrue(wait_for_startup(self.window), "startup never finished")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class NamesMatchScreenTests(_WindowCase):
    """Acceptance box 1: on every pane and in the Preview window."""

    def write_tiff(self, name):
        path = self.tmp / name
        Image.new("RGB", (96, 64), (150, 110, 80)).save(path, dpi=(300, 300))
        return path

    def showing(self, root, role, text):
        """The one reachable control with ``role`` that shows ``text``.

        Found by its words, not its name, so building the windows never
        depends on the names this test checks.
        """
        matches = [
            widget
            for widget in harness.find_all(root, role, reachable=True)
            if harness.shown_text(widget) == text
        ]
        self.assertEqual(len(matches), 1, f"{len(matches)} {role} showing {text!r}")
        return matches[0]

    def show_pane(self, page_class):
        from studio.ui.window import PAGES

        page = harness.find_instance(self.window, page_class)
        ids = [page_id for page_id, _title, _icon in PAGES]
        for position, page_id in enumerate(ids, start=1):
            self.window.activate_action(f"win.page-{position}", None)
            harness.wait_idle()
            if harness.is_reachable(page):
                return page
        self.fail(f"no page action shows {page_class.__name__}")

    def build_on_first_use(self):
        """Open the widgets that only exist once a person has used them."""
        from studio.ui.convert_page import ConvertPage
        import studio.ui.convert_page as convert_module

        # Edit pane: the Guide and the Densitometer are built when the
        # first file opens.
        self.assertEqual(self.window.open_in_edit([str(self.write_tiff("edit.tif"))]), 1)
        self.assertTrue(
            harness.wait_until(
                lambda: any(
                    harness.shown_text(widget) == "Guide"
                    for widget in harness.find_all(self.window, "toggle-button")
                ),
                timeout=20,
            ),
            "the Edit pane never built its Guide",
        )
        harness.wait_idle()

        # Convert pane: the detected-frame rows and Convert Selected
        # Frames appear after detection (stubbed: two frames).
        convert = self.show_pane(ConvertPage)
        self.window.on_scan_complete(str(self.write_tiff("strip.tif")))
        frames = {
            "frames": [
                {"x0": 0, "y0": 0, "x1": 40, "y1": 64},
                {"x0": 48, "y0": 0, "x1": 96, "y1": 64},
            ],
            "axis": "horizontal",
        }
        with mock.patch.object(convert_module, "detect_frames", lambda *_a, **_k: frames):
            harness.click(self.showing(convert, "list-item", "Detect frames"))
        harness.wait_idle()

        # Preview window: an exposure row appears once a box exists.
        from studio.ui.preview_window import PreviewWindow

        preview = PreviewWindow(settings=self.Settings(path=self.tmp / "preview.json"))
        self.addCleanup(preview.destroy)
        harness.click(self.showing(preview, "button", "+ Add Exposure"))
        harness.wait_idle()
        return preview

    def where(self, widget):
        """The pane or window ``widget`` belongs to, for the failure list."""
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.compare_page import ComparePage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage
        from studio.ui.preview_window import PreviewWindow
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage

        for cls in (
            ScanPage, LibraryPage, ConvertPage, ComparePage, ExportPage,
            QueuePage, CalibrationPage, EditPage, PreviewWindow,
        ):
            if harness.owner(widget, cls) is not None:
                return cls.__name__
        return type(widget.get_root()).__name__

    def test_every_control_that_shows_words_has_a_name_that_begins_with_them(self):
        preview = self.build_on_first_use()

        checked = {}
        offenders = []
        for root in (self.window, preview):
            for widget in harness.walk(root):
                words = harness.shown_text(widget)
                name = harness.accessible_name(widget)
                if words is None or name is None:
                    continue  # no words to match, or named from them by GTK
                where = self.where(widget)
                checked.setdefault(where, []).append(words)
                if not name.startswith(words):
                    offenders.append(
                        f"{where}: {type(widget).__name__} shows {words!r}, named {name!r}"
                    )

        # The walk reached every pane, the Preview window and the widgets
        # built on first use, so an empty list means something.
        for where in (
            "ScanPage", "LibraryPage", "ConvertPage", "ComparePage", "ExportPage",
            "QueuePage", "CalibrationPage", "EditPage", "PreviewWindow",
        ):
            self.assertIn(where, checked, f"the walk checked nothing on {where}")
        for where, words in (
            ("EditPage", "Guide"),
            ("ConvertPage", "Convert Selected Frames"),
            ("ConvertPage", "Frame 1"),
        ):
            self.assertIn(words, checked[where], f"the walk never reached {words!r}")
        self.assertTrue(
            any(words.startswith("Exposure 1 — ") for words in checked["PreviewWindow"]),
            "the walk never reached the Preview window's exposure row",
        )

        if offenders:
            self.fail(
                f"{len(offenders)} controls have a hidden name that does not begin "
                "with the words they show:\n" + "\n".join(offenders)
            )

    def test_a_name_follows_words_that_change(self):
        """The Preview window's ``Sensitivity: N`` button shows its slider's value."""
        from studio.ui.preview_window import PreviewWindow

        preview = PreviewWindow(settings=self.Settings(path=self.tmp / "preview.json"))
        self.addCleanup(preview.destroy)
        button = self.showing(preview, "button", "Sensitivity: 50")
        self.assertTrue(
            harness.accessible_name(button).startswith("Sensitivity: 50"),
            harness.accessible_name(button),
        )

        # The slider lives in the button's closed popover.
        scale = harness.find(preview, "generic", "Sensitivity value", reachable=False)
        scale.set_value(80)
        self.assertEqual(harness.shown_text(button), "Sensitivity: 80")
        self.assertTrue(
            harness.accessible_name(button).startswith("Sensitivity: 80"),
            harness.accessible_name(button),
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class StartScanNameTests(_WindowCase):
    """Acceptance box 2: ``Start Scan`` is found by the name "Start Scan"."""

    def test_start_scan_is_found_by_the_words_it_shows(self):
        try:
            button = harness.find(self.window, self.Gtk.AccessibleRole.BUTTON, "Start Scan")
        except LookupError as exc:
            self.fail(str(exc))
        self.assertEqual(button.get_label(), "Start Scan")
        self.assertEqual(harness.accessible_name(button), "Start Scan")


if __name__ == "__main__":
    unittest.main()
