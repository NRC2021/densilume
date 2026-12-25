"""Issue #255 — every file chooser is one ``Gtk.FileDialog``, opened the same way.

All file choosers in the main window open through
``studio.ui.kit.choose_files``. For each one this checks, with a
stand-in dialog (``tests/file_dialog_support.py``), that

1. clicking its control opens one dialog with the chooser's title, the
   right kind (open, open several, save or choose a folder) and its
   file filter, parented to the window;
2. ``Cancel`` changes nothing: the pane shows the same text, no toast
   is raised and no setting is saved;
3. choosing a file or folder applies it.

The Preview window's ``Load Settings from Capture…`` chooser is covered
by ``tests/test_load_partial_film_look.py`` and the Edit pane's
``Open Files…`` by ``tests/test_edit_page_empty.py``; both use the same
stand-in.

The window is built in-process and never presented; HOME and XDG
folders point at a scratch folder; converters and the scanner are
stubbed and Python subprocesses are refused. Originals are compared
byte for byte.

Issue: https://github.com/NRC2021/densilume/issues/255

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_file_dialogs -v
"""

import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402
from tests.test_feedback import (  # noqa: E402,F401  (module fixtures)
    LEVELS,
    _WindowTestCase,
    setUpModule,
    tearDownModule,
)


class FileDialogTests(_WindowTestCase):
    """Open, cancel and choose, for each chooser in the main window."""

    def settings_on_disk(self):
        path = self.tmp / "settings.json"
        return path.read_bytes() if path.exists() else b""

    def open_dialog(self, window, page, control, title, method, filters):
        """Click ``control``; check the one dialog it opened; return it."""
        with file_dialog_support.fake_file_dialogs() as dialogs:
            harness.click(control)
        self.assertEqual(len(dialogs), 1, "one click, one dialog")
        dialog = dialogs.last
        self.assertEqual(dialog.title, title)
        self.assertEqual(dialog.method, method)
        self.assertEqual(dialog.filter_names(), filters)
        self.assertIs(dialog.parent, window)
        return dialog

    def assert_cancel_changes_nothing(self, window, page, control, title, method, filters):
        toasts = harness.collect_toasts(window)
        shown = harness.visible_texts(page)
        saved = self.settings_on_disk()
        self.open_dialog(window, page, control, title, method, filters).cancel()
        harness.wait_idle()
        self.assertEqual(harness.visible_texts(page), shown)
        self.assertEqual(toasts, [])
        self.assertEqual(self.settings_on_disk(), saved)
        self.assertEqual(harness.banner_texts(page), [])

    def check(self, page_id, find_control, title, method, filters, chosen, applied):
        """The whole round: cancel changes nothing, then choosing applies."""
        window = self.make_window()
        page = self.show(window, page_id)
        self.assert_cancel_changes_nothing(
            window, page, find_control(page), title, method, filters
        )
        toasts = harness.collect_toasts(window)
        self.open_dialog(window, page, find_control(page), title, method, filters).choose(
            *chosen
        )
        harness.wait_idle()
        applied(window, page, toasts)

    def test_scan_output(self):
        target = self.tmp / "out" / "roll.tiff"
        target.parent.mkdir()

        def applied(window, page, toasts):
            self.assertTrue(harness.shows_text(page, str(target)))
            self.assertEqual(toasts, ["Scans will be saved as roll.tiff"])

        self.check(
            "scan",
            lambda page: harness.find(page, "list-item", "Save to…"),
            "Choose scan output location",
            "save",
            ["TIFF files"],
            [target],
            applied,
        )

    def test_library_folder(self):
        folder = self.tmp / "roll-folder"
        folder.mkdir()

        def row(page):
            [found] = [
                widget
                for widget in harness.find_all(page, "list-item", reachable=True)
                if widget.get_subtitle() == "Click to choose a different directory"
            ]
            return found

        def applied(window, page, toasts):
            self.assertEqual(row(page).get_title(), str(folder))
            self.assertEqual(json.loads(self.settings_on_disk())["library_dir"], str(folder))

        self.check(
            "library", row, "Choose scan directory", "select_folder", [], [folder], applied
        )

    def test_convert_input(self):
        scan = self.original("scan.tiff")

        def applied(window, page, toasts):
            self.assertTrue(harness.shows_text(page, scan.name))
            self.assertEqual(toasts, ["Opened scan.tiff"])

        self.check(
            "convert",
            lambda page: harness.find(page, "list-item", "No file selected"),
            "Choose a scan TIFF",
            "open",
            ["Image files"],
            [scan],
            applied,
        )

    def test_calibration_input(self):
        scan = self.original("base.tiff")

        def applied(window, page, toasts):
            self.assertTrue(harness.shows_text(page, scan.name))

        self.check(
            "calibration",
            lambda page: harness.find(page, "list-item", "No file selected"),
            "Choose a scan TIFF",
            "open",
            ["Image files"],
            [scan],
            applied,
        )

    def test_export_destination(self):
        folder = self.tmp / "archives"
        folder.mkdir()

        def applied(window, page, toasts):
            self.assertTrue(harness.shows_text(page, str(folder)))
            self.assertEqual(toasts, ["Export destination set"])

        self.check(
            "export",
            lambda page: harness.find(page, "list-item", "Choose destination…"),
            "Choose export destination",
            "select_folder",
            [],
            [folder],
            applied,
        )

    def test_export_custom_profile(self):
        profile = self.tmp / "my-rgb.icc"
        profile.write_bytes(b"not read by the chooser")

        def applied(window, page, toasts):
            row = harness.find(page, "list-item", "Custom profile file")
            self.assertEqual(row.get_subtitle(), "my-rgb.icc")

        self.check(
            "export",
            lambda page: harness.find(page, "list-item", "Custom profile file"),
            "Choose an ICC profile",
            "open",
            ["ICC profiles"],
            [profile],
            applied,
        )

    def test_queue_add_files(self):
        first, second = self.original("a.tiff"), self.original("b.tiff", (10, 20, 30))

        def applied(window, page, toasts):
            self.assertEqual(toasts, ["Added 2 files to the queue"])
            for name in ("a.tiff", "b.tiff"):
                self.assertTrue(harness.find_all(page, "list-item", name, reachable=True))

        self.check(
            "queue",
            lambda page: harness.find(page, "button", "Add Files…"),
            "Choose scan files",
            "open_multiple",
            ["Image files"],
            [first, second],
            applied,
        )

    def test_apply_preset_add_files(self):
        scan = self.original("a.tiff")
        window = self.make_window()
        queue = self.show(window, "queue")
        harness.click(harness.find(queue, "toggle-button", "Switch to Apply Preset"))

        def add_files(page):
            return harness.find(page, "button", "Add Files…")

        self.assert_cancel_changes_nothing(
            window, queue, add_files(queue), "Choose scan files", "open_multiple", ["Image files"]
        )
        toasts = harness.collect_toasts(window)
        self.open_dialog(
            window, queue, add_files(queue), "Choose scan files", "open_multiple", ["Image files"]
        ).choose(scan)
        harness.wait_idle()
        self.assertEqual(toasts, ["Added 1 file to the queue"])
        self.assertTrue(harness.find_all(queue, "list-item", "a.tiff", reachable=True))

    def test_apply_a_settings_file(self):
        from studio import recipe

        scan = self.original("a.tiff")
        recipe_file = self.tmp / "warm.json"
        saved = recipe.Recipe(source=recipe.source_from_file(scan), ops=[LEVELS])
        recipe.save(saved, recipe_file)
        window = self.make_window()
        queue = self.show(window, "queue")
        harness.click(harness.find(queue, "toggle-button", "Switch to Apply Preset"))
        with file_dialog_support.fake_file_dialogs() as dialogs:
            harness.click(harness.find(queue, "button", "Add Files…"))
        dialogs.last.choose(scan)
        harness.wait_idle()

        def settings_button(page):
            return harness.find(page, "button", "Apply a settings file")

        self.assert_cancel_changes_nothing(
            window, queue, settings_button(queue), "Choose a settings file", "open", ["Recipe files"]
        )
        self.open_dialog(
            window, queue, settings_button(queue), "Choose a settings file", "open", ["Recipe files"]
        ).choose(recipe_file)
        self.wait_for_text(queue, "Done — 1 of 1 file saved")


if __name__ == "__main__":
    unittest.main()
