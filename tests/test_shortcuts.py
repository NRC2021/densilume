"""Issue #8 — keyboard shortcuts and accessibility (on the GUI harness, #254).

Two layers (mirrors tests/test_settings.py):

1. ``ShortcutHelpTextTests`` — headless checks of the advertised
   shortcuts: the F1 help text mentions every key, and the
   accelerator table binds each key at most once, so shortcuts
   cannot conflict. These import the window module but never create
   widgets, so they run without a display. (They still need
   PyGObject to import the module at all and skip where it is
   missing, e.g. under the filmscan venv.)

2. ``ShortcutGuiWiringTests`` — automates the issue's acceptance
   criteria against the real widget tree. The window is built
   WITHOUT an application (as in test_settings), so accelerators are
   not installed; the window-scoped actions underneath are the
   testable core and are activated directly. Controls are found the
   way a person and a screen reader find them, by role and accessible
   name through ``tests/gui_harness.py`` (issue #254), not through the
   pages' private attributes. Adapter discovery is stubbed with fakes,
   so no real converter tool and no scanner is ever touched; a scan
   or preview shortcut is proven to reach its handler by holding the
   app's scanner lock, so the handler stops before any scan.

Issue: https://github.com/NRC2021/densilume/issues/8
Issue: https://github.com/NRC2021/densilume/issues/254

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_shortcuts -v

or with the pre-existing venv's pytest (the GUI tests skip there):

    /home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-shortcut-tests-", dir=_SCRATCH_BASE)).resolve()


class ShortcutHelpTextTests(unittest.TestCase):
    """The advertised shortcuts — no display, no widget construction."""

    def _shortcut_data(self):
        try:
            from studio.ui.window import SHORTCUT_ACCELS, SHORTCUT_HELP_TEXT
        except Exception as exc:  # PyGObject missing (e.g. filmscan venv)
            raise unittest.SkipTest(f"window module unavailable: {exc}")
        return SHORTCUT_ACCELS, SHORTCUT_HELP_TEXT

    def test_help_text_mentions_every_shortcut(self):
        """SHORTCUT_HELP_TEXT advertises all of the issue's keys."""
        _accels, help_text = self._shortcut_data()
        for fragment in (
            "Ctrl+O", "Ctrl+S", "Ctrl+P", "Ctrl+E", "Ctrl+1", "Ctrl+7",
            "Ctrl+8", "Ctrl+Z", "Ctrl+Shift+Z", "Escape", "F1",
        ):
            self.assertIn(fragment, help_text, f"help text missing {fragment}")

    def test_help_text_is_honest_about_cancel(self):
        """Escape cannot kill an in-flight subprocess — say so."""
        _accels, help_text = self._shortcut_data()
        self.assertIn("stops before the next conversion", help_text)
        self.assertIn("finishes", help_text)

    def test_accelerators_do_not_conflict(self):
        """No two actions may share a key (issue acceptance)."""
        accels, _help_text = self._shortcut_data()
        tokens = [token for bindings in accels.values() for token in bindings]
        self.assertEqual(
            len(tokens), len(set(tokens)), "two actions bind the same key"
        )
        # Ctrl+O/S/E/P + eight panes + Escape + F1 + undo/redo
        self.assertEqual(len(tokens), 4 + 8 + 2 + 2)




class ShortcutGuiWiringTests(unittest.TestCase):
    """Shortcut actions, automated end to end (skips without a display).

    The window is built without an application (as in test_settings),
    so accelerators are not installed; the actions underneath are
    activated directly instead. Adapter lists are stubbed so window
    construction never touches a real converter tool, and the startup
    probes are stubbed. Controls are found by role and accessible name
    (``tests/gui_harness.py``); a pane is reached by its public class.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.path = self.tmp / "settings.json"
        # Stub adapter discovery on both pages: five fakes, all "available".
        fake_adapters = lambda: [
            SimpleNamespace(
                name=name,
                description=f"stub {name}",
                is_available=lambda: True,
            )
            for name in ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")
        ]
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)

        from studio.settings import Settings
        from studio.ui.calibration_page import CalibrationPage
        from studio.ui.compare_page import ComparePage
        from studio.ui.convert_page import ConvertPage
        from studio.ui.edit_page import EditPage
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_page import ScanPage
        from studio.ui.window import PAGES, SHORTCUT_HELP_TEXT, StudioWindow

        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self.PAGES = PAGES
        self.SHORTCUT_HELP_TEXT = SHORTCUT_HELP_TEXT
        #: Each pane's public class, by its id in PAGES.
        self.page_classes = {
            "scan": ScanPage,
            "library": LibraryPage,
            "convert": ConvertPage,
            "compare": ComparePage,
            "export": ExportPage,
            "queue": QueuePage,
            "calibration": CalibrationPage,
            "edit": EditPage,
        }
        self.windows = []

    def tearDown(self):
        for window in self.windows:
            window.destroy()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self, settings=None):
        """Build the full 8-page window against a settings instance.

        No application is attached: accelerators are not installed,
        and the window-scoped actions are activated directly instead.
        """
        settings = settings if settings is not None else self.Settings(path=self.path)
        # Issue #176: stub the startup probes, then let the loading
        # overlay close before the panes and shortcuts are used.
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        window = self.StudioWindow(settings=settings)
        self.windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def page(self, window, page_id):
        """The pane ``page_id`` (an id in PAGES), found by its class."""
        return harness.find_instance(window, self.page_classes[page_id])

    def nav_row(self, window, title):
        """The sidebar row a screen reader calls "<title> pane" (issue #384)."""
        return harness.find(window, "list-item", f"{title} pane")

    def show_pane(self, window, page_id):
        """Switch panes with the pane's Ctrl+<n> action, as a person would."""
        position = [pid for pid, _title, _icon in self.PAGES].index(page_id) + 1
        window.activate_action(f"win.page-{position}", None)
        harness.wait_idle()
        return self.page(window, page_id)

    def hold_scanner(self):
        """Hold the app's one-scanner lock until the test ends.

        A scan or preview that reaches its handler then stops at once
        with ``jobs.SCANNER_BUSY_ERROR`` on the Scan pane's status line,
        which proves the handler ran without scanning anything.
        """
        from studio import jobs

        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False), "scanner lock already held")
        self.addCleanup(jobs.SCANNER_LOCK.release)
        return jobs.SCANNER_BUSY_ERROR

    def test_page_actions_switch_panes(self):
        """Ctrl+1..8 — each numbered action selects its sidebar pane.

        Numbering is 1-based over the PAGES order (scan, library,
        convert, compare, export, queue, calibration, edit), so page-3
        is the Convert pane, page-4 the Compare pane and page-8 the
        Edit pane. After each action the pane's sidebar row is the
        selected one and its pane is the only one reachable.
        """
        window = self.make_window()
        for position, (page_id, title, _icon) in enumerate(self.PAGES, start=1):
            window.activate_action(f"win.page-{position}", None)
            harness.wait_idle()
            self.assertTrue(
                self.nav_row(window, title).is_selected(),
                f"win.page-{position} must select the {page_id} sidebar row",
            )
            reachable = [
                other
                for other in self.page_classes
                if harness.is_reachable(self.page(window, other))
            ]
            self.assertEqual(
                reachable, [page_id], f"win.page-{position} must show the {page_id} pane only"
            )

    def test_open_file_action_feeds_the_convert_pane(self):
        """Ctrl+O — nav switches to Convert and opens its file chooser."""
        window = self.make_window()
        # A stand-in Gtk.FileDialog (issue #255): no real chooser opens.
        with file_dialog_support.fake_file_dialogs() as dialogs:
            window.activate_action("win.open-file", None)
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(dialogs.last.title, "Choose a scan TIFF")
        self.assertEqual(dialogs.last.method, "open")
        self.assertIs(dialogs.last.parent, window)
        self.assertTrue(self.nav_row(window, "Convert").is_selected())
        self.assertTrue(harness.is_reachable(self.page(window, "convert")))

    def test_scan_action_respects_the_readiness_gate(self):
        """Ctrl+S — starts a scan only while the Start Scan button is enabled."""
        window = self.make_window()
        scan = self.page(window, "scan")
        button = harness.find(scan, "button", "Start Scan")

        # No scanner → button insensitive → Ctrl+S must not scan, and says why.
        self.assertFalse(button.get_sensitive())
        window.activate_action("win.scan", None)
        harness.wait_idle()
        self.assertTrue(
            harness.shows_text(window, "The scanner isn't ready yet — check the Scan pane"),
            "a blocked Ctrl+S must explain itself",
        )

        # Ready → Ctrl+S reaches the scan handler, which finds the
        # scanner held and stops before scanning.
        busy = self.hold_scanner()
        self.assertFalse(harness.shows_text(scan, busy))
        button.set_sensitive(True)
        window.activate_action("win.scan", None)
        harness.wait_idle()
        self.assertTrue(harness.shows_text(scan, busy), "Ctrl+S never reached the scan handler")
        self.assertTrue(self.nav_row(window, "Scan").is_selected())

    def test_preview_action_respects_the_readiness_gate(self):
        """Ctrl+P — previews only while the Preview button is enabled."""
        from studio.ui.preview_window import PreviewWindow

        window = self.make_window()
        self.addCleanup(lambda: [w.destroy() for w in harness.toplevels(PreviewWindow)])
        scan = self.page(window, "scan")
        button = harness.find(scan, "button", "Preview the scan")

        # No scanner → button insensitive → Ctrl+P must not preview.
        self.assertFalse(button.get_sensitive())
        window.activate_action("win.preview", None)
        harness.wait_idle()
        self.assertTrue(
            harness.shows_text(window, "Preview needs a ready scanner — check the Scan pane"),
            "a blocked Ctrl+P must explain itself",
        )
        self.assertEqual(harness.toplevels(PreviewWindow), [], "gate was bypassed")

        # Ready → Ctrl+P reaches the preview handler, which finds the
        # scanner held and stops before scanning.
        busy = self.hold_scanner()
        button.set_sensitive(True)
        window.activate_action("win.preview", None)
        harness.wait_idle()
        self.assertTrue(harness.shows_text(scan, busy), "Ctrl+P never reached the preview handler")
        self.assertTrue(self.nav_row(window, "Scan").is_selected())

    def test_export_action_respects_the_readiness_gate(self):
        """Ctrl+E — exports only while the Export Archive button is enabled."""
        window = self.make_window()
        export = self.page(window, "export")
        button = harness.find(export, "button", "Export Archive", reachable=None)
        # Not moved (#254): with nothing converted, only the export
        # handler itself shows that Ctrl+E reached it, so it is patched.
        with mock.patch.object(export, "_on_export") as do_export:
            # Nothing to export → button insensitive → no export, and says why.
            self.assertFalse(button.get_sensitive())
            window.activate_action("win.export", None)
            harness.wait_idle()
            self.assertEqual(do_export.call_count, 0, "gate was bypassed")
            self.assertTrue(
                harness.shows_text(window, "Nothing to export yet — convert a scan first"),
                "a blocked Ctrl+E must explain itself",
            )

            button.set_sensitive(True)
            window.activate_action("win.export", None)
            self.assertEqual(do_export.call_count, 1)
        self.assertTrue(self.nav_row(window, "Export").is_selected())
        self.assertTrue(harness.is_reachable(export))

    def test_cancel_action_requests_stop(self):
        """Escape — asks Convert and Queue to stop; no-op-safe, repeatable."""
        window = self.make_window()
        convert = self.page(window, "convert")
        queue = self.page(window, "queue")
        with mock.patch.object(
            convert, "request_stop", wraps=convert.request_stop
        ) as convert_stop, mock.patch.object(
            queue, "request_stop", wraps=queue.request_stop
        ) as queue_stop:
            window.activate_action("win.cancel", None)
            self.assertEqual(convert_stop.call_count, 1)
            self.assertEqual(queue_stop.call_count, 1)
            # Escape again: each pane is asked again.
            window.activate_action("win.cancel", None)
            self.assertEqual(convert_stop.call_count, 2)
            self.assertEqual(queue_stop.call_count, 2)
        for pane in (convert, queue):
            bars = harness.find_all(pane, "progress-bar")
            self.assertTrue(bars, f"{type(pane).__name__} has no progress bar")
            for bar in bars:
                self.assertFalse(bar.get_visible(), "a progress bar stayed up after Escape")

    def test_undo_redo_reach_only_the_edit_pane(self):
        """Ctrl+Z / Ctrl+Shift+Z call the Edit page only while it is visible."""
        window = self.make_window()
        edit = self.page(window, "edit")

        window.activate_action("win.page-8", None)  # the Edit pane
        with mock.patch.object(edit, "undo") as undo, mock.patch.object(
            edit, "redo"
        ) as redo:
            window.activate_action("win.undo", None)
            window.activate_action("win.redo", None)
        self.assertEqual(undo.call_count, 1, "Ctrl+Z must reach the Edit page")
        self.assertEqual(redo.call_count, 1, "Ctrl+Shift+Z must reach the Edit page")

        window.activate_action("win.page-1", None)  # another pane
        with mock.patch.object(edit, "undo") as undo, mock.patch.object(
            edit, "redo"
        ) as redo:
            window.activate_action("win.undo", None)
            window.activate_action("win.redo", None)
        self.assertEqual(undo.call_count, 0, "Ctrl+Z fired outside the Edit pane")
        self.assertEqual(redo.call_count, 0, "Ctrl+Shift+Z fired outside the Edit pane")

    def test_help_action_presents_the_shortcut_dialog(self):
        """F1 — shows a dialog with the help text, closed by Close (#255)."""
        window = self.make_window()
        self.assertIsNone(harness.visible_dialog(window))
        window.activate_action("win.help", None)
        dialog = harness.visible_dialog(window)
        self.assertIsInstance(dialog, self.Adw.AlertDialog)
        self.assertEqual(dialog.get_heading(), "Keyboard Shortcuts")
        self.assertEqual(dialog.get_body(), self.SHORTCUT_HELP_TEXT)
        self.assertFalse(dialog.get_body_use_markup())
        harness.respond(dialog, "Close")
        self.assertIsNone(harness.visible_dialog(window))

    def test_primary_controls_have_tooltips(self):
        """Acceptance: tooltips display on hover for interactive elements.

        Each control is found on its own pane by role and accessible
        name, as a screen reader announces it.
        """
        window = self.make_window()
        for _page_id, title, _icon in self.PAGES:
            tooltip = self.nav_row(window, title).get_tooltip_text()
            self.assertTrue(
                tooltip and tooltip.startswith("Switch to "),
                f"nav row {title} tooltip: {tooltip!r}",
            )
            self.assertIn("Ctrl+", tooltip)

        expected = {
            "scan": [
                ("button", "Start Scan", "Ctrl+S"),
                ("button", "Refresh", None),
                ("list-item", "Resolution", None),
                ("list-item", "Source", None),
                ("list-item", "Save to…", None),
            ],
            "convert": [
                ("button", "Convert", None),
                ("list-item", "No file selected", None),
                ("button", "Clear", None),
            ],
            "export": [
                ("button", "Export Archive", "Ctrl+E"),
                ("list-item", "Choose destination…", None),
                ("checkbox", "Generate contact sheet", None),
                ("spin-button", "JPEG quality for the contact sheet", None),
                ("list-item", "Embedded profile (ICC)", None),
                ("list-item", "Custom profile file", None),
            ],
            "queue": [("button", "Run Queue", None)],
        }
        for page_id, controls in expected.items():
            pane = self.show_pane(window, page_id)
            for role, name, shortcut in controls:
                with self.subTest(pane=page_id, control=name):
                    tooltip = harness.find(pane, role, name).get_tooltip_text()
                    self.assertTrue(tooltip, f"{name} on {page_id} has no tooltip")
                    if shortcut:
                        self.assertIn(shortcut, tooltip)

    def test_focus_traversal_left_intact(self):
        """Sidebar rows stay focusable; nothing sets can_focus=False."""
        window = self.make_window()
        rows = [self.nav_row(window, title) for _page_id, title, _icon in self.PAGES]
        self.assertEqual(len(rows), 8)
        for (page_id, _title, _icon), row in zip(self.PAGES, rows):
            self.assertTrue(row.get_focusable(), f"nav row {page_id} must stay focusable")


if __name__ == "__main__":
    unittest.main()
