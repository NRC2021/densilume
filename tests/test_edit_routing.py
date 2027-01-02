"""Edit-pane routing — ``StudioWindow.open_in_edit`` and its four buttons
(issue #75, PAR-05).

GUI tests (skipped without a display, like
``tests/test_shortcuts.py::ShortcutGuiWiringTests``). The window is
built WITHOUT an application (as in test_settings/test_shortcuts) and
adapter discovery is stubbed with fakes, so no real converter tool and
no scanner is ever touched. Since #257 (River R4) "Open With" also
opens one TIFF in Develop's Edit view (decision E7 kept it on Convert
before); ``open_in_edit`` is the older name of ``open_in_develop``.

Issue: https://github.com/NRC2021/densilume/issues/75
Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_edit_routing tests.test_open_with -v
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

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-edit-routing-", dir=_SCRATCH_BASE)).resolve()


def find_button(widget, label):
    """Depth-first search for a Gtk.Button with this label."""
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    if isinstance(widget, Gtk.Button) and widget.get_label() == label:
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = find_button(child, label)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


class EditRoutingTests(unittest.TestCase):
    """open_in_edit + the Library/Compare/Convert buttons (needs a display)."""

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
        # Fixtures live in a subdirectory so the Library listing of the
        # tmp dir itself stays empty and row indices are predictable.
        scans = self.tmp / "scans"
        scans.mkdir()
        self.tiff = scans / "scan.tiff"
        self.png = scans / "note.png"
        from PIL import Image

        Image.new("RGB", (32, 24), (10, 20, 30)).save(self.tiff)
        Image.new("RGB", (8, 8), (1, 2, 3)).save(self.png)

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
        from studio.ui.window import StudioWindow

        settings = Settings(path=self.path)
        settings.set("library_dir", str(self.tmp))
        # Issue #176: stub the startup probes and let the overlay close.
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        self.window = StudioWindow(settings=settings)
        self.addCleanup(self.window.destroy)
        self.assertTrue(wait_for_startup(self.window), "startup never finished")
        # A file opened in the Edit pane loads on a worker thread (and a
        # thumbnail may too): let that land here, never in a later test
        # (#403).
        gui_harness.finish_work_before_cleanup(self)

    # --- open_in_edit ----------------------------------------------------

    def test_open_in_edit_routes_and_selects_the_edit_row(self):
        """open_in_edit([tiff]) returns 1 and shows the Edit pane."""
        count = self.window.open_in_edit([str(self.tiff)])
        self.assertEqual(count, 1)
        # Develop is shown on its Edit view (issue #257).
        self.assertEqual(self.window.visible_workspace(), "develop")
        self.assertEqual(self.window.get_workspace("develop").visible_view(), "edit")
        edit = self.window._pages["edit"]
        self.assertEqual(edit.get_current_path(), str(self.tiff))

    def test_open_in_edit_skips_non_tiffs_with_a_toast(self):
        """A non-TIFF is skipped with the handle_opened_files toast."""
        with mock.patch.object(self.window, "show_toast") as toast:
            count = self.window.open_in_edit([str(self.png)])
        self.assertEqual(count, 0)
        toast.assert_called_once_with(
            "Not a TIFF scan — only .tif/.tiff files can be opened"
        )

    def test_open_in_edit_mixed_list_toasts_the_skipped(self):
        """One TIFF is routed; the skipped non-TIFF is explained."""
        with mock.patch.object(self.window, "show_toast") as toast:
            count = self.window.open_in_edit([str(self.png), str(self.tiff)])
        self.assertEqual(count, 1)
        toast.assert_called_once_with(
            "Not a TIFF scan — only .tif/.tiff files can be opened"
        )

    def test_handle_opened_files_opens_one_tiff_in_develop(self):
        """River R4 (#257, replacing decision E7): "Open With" opens one TIFF in Develop's Edit view."""
        count = self.window.handle_opened_files([str(self.tiff)])
        self.assertEqual(count, 1)
        self.assertEqual(self.window.visible_workspace(), "develop")
        self.assertEqual(self.window.get_workspace("develop").visible_view(), "edit")
        self.assertEqual(self.window.session.original, str(self.tiff))

    # --- the four buttons ------------------------------------------------

    def test_library_button_calls_open_in_edit(self):
        """The Library "Open in Develop" button sends the selected file."""
        library = self.window._pages["library"]
        library._visible_files = [str(self.tiff)]
        child = self.Gtk.FlowBoxChild()
        child.set_child(self.Gtk.Label(label="scan.tiff"))
        library._flow_box.insert(child, -1)
        button = library._open_edit_button
        self.assertFalse(button.get_sensitive())
        library._flow_box.select_child(child)
        self.assertTrue(button.get_sensitive())
        with mock.patch.object(self.window, "open_in_edit") as open_edit:
            button.emit("clicked")
        open_edit.assert_called_once_with([str(self.tiff)])

    def test_compare_button_calls_open_in_edit(self):
        """The Compare "Open in Develop" button sends the selection."""
        compare = self.window._pages["compare"]
        self.assertFalse(compare._edit_output_button.get_sensitive())
        compare.set_results(
            {
                "negpy": {
                    "status": "pass",
                    "outputs": [str(self.tiff)],
                    "stats": {str(self.tiff): {}},
                    "warnings": [],
                    "duration": 0.1,
                }
            }
        )
        self.assertEqual(compare.get_selected_output(), str(self.tiff))
        self.assertTrue(compare._edit_output_button.get_sensitive())
        with mock.patch.object(self.window, "open_in_edit") as open_edit:
            compare._edit_output_button.emit("clicked")
        open_edit.assert_called_once_with([str(self.tiff)])

    def test_convert_input_button_calls_open_in_edit(self):
        """The Convert input row's "Open in Develop" sends the input path."""
        convert = self.window._pages["convert"]
        self.assertFalse(convert._input_edit.get_sensitive())
        convert.set_input_path(str(self.tiff))
        self.assertTrue(convert._input_edit.get_sensitive())
        with mock.patch.object(self.window, "open_in_edit") as open_edit:
            convert._input_edit.emit("clicked")
        open_edit.assert_called_once_with([str(self.tiff)])
        convert._on_clear_input(None)
        self.assertFalse(convert._input_edit.get_sensitive())

    def test_convert_result_edit_button_calls_open_in_edit(self):
        """A passing result row's "Open in Develop" button sends its TIFF outputs."""
        convert = self.window._pages["convert"]
        convert._add_result_row(
            "negpy",
            {
                "status": "pass",
                "outputs": [str(self.tiff)],
                "stats": {str(self.tiff): {}},
                "warnings": [],
                "duration": 0.1,
            },
        )
        button = find_button(convert._result_rows[-1], "Open in Develop")
        self.assertIsNotNone(button, "pass row with TIFF output has no Open in Develop button")
        with mock.patch.object(self.window, "open_in_edit") as open_edit:
            button.emit("clicked")
        open_edit.assert_called_once_with([str(self.tiff)])

    def test_result_rows_without_tiff_outputs_have_no_edit_button(self):
        """Fail rows and non-TIFF outputs get no "Open in Develop" button."""
        convert = self.window._pages["convert"]
        convert._add_result_row(
            "negpy", {"status": "fail", "outputs": [], "warnings": ["nope"]}
        )
        self.assertIsNone(find_button(convert._result_rows[-1], "Open in Develop"))
        convert._add_result_row(
            "minilab",
            {
                "status": "pass",
                "outputs": [str(self.png)],
                "stats": {},
                "warnings": [],
                "duration": 0.1,
            },
        )
        self.assertIsNone(find_button(convert._result_rows[-1], "Open in Develop"))


if __name__ == "__main__":
    unittest.main()
