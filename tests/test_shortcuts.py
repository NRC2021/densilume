"""Issue #8 — keyboard shortcuts and accessibility.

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
   testable core and are activated directly. Adapter discovery is
   stubbed with fakes, so no real converter tool and no scanner is
   ever touched.

Issue: https://github.com/NRC2021/densilume/issues/8

Run from the repo root:

    python3 -m unittest discover -s tests -v

or with the pre-existing venv's pytest:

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
    construction never touches a real converter tool, and the scan
    probe is idle-queued and never runs.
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
        from studio.ui.window import PAGES, SHORTCUT_HELP_TEXT, StudioWindow

        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self.PAGES = PAGES
        self.SHORTCUT_HELP_TEXT = SHORTCUT_HELP_TEXT
        self._windows = []

    def tearDown(self):
        for window in self._windows:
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
        self._windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def test_page_actions_switch_panes(self):
        """Ctrl+1..8 — each numbered action selects its sidebar pane.

        Numbering is 1-based over the PAGES order (scan, library,
        convert, compare, export, queue, calibration, edit), so page-3
        is the Convert pane, page-4 the Compare pane and page-8 the
        Edit pane.
        """
        window = self.make_window()
        for position, (page_id, _title, _icon) in enumerate(self.PAGES, start=1):
            window.activate_action(f"win.page-{position}", None)
            self.assertEqual(
                window._stack.get_visible_child_name(),
                page_id,
                f"win.page-{position} must switch the stack to {page_id}",
            )
            self.assertIs(
                window._list_box.get_selected_row(),
                window._nav_rows[page_id],
                f"win.page-{position} must select the {page_id} sidebar row",
            )

    def test_open_file_action_feeds_the_convert_pane(self):
        """Ctrl+O — nav switches to Convert and opens its file chooser."""
        window = self.make_window()
        convert = window._pages["convert"]
        with mock.patch.object(convert, "_on_choose_input") as choose:
            window.activate_action("win.open-file", None)
        choose.assert_called_once_with(None)
        self.assertEqual(window._stack.get_visible_child_name(), "convert")

    def test_scan_action_respects_the_readiness_gate(self):
        """Ctrl+S — starts a scan only while the scan button is enabled."""
        window = self.make_window()
        scan = window._pages["scan"]
        with mock.patch.object(scan, "_on_scan") as do_scan:
            scan._scan_button.set_sensitive(True)
            window.activate_action("win.scan", None)
            self.assertEqual(do_scan.call_count, 1)
            self.assertEqual(window._stack.get_visible_child_name(), "scan")

            # No scanner → button insensitive → Ctrl+S must not scan.
            scan._scan_button.set_sensitive(False)
            window.activate_action("win.scan", None)
            self.assertEqual(do_scan.call_count, 1, "gate was bypassed")

    def test_preview_action_respects_the_readiness_gate(self):
        """Ctrl+P — previews only while the preview button is enabled."""
        window = self.make_window()
        scan = window._pages["scan"]
        with mock.patch.object(scan, "_on_preview") as do_preview:
            scan._preview_button.set_sensitive(True)
            window.activate_action("win.preview", None)
            self.assertEqual(do_preview.call_count, 1)
            self.assertEqual(window._stack.get_visible_child_name(), "scan")

            # No scanner → button insensitive → Ctrl+P must not preview.
            scan._preview_button.set_sensitive(False)
            window.activate_action("win.preview", None)
            self.assertEqual(do_preview.call_count, 1, "gate was bypassed")

    def test_export_action_respects_the_readiness_gate(self):
        """Ctrl+E — exports only while the export button is enabled."""
        window = self.make_window()
        export = window._pages["export"]
        with mock.patch.object(export, "_on_export") as do_export:
            export._export_button.set_sensitive(True)
            window.activate_action("win.export", None)
            self.assertEqual(do_export.call_count, 1)
            self.assertEqual(window._stack.get_visible_child_name(), "export")

            # Nothing to export → button insensitive → no export.
            export._export_button.set_sensitive(False)
            window.activate_action("win.export", None)
            self.assertEqual(do_export.call_count, 1, "gate was bypassed")

    def test_cancel_action_requests_stop(self):
        """Escape — sets the stop flags on Convert and Queue; no-op-safe."""
        window = self.make_window()
        convert = window._pages["convert"]
        queue = window._pages["queue"]

        window.activate_action("win.cancel", None)
        self.assertTrue(convert._stop_requested)
        self.assertTrue(queue._stop_requested)
        self.assertFalse(convert._progress_bar.get_visible())
        self.assertFalse(queue._progress_bar.get_visible())

        # A fresh batch start clears the flags; Escape arms them again.
        convert._stop_requested = False
        queue._stop_requested = False
        window.activate_action("win.cancel", None)
        self.assertTrue(convert._stop_requested)
        self.assertTrue(queue._stop_requested)

    def test_undo_redo_reach_only_the_edit_pane(self):
        """Ctrl+Z / Ctrl+Shift+Z call the Edit page only while it is visible."""
        window = self.make_window()
        edit = window._pages["edit"]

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
        """F1 — shows a modal MessageDialog with the help text."""
        window = self.make_window()
        with mock.patch("studio.ui.window.Adw.MessageDialog") as dialog_cls:
            window.activate_action("win.help", None)
        dialog_cls.assert_called_once_with(
            heading="Keyboard Shortcuts", body=self.SHORTCUT_HELP_TEXT
        )
        dialog_cls.return_value.present.assert_called_once()

    def test_primary_controls_have_tooltips(self):
        """Acceptance: tooltips display on hover for interactive elements."""
        window = self.make_window()
        for page_id, row in window._nav_rows.items():
            tooltip = row.get_tooltip_text()
            self.assertTrue(
                tooltip and tooltip.startswith("Switch to "),
                f"nav row {page_id} tooltip: {tooltip!r}",
            )
            self.assertIn("Ctrl+", tooltip)

        scan = window._pages["scan"]
        self.assertIn("Ctrl+S", scan._scan_button.get_tooltip_text())
        self.assertTrue(scan._refresh_button.get_tooltip_text())
        self.assertTrue(scan._res_row.get_tooltip_text())
        self.assertTrue(scan._source_row.get_tooltip_text())
        self.assertTrue(scan._output_row.get_tooltip_text())

        convert = window._pages["convert"]
        self.assertTrue(convert._convert_button.get_tooltip_text())
        self.assertTrue(convert._input_row.get_tooltip_text())
        self.assertTrue(convert._input_clear.get_tooltip_text())

        export = window._pages["export"]
        self.assertIn("Ctrl+E", export._export_button.get_tooltip_text())
        self.assertTrue(export._output_row.get_tooltip_text())
        self.assertTrue(export._contact_sheet_check.get_tooltip_text())
        self.assertTrue(export._quality_spin.get_tooltip_text())
        self.assertTrue(export._profile_row.get_tooltip_text())
        self.assertTrue(export._custom_row.get_tooltip_text())

        queue = window._pages["queue"]
        self.assertTrue(queue._run_button.get_tooltip_text())

    def test_focus_traversal_left_intact(self):
        """Sidebar rows stay focusable; nothing sets can_focus=False."""
        window = self.make_window()
        for page_id, row in window._nav_rows.items():
            self.assertTrue(row.get_focusable(), f"nav row {page_id} must stay focusable")


if __name__ == "__main__":
    unittest.main()
