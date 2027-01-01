"""Issue #14 — non-TIFF files opened via "Open With" must not be silent.

When the file manager hands the app files it cannot use, the window now
raises an Adw.Toast explaining the skip instead of ignoring them. These
tests automate the issue's acceptance criteria against a real
StudioWindow:

- non-TIFF (single or many) -> a toast appears, nothing is routed
- mixed TIFF + non-TIFF -> the TIFFs are routed and the skips are toasted
- TIFFs only -> routed exactly as before, no toast
- several TIFFs after startup -> Run Queue is enabled (issue #213)

Display-gated like tests/test_settings.py: skips politely with no
display; adapter discovery is stubbed so no real converter tool runs;
the ScanPage scanner probe is idle-queued and never fires.

Issue: https://github.com/NRC2021/densilume/issues/14

Run from the repo root:

    python3 -m unittest discover -s tests -v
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
    return Path(tempfile.mkdtemp(prefix="pn-openwith-tests-", dir=_SCRATCH_BASE)).resolve()


class OpenWithToastTests(unittest.TestCase):
    """Toast + routing behaviour of StudioWindow.handle_opened_files."""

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
            Gtk.Window()
        except RuntimeError as exc:
            # init_check() can succeed lazily (broadway) while real
            # windows cannot be created — trust a canary instead.
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk

    def setUp(self):
        self.tmp = make_scratch_dir()

        # Real tiny TIFFs so ConvertPage.set_input_path accepts them.
        from PIL import Image

        for name in ("one.tiff", "two.tiff"):
            image = Image.new("RGB", (8, 6), (10, 20, 30))
            image.save(self.tmp / name, format="TIFF")
        self.txt = self.tmp / "notes.txt"
        self.txt.write_text("not a scan")
        self.png = self.tmp / "picture.png"
        Image.new("RGB", (4, 4), (1, 2, 3)).save(self.png, format="PNG")

        # Stub adapter discovery so window construction touches no tools.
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

        # Capture toasts instead of showing them.
        toast_patcher = mock.patch.object(self.Adw.ToastOverlay, "add_toast")
        self.add_toast = toast_patcher.start()
        self.addCleanup(toast_patcher.stop)

        from studio.ui.window import StudioWindow

        self.StudioWindow = StudioWindow
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- helpers

    def make_window(self):
        # Issue #176: stub the startup probes, then let the loading
        # overlay close before the panes and shortcuts are used.
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        window = self.StudioWindow()
        self._windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def toast_titles(self):
        return [call.args[-1].get_title() for call in self.add_toast.call_args_list]

    # ------------------------------------------------------------------ tests

    def test_single_non_tiff_gets_a_toast_and_nothing_routed(self):
        window = self.make_window()
        routed = window.handle_opened_files([str(self.txt)])

        self.assertEqual(routed, 0)
        titles = self.toast_titles()
        self.assertEqual(len(titles), 1)
        self.assertEqual(
            titles[0], "Not a TIFF scan — only .tif/.tiff files can be opened"
        )
        self.assertIsNone(window._pages["convert"]._input_path)
        self.assertEqual(window._pages["queue"]._queue, [])

    def test_multiple_non_tiff_toast_includes_the_count(self):
        window = self.make_window()
        routed = window.handle_opened_files([str(self.txt), str(self.png)])

        self.assertEqual(routed, 0)
        titles = self.toast_titles()
        self.assertEqual(len(titles), 1)
        self.assertEqual(
            titles[0], "2 files skipped — only .tif/.tiff scans can be opened"
        )

    def test_mixed_files_route_the_tiffs_and_toast_the_skips(self):
        window = self.make_window()
        tiff = str(self.tmp / "one.tiff")
        routed = window.handle_opened_files([tiff, str(self.png)])

        self.assertEqual(routed, 1)
        self.assertEqual(window._pages["convert"]._input_path, tiff)
        self.assertEqual(
            self.toast_titles(),
            ["Not a TIFF scan — only .tif/.tiff files can be opened"],
        )

    def test_single_tiff_routes_exactly_as_before(self):
        window = self.make_window()
        tiff = str(self.tmp / "one.tiff")
        routed = window.handle_opened_files([tiff])

        self.assertEqual(routed, 1)
        self.assertEqual(window._pages["convert"]._input_path, tiff)
        # Develop is shown on its Convert view (issue #257).
        self.assertEqual(window.visible_workspace(), "develop")
        self.assertEqual(window.get_workspace("develop").visible_view(), "convert")
        self.assertEqual(self.toast_titles(), [], "TIFFs must not raise a toast")

    def test_multiple_tiffs_feed_the_queue_with_no_toast(self):
        window = self.make_window()
        tiffs = [str(self.tmp / "one.tiff"), str(self.tmp / "two.tiff")]
        routed = window.handle_opened_files(tiffs)

        self.assertEqual(routed, 2)
        self.assertEqual(
            [entry["path"] for entry in window._pages["queue"]._queue], tiffs
        )
        # They wait in the Jobs drawer, which opens (issue #257).
        self.assertTrue(window.is_jobs_open())
        self.assertEqual(self.toast_titles(), [])

    def test_open_with_after_startup_enables_run_queue(self):
        """Issue #213: TIFFs opened once the app is up can be run at once.

        The startup converter check refreshes Run Queue only once, so
        files arriving later must refresh it themselves.
        """
        window = self.make_window()
        queue_page = window._pages["queue"]
        self.assertTrue(queue_page._get_selected_adapters())
        self.assertFalse(queue_page._run_button.get_sensitive())

        tiffs = [str(self.tmp / "one.tiff"), str(self.tmp / "two.tiff")]
        self.assertEqual(window.handle_opened_files(tiffs), 2)

        self.assertTrue(queue_page._run_button.get_sensitive())


if __name__ == "__main__":
    unittest.main()
