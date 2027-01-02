"""Issue #8 — keyboard shortcuts and accessibility (on the GUI harness, #254).

Two layers (mirrors tests/test_settings.py):

1. ``ShortcutTableTests`` (issue #257) checks the one table of D10
   keys in ``studio/ui/shell/shortcuts.py``, which the window binds
   and the help lists: no key twice in one window, Ctrl+5 to Ctrl+8
   free, ``Ctrl+,`` kept for Preferences, a help line for every key,
   none naming a removed pane, and honest undo and Escape lines. It
   needs no GTK at all. (It replaces ``ShortcutHelpTextTests``, which
   checked the window's own table of the sidebar's eight keys.)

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
Issue: https://github.com/NRC2021/densilume/issues/257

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
from tests import window_support  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-shortcut-tests-", dir=_SCRATCH_BASE)).resolve()


class ShortcutTableTests(unittest.TestCase):
    """The D10 shortcut table (issue #257): no display and no GTK needed."""

    @classmethod
    def setUpClass(cls):
        from studio.ui.shell import shortcuts

        cls.table = shortcuts

    def keys_by_window(self):
        by_window = {}
        for shortcut in self.table.SHORTCUTS:
            for key in shortcut.keys:
                by_window.setdefault(shortcut.window, []).append(self.table.normalise(key))
        return by_window

    def test_no_key_is_bound_twice_in_one_window(self):
        for window, keys in self.keys_by_window().items():
            with self.subTest(window=window):
                doubled = sorted({str(key) for key in keys if keys.count(key) > 1})
                self.assertEqual(doubled, [], f"keys bound twice in the {window} window")

    def test_the_main_window_binds_the_d10_keys(self):
        accels = self.table.accels_for_actions()
        self.assertEqual(
            accels,
            {
                "win.workspace-1": ["<primary>1"],
                "win.workspace-2": ["<primary>2"],
                "win.workspace-3": ["<primary>3"],
                "win.workspace-4": ["<primary>4"],
                "win.jobs": ["<primary>j"],
                "win.open-file": ["<primary>o"],
                "win.scan": ["<primary>s"],
                "win.preview": ["<primary>p"],
                "win.export": ["<primary>e"],
                "win.cancel": ["Escape"],
                "win.undo": ["<primary>z"],
                "win.redo": ["<primary><shift>z"],
                "win.help": ["F1", "<primary>question"],
                "win.close": ["<primary>w"],
                "app.quit": ["<primary>q"],
            },
        )
        # 4 workspaces + Jobs + Ctrl+O/S/P/E + Escape + undo/redo + F1/Ctrl+? + Ctrl+W + Ctrl+Q
        self.assertEqual(sum(len(keys) for keys in accels.values()), 4 + 1 + 4 + 1 + 2 + 2 + 1 + 1)

    def test_ctrl_5_to_ctrl_8_are_free(self):
        bound = {self.table.normalise(key) for keys in self.table.accels_for_actions().values() for key in keys}
        for position in range(5, 9):
            self.assertNotIn(self.table.normalise(f"<primary>{position}"), bound)

    def test_ctrl_comma_is_kept_for_preferences_neither_bound_nor_listed(self):
        every_key = {self.table.normalise(key) for s in self.table.SHORTCUTS for key in s.keys}
        for key in self.table.RESERVED:
            self.assertNotIn(self.table.normalise(key), every_key)
        self.assertNotIn("Ctrl+,", self.table.help_text())

    def test_every_entry_has_a_help_line_and_a_key_label(self):
        for shortcut in self.table.SHORTCUTS:
            with self.subTest(action=shortcut.action, label=shortcut.label):
                self.assertTrue(shortcut.help.strip())
                self.assertTrue(shortcut.label.strip())
                self.assertIn(shortcut.section, self.table.SECTIONS)
        self.assertEqual(self.table.key_label("<primary><shift>z"), "Ctrl+Shift+Z")
        self.assertEqual(self.table.key_label("<primary>question"), "Ctrl+?")
        self.assertIn("F1 or Ctrl+? — Show this shortcut list", self.table.help_lines())

    def test_no_help_line_names_a_removed_pane(self):
        panes = ("Scan", "Library", "Convert", "Compare", "Export", "Queue", "Calibration", "Edit")
        for line in self.table.help_lines():
            for pane in panes:
                self.assertNotIn(f"{pane} pane", line)

    def test_help_lines_stay_honest(self):
        text = self.table.help_text()
        # Undo reaches Capture only with #409 (Luz, 2027-01-01).
        self.assertIn("Ctrl+Z — Undo the last settings change in Develop", text)
        self.assertNotIn("Capture and Develop", text)
        # Escape cannot kill an in-flight subprocess.
        self.assertIn("stops before the next conversion", text)
        self.assertIn("finishes", text)

    def test_the_preview_window_keeps_its_own_close_key(self):
        preview_keys = self.keys_by_window()[self.table.PREVIEW_WINDOW]
        self.assertIn(self.table.normalise(self.table.PREVIEW_CLOSE_KEY), preview_keys)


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
        from studio.ui.shell import registry, shortcuts
        from studio.ui.window import StudioWindow

        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self.registry = registry
        self.shortcuts = shortcuts
        #: Each pane's public class, by its id in the window.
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
        """The pane ``page_id`` (the window's id for it), found by its class."""
        return harness.find_instance(window, self.page_classes[page_id])

    def switcher_button(self, window, title):
        """The header's workspace button a screen reader calls ``title``."""
        return harness.find(window, "toggle-button", title)

    def reachable_panes(self, window):
        """The ids of the panes in view, in the window's order."""
        return [
            page_id
            for page_id in self.page_classes
            if harness.is_reachable(self.page(window, page_id))
        ]

    def show_pane(self, window, page_id):
        """Show the pane ``page_id`` as a person would (issue #257)."""
        return window_support.show_home(window, self.page_classes[page_id])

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

    def test_workspace_actions_show_four_workspaces_in_order(self):
        """Ctrl+1..4 — Capture, Library, Develop and Export, each on its first view.

        After each action the workspace's switcher button is the active
        one and only its first view's pane is in view.
        """
        window = self.make_window()
        expected = [("capture", "scan"), ("library", "library"), ("develop", "edit"), ("export", "export")]
        titles = [spec.title for spec in self.registry.WORKSPACES]
        self.assertEqual(titles, ["Capture", "Library", "Develop", "Export"])
        for position, (workspace_id, pane_id) in enumerate(expected, start=1):
            with self.subTest(workspace=workspace_id):
                window.activate_action(f"win.workspace-{position}", None)
                harness.wait_idle()
                self.assertEqual(window.visible_workspace(), workspace_id)
                self.assertTrue(self.switcher_button(window, titles[position - 1]).get_active())
                others = [t for t in titles if t != titles[position - 1]]
                self.assertFalse(any(self.switcher_button(window, t).get_active() for t in others))
                self.assertEqual(self.reachable_panes(window), [pane_id])
        # Ctrl+5 to Ctrl+8 have no action any more.
        for position in range(5, 9):
            self.assertIsNone(window.lookup_action(f"workspace-{position}"))
            self.assertIsNone(window.lookup_action(f"page-{position}"))

    def test_plain_launch_lands_on_capture(self):
        """A plain launch shows Capture on its Scan view, Jobs closed (D-boot)."""
        window = self.make_window()
        self.assertEqual(window.visible_workspace(), "capture")
        self.assertEqual(window.get_workspace("capture").visible_view(), "scan")
        self.assertTrue(self.switcher_button(window, "Capture").get_active())
        self.assertFalse(window.is_jobs_open())
        self.assertEqual(self.reachable_panes(window), ["scan"])

    def test_jobs_toggles_from_every_workspace(self):
        """Ctrl+J opens Jobs (today's Queue pane) and closes it again, from every workspace."""
        window = self.make_window()
        queue = self.page(window, "queue")
        jobs_button = harness.find(window, "toggle-button", "Jobs")
        for position, spec in enumerate(self.registry.WORKSPACES, start=1):
            with self.subTest(workspace=spec.id):
                window.activate_action(f"win.workspace-{position}", None)
                self.assertFalse(harness.is_reachable(queue))
                window.activate_action("win.jobs", None)
                harness.wait_idle()
                self.assertTrue(window.is_jobs_open())
                self.assertTrue(harness.is_reachable(queue), "Ctrl+J did not show Jobs")
                self.assertTrue(jobs_button.get_active(), "the Jobs button does not show it open")
                window.activate_action("win.jobs", None)
                harness.wait_idle()
                self.assertFalse(window.is_jobs_open())
                self.assertFalse(harness.is_reachable(queue), "Ctrl+J did not hide Jobs")
        # The Jobs button and the drawer's own close button do the same.
        harness.toggle(jobs_button, True)
        self.assertTrue(harness.is_reachable(queue))
        harness.click(harness.find(window, "button", "Close Jobs"))
        self.assertFalse(harness.is_reachable(queue))
        self.assertFalse(jobs_button.get_active())

    def test_switcher_and_view_buttons_show_what_they_name(self):
        """Clicking a workspace button shows it; a view button shows its view (River R2)."""
        window = self.make_window()
        views = {
            "Capture": ("Scan", "Calibration"),
            "Library": ("Browse", "Compare"),
            "Develop": ("Edit", "Convert"),
            "Export": (),
        }
        panes = {
            "Scan": "scan", "Calibration": "calibration", "Browse": "library",
            "Compare": "compare", "Edit": "edit", "Convert": "convert",
        }
        for title, view_titles in views.items():
            with self.subTest(workspace=title):
                harness.toggle(self.switcher_button(window, title), True)
                harness.wait_idle()
                workspace = window.get_workspace(window.visible_workspace())
                self.assertEqual(workspace.title, title)
                for view_title in reversed(view_titles):
                    harness.toggle(harness.find(workspace, "toggle-button", view_title), True)
                    harness.wait_idle()
                    self.assertEqual(self.reachable_panes(window), [panes[view_title]])
        # A workspace keeps the view chosen last while the app runs.
        harness.toggle(self.switcher_button(window, "Develop"), True)
        harness.toggle(harness.find(window.get_workspace("develop"), "toggle-button", "Convert"), True)
        harness.toggle(self.switcher_button(window, "Capture"), True)
        self.assertEqual(self.reachable_panes(window), ["scan"])
        harness.toggle(self.switcher_button(window, "Develop"), True)
        self.assertEqual(self.reachable_panes(window), ["convert"])

    def test_close_action_closes_the_window(self):
        """Ctrl+W is the window's own close now (D10), not Quit."""
        window = self.make_window()
        with mock.patch.object(window, "close") as close:
            window.activate_action("win.close", None)
        self.assertEqual(close.call_count, 1)

    def test_the_preview_window_closes_on_its_own_ctrl_w(self):
        """Ctrl+W hides the Preview window (Luz, 2027-01-01), which keeps its exposures."""
        import studio.ui.preview_window as preview_module
        from studio.ui.preview_window import PreviewWindow

        patcher = mock.patch.object(preview_module, "get_all_adapters", lambda: [])
        patcher.start()
        self.addCleanup(patcher.stop)
        preview = PreviewWindow(
            settings=self.Settings(path=self.tmp / "preview.json"),
            presets_dir=self.tmp / "presets",
        )
        self.windows.append(preview)
        close_key = self.Gtk.ShortcutTrigger.parse_string(self.shortcuts.PREVIEW_CLOSE_KEY)
        found = [
            shortcut
            for controller in preview.observe_controllers()
            if isinstance(controller, self.Gtk.ShortcutController)
            for shortcut in controller
            if shortcut.get_trigger().equal(close_key)
        ]
        self.assertEqual(len(found), 1, "the Preview window does not bind Ctrl+W once")
        preview.set_visible(True)
        self.assertTrue(found[0].get_action().activate(self.Gtk.ShortcutActionFlags(0), preview, None))
        harness.wait_idle()
        self.assertFalse(preview.get_visible(), "Ctrl+W did not close the Preview window")
        self.assertIn(preview, harness.toplevels(PreviewWindow), "closing destroyed it")

    def test_open_file_action_opens_files_in_develop(self):
        """Ctrl+O — Develop's Edit view and its ``Open Files…`` chooser (River R5)."""
        window = self.make_window()
        # A stand-in Gtk.FileDialog (issue #255): no real chooser opens.
        with file_dialog_support.fake_file_dialogs() as dialogs:
            window.activate_action("win.open-file", None)
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(dialogs.last.title, "Open Files…")
        self.assertEqual(dialogs.last.method, "open_multiple")
        self.assertIs(dialogs.last.parent, window)
        self.assertEqual(window.visible_workspace(), "develop")
        self.assertEqual(self.reachable_panes(window), ["edit"])

    def test_only_develop_s_edit_view_names_ctrl_o(self):
        """No tooltip promises Ctrl+O for anything but Develop's Edit view (#257, River R5).

        Ctrl+O used to choose Convert's input; now it opens files in
        Develop › Edit, so a tooltip elsewhere naming it would send a
        person to the wrong chooser.
        """
        window = self.make_window()
        edit = self.page(window, "edit")
        elsewhere = [
            f"{type(widget).__name__} {widget.get_tooltip_text()!r}"
            for widget in harness.walk(window)
            if "Ctrl+O" in (widget.get_tooltip_text() or "")
            and not (widget is edit or widget.is_ancestor(edit))
        ]
        self.assertEqual(elsewhere, [], "a tooltip outside Develop › Edit names Ctrl+O")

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
            harness.shows_text(window, "The scanner isn't ready yet — check Capture"),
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
        self.assertEqual(window.visible_workspace(), "capture")
        self.assertTrue(harness.is_reachable(scan))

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
            harness.shows_text(window, "Preview needs a ready scanner — check Capture"),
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
        self.assertEqual(window.visible_workspace(), "capture")
        self.assertTrue(harness.is_reachable(scan))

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
        self.assertEqual(window.visible_workspace(), "export")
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
        """Ctrl+Z / Ctrl+Shift+Z reach the Edit pane only while Develop shows it."""
        window = self.make_window()
        edit = self.page(window, "edit")

        self.show_pane(window, "edit")  # Develop, on its Edit view
        with mock.patch.object(edit, "undo") as undo, mock.patch.object(
            edit, "redo"
        ) as redo:
            window.activate_action("win.undo", None)
            window.activate_action("win.redo", None)
        self.assertEqual(undo.call_count, 1, "Ctrl+Z must reach the Edit page")
        self.assertEqual(redo.call_count, 1, "Ctrl+Shift+Z must reach the Edit page")

        for elsewhere in ("scan", "convert"):  # Capture; Develop on its Convert view
            self.show_pane(window, elsewhere)
            with mock.patch.object(edit, "undo") as undo, mock.patch.object(
                edit, "redo"
            ) as redo:
                window.activate_action("win.undo", None)
                window.activate_action("win.redo", None)
            self.assertEqual(undo.call_count, 0, f"Ctrl+Z fired on {elsewhere}")
            self.assertEqual(redo.call_count, 0, f"Ctrl+Shift+Z fired on {elsewhere}")

    def test_help_action_presents_the_shortcuts_dialog(self):
        """F1 or Ctrl+? — the shortcuts dialog inside the window, every entry shown."""
        from studio.ui.shell import shortcuts_dialog

        if not shortcuts_dialog.available():
            self.skipTest("libadwaita before 1.8 has no Adw.ShortcutsDialog")
        window = self.make_window()
        self.assertIsNone(harness.visible_dialog(window))
        window.activate_action("win.help", None)
        dialog = harness.visible_dialog(window)
        self.assertIsInstance(dialog, self.Adw.ShortcutsDialog)
        shown = {w.get_text() for w in harness.walk(dialog) if isinstance(w, self.Gtk.Label)}
        for entry in self.shortcuts.listed():
            self.assertIn(entry.help, shown)
        for section in self.shortcuts.SECTIONS:
            self.assertIn(section, shown)
        dialog.close()
        harness.wait_idle()
        self.assertIsNone(harness.visible_dialog(window))

    def test_the_shortcuts_dialog_lists_every_key_once(self):
        """Each entry once, in its section; no key twice in one window (#257 Tests box 3)."""
        from studio.ui.shell import shortcuts_dialog

        if not shortcuts_dialog.available():
            self.skipTest("libadwaita before 1.8 has no Adw.ShortcutsDialog")
        listed = []
        for section in shortcuts_dialog.build_sections():
            keys = []
            for index in range(section.get_n_items()):
                item = section.get_item(index)
                listed.append((section.get_title(), item.get_title()))
                keys.extend(item.get_accelerator().split())
            with self.subTest(section=section.get_title()):
                self.assertEqual(len(keys), len(set(keys)), "a key is listed twice")
        expected = [(entry.section, entry.help) for entry in self.shortcuts.listed()]
        self.assertEqual(listed, expected)
        bound = [key for keys in self.shortcuts.accels_for_actions().values() for key in keys]
        main_keys = [
            key
            for section in shortcuts_dialog.build_sections()
            if section.get_title() != self.shortcuts.SECTION_PREVIEW
            for index in range(section.get_n_items())
            for key in section.get_item(index).get_accelerator().split()
        ]
        self.assertEqual(sorted(main_keys), sorted(bound), "the dialog and the bindings differ")

    def test_without_the_shortcuts_dialog_the_list_is_a_message(self):
        """Older libadwaita (CI's image may be): the same lines in a plain message."""
        from studio.ui.shell import shortcuts_dialog

        window = self.make_window()
        with mock.patch.object(shortcuts_dialog, "available", return_value=False):
            window.activate_action("win.help", None)
        dialog = harness.visible_dialog(window)
        self.assertIsInstance(dialog, self.Adw.AlertDialog)
        self.assertEqual(dialog.get_heading(), "Keyboard Shortcuts")
        self.assertEqual(dialog.get_body(), self.shortcuts.help_text())
        self.assertFalse(dialog.get_body_use_markup())
        harness.respond(dialog, "Close")
        self.assertIsNone(harness.visible_dialog(window))

    def test_ctrl_q_stays_quit_and_ctrl_w_leaves_it(self):
        """The app binds Ctrl+Q to Quit, and Ctrl+W no longer (it is the window's close)."""
        from studio.main import StudioApp

        app = StudioApp()
        with mock.patch.object(app, "set_accels_for_action") as bind:
            app._setup_actions()
        self.assertEqual([c.args for c in bind.call_args_list], [("app.quit", ["<primary>q"])])

    def test_primary_controls_have_tooltips(self):
        """Acceptance: tooltips display on hover for interactive elements.

        Each control is found on its own pane by role and accessible
        name, as a screen reader announces it.
        """
        window = self.make_window()
        for position, spec in enumerate(self.registry.WORKSPACES, start=1):
            with self.subTest(workspace=spec.title):
                buttons = harness.find_all(window, "toggle-button", spec.title)
                self.assertEqual(len(buttons), 2, "one button in the header, one in the bottom bar")
                for button in buttons:
                    self.assertEqual(
                        button.get_tooltip_text(), f"Switch to {spec.title} (Ctrl+{position})"
                    )
        self.assertEqual(
            harness.find(window, "toggle-button", "Jobs").get_tooltip_text(),
            "Show or hide Jobs (Ctrl+J)",
        )
        self.assertEqual(harness.find(window, "button", "Menu").get_tooltip_text(), "Main menu")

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
        """The switcher, Jobs and Menu stay focusable; nothing sets can_focus=False."""
        window = self.make_window()
        buttons = [self.switcher_button(window, spec.title) for spec in self.registry.WORKSPACES]
        self.assertEqual(len(buttons), 4)
        buttons.append(harness.find(window, "toggle-button", "Jobs"))
        for button in buttons:
            name = harness.accessible_name(button)
            self.assertTrue(button.get_focusable(), f"{name} must stay focusable")
            self.assertTrue(button.get_can_focus(), f"{name} must stay focusable")
        # A menu button takes focus through the button inside it.
        menu = harness.find(window, "button", "Menu")
        self.assertTrue(menu.get_can_focus(), "Menu must stay focusable")
        self.assertTrue(menu.get_first_child().get_focusable(), "Menu must stay focusable")


if __name__ == "__main__":
    unittest.main()
