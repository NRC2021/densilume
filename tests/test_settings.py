"""Issue #3 — user settings persistence.

Two layers:

1. ``SettingsStoreTests`` — headless unit tests for ``studio/settings.py``:
   defaults, roundtrips, atomic saves, corrupt-file fallback. These run
   everywhere and never import GTK.

2. ``SettingsGuiWiringTests`` — automates the issue's acceptance
   criterion ("change a setting, restart the app, verify the setting
   persists") without a human: mutate a widget in one StudioWindow,
   then build a second window from the same settings file and assert
   the value survived. These need a display (GTK has no usable
   headless backend here) and skip politely without one. Adapter
   discovery is stubbed with fakes, so no real converter tool and no
   scanner is ever touched; the ScanPage scanner probe is queued via
   GLib.idle_add and never fires because no main loop runs. Controls
   are found the way a person and a screen reader find them, by role
   and accessible name through ``tests/gui_harness.py`` (issue #254),
   not through the pages' private attributes.

Issue: https://github.com/NRC2021/densilume/issues/3
Issue: https://github.com/NRC2021/densilume/issues/254

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_settings -v

or with the pre-existing venv's pytest:

    /home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
"""

import json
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

from studio.settings import DEFAULTS, SETTINGS_PATH, Settings  # noqa: E402
from tests import file_dialog_support  # noqa: E402
from tests import gui_harness as harness  # noqa: E402
from tests import window_support  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-settings-tests-", dir=_SCRATCH_BASE)).resolve()


class SettingsStoreTests(unittest.TestCase):
    """The settings store: no GTK, no display, plain JSON on disk."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.path = self.tmp / "settings.json"

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_file_yields_defaults(self):
        """A fresh store with no file on disk serves every default."""
        settings = Settings(path=self.path)
        for key, value in DEFAULTS.items():
            expected = {} if isinstance(value, dict) else value
            self.assertEqual(settings.get(key), expected, f"wrong default for {key}")

    def test_set_writes_valid_json_immediately(self):
        """Acceptance: every change is saved at once, as valid JSON."""
        settings = Settings(path=self.path)
        settings.set("resolution_index", 2)
        self.assertTrue(self.path.is_file())
        parsed = json.loads(self.path.read_text())
        self.assertEqual(parsed["resolution_index"], 2)

    def test_roundtrip_through_a_new_instance(self):
        """What one instance writes, the next instance reads."""
        Settings(path=self.path).set("jpeg_quality", 80)
        reloaded = Settings(path=self.path)
        self.assertEqual(reloaded.get("jpeg_quality"), 80)

    def test_save_is_atomic_no_temp_leftover(self):
        """The tmp file is renamed away — no debris after a save."""
        settings = Settings(path=self.path)
        settings.set("contact_sheet", False)
        leftovers = [p.name for p in self.tmp.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])
        self.assertEqual(json.loads(self.path.read_text())["contact_sheet"], False)

    def test_save_creates_missing_parent_dirs(self):
        """The store creates ~/.config-style parents as needed."""
        deep = self.tmp / "config" / "densilume" / "settings.json"
        Settings(path=deep).set("last_input_dir", str(self.tmp))
        self.assertTrue(deep.is_file())

    def test_corrupt_file_falls_back_to_defaults(self):
        """A garbage file must never keep the app from starting."""
        self.path.write_text("{ this is not json")
        settings = Settings(path=self.path)
        self.assertEqual(settings.get("resolution_index"), 0)
        self.assertEqual(settings.get("contact_sheet"), True)
        # And the store stays usable afterwards.
        settings.set("resolution_index", 3)
        self.assertEqual(json.loads(self.path.read_text())["resolution_index"], 3)

    def test_update_writes_all_keys_at_once(self):
        """update() persists several settings with a single disk write."""
        settings = Settings(path=self.path)
        settings.update({"resolution_index": 1, "source_index": 1})
        parsed = json.loads(self.path.read_text())
        self.assertEqual(parsed["resolution_index"], 1)
        self.assertEqual(parsed["source_index"], 1)

    def test_unknown_keys_are_preserved(self):
        """Keys from other/newer versions survive a load/save cycle."""
        self.path.write_text(json.dumps({"future_knob": "keep me"}))
        settings = Settings(path=self.path)
        settings.set("resolution_index", 2)
        parsed = json.loads(self.path.read_text())
        self.assertEqual(parsed["future_knob"], "keep me")

    def test_mutable_defaults_are_not_shared_between_instances(self):
        """Two stores never share the adapters dict."""
        first = Settings(path=self.path)
        second = Settings(path=self.tmp / "other.json")
        first.set("adapters", {"negpy": True})
        self.assertEqual(second.get("adapters"), {})
        self.assertEqual(Settings(path=self.path).get("adapters"), {"negpy": True})

    def test_get_fallback_chain(self):
        """get() prefers the stored value, then the default, then arg."""
        settings = Settings(path=self.path)
        self.assertEqual(settings.get("jpeg_quality"), 95)
        self.assertEqual(settings.get("jpeg_quality", 50), 95)
        self.assertEqual(settings.get("no_such_key", "fallback"), "fallback")
        settings.set("last_input_dir", None)
        self.assertEqual(settings.get("last_input_dir", "x"), "x")

    def test_seam_keys_default_as_documented(self):
        """The issue #75 seam keys ship in DEFAULTS with these values."""
        settings = Settings(path=self.path)
        self.assertIn("guide_dismissed", DEFAULTS)
        self.assertIn("queue_mode", DEFAULTS)
        self.assertEqual(settings.get("guide_dismissed"), False)
        self.assertEqual(settings.get("queue_mode"), "convert")

    def test_adjust_mode_defaults_to_expert_and_survives_a_restart(self):
        """Issue #87: the Beginner/Expert mode is a DEFAULTS key that persists."""
        self.assertEqual(DEFAULTS["adjust_mode"], "expert")
        settings = Settings(path=self.path)
        self.assertEqual(settings.get("adjust_mode"), "expert")
        settings.set("adjust_mode", "beginner")
        self.assertEqual(Settings(path=self.path).get("adjust_mode"), "beginner")

    def test_listeners_hear_set_and_update(self):
        """listen() reports each changed key after it is stored (issue #87)."""
        settings = Settings(path=self.path)
        heard = []
        settings.listen(lambda key, value: heard.append((key, value)))
        settings.set("adjust_mode", "beginner")
        settings.update({"queue_mode": "scan", "guide_dismissed": True})
        self.assertEqual(
            heard,
            [
                ("adjust_mode", "beginner"),
                ("queue_mode", "scan"),
                ("guide_dismissed", True),
            ],
        )

    def test_unlisten_stops_the_callbacks(self):
        """unlisten() drops the listener; dropping it twice is no error."""
        settings = Settings(path=self.path)
        heard = []
        listener = settings.listen(lambda key, _value: heard.append(key))
        settings.set("adjust_mode", "beginner")
        settings.unlisten(listener)
        settings.set("adjust_mode", "expert")
        settings.unlisten(listener)
        self.assertEqual(heard, ["adjust_mode"])

    def test_load_never_notifies(self):
        """Reading the file back is not a change anyone made."""
        settings = Settings(path=self.path)
        settings.set("adjust_mode", "beginner")
        heard = []
        reopened = Settings(path=self.path)
        reopened.listen(lambda key, _value: heard.append(key))
        reopened.load()
        self.assertEqual(heard, [])
        self.assertEqual(reopened.get("adjust_mode"), "beginner")

    def test_a_raising_listener_cannot_block_a_save(self):
        """One bad view never stops the write or the other listeners."""
        settings = Settings(path=self.path)

        def bad(_key, _value):
            raise RuntimeError("a view must never break persistence")

        settings.listen(bad)
        heard = []
        settings.listen(lambda key, _value: heard.append(key))
        settings.set("adjust_mode", "beginner")
        self.assertEqual(heard, ["adjust_mode"])
        self.assertEqual(Settings(path=self.path).get("adjust_mode"), "beginner")

    def test_default_path_is_the_documented_location(self):
        """The issue's required location: ~/.config/densilume/."""
        self.assertEqual(
            SETTINGS_PATH, Path.home() / ".config" / "densilume" / "settings.json"
        )


class SettingsGuiWiringTests(unittest.TestCase):
    """Restart persistence, automated end to end (skips without a display).

    Adapter lists are stubbed so window construction never touches a
    real converter tool; the scan probe is idle-queued and never runs.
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
            Gtk.Window()
        except RuntimeError as exc:
            # init_check() can succeed lazily (broadway) while real
            # windows cannot be created — trust a canary instead.
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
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

        from studio.ui.window import StudioWindow

        self.StudioWindow = StudioWindow
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self, settings=None):
        """Build the full 7-page window against a settings instance.

        No application is attached: an unrun GApplication would make
        window construction emit a Gtk-CRITICAL, and these tests never
        need actions or uniqueness.
        """
        settings = settings if settings is not None else Settings(path=self.path)
        # Issue #176: stub the startup probes, then let the loading
        # overlay close before the panes and shortcuts are used.
        from tests.startup_support import stub_startup_probes, wait_for_startup

        stub_startup_probes(self)
        window = self.StudioWindow(settings=settings)
        self._windows.append(window)
        self.assertTrue(wait_for_startup(window), "startup never finished")
        return window

    def on_disk(self):
        return json.loads(self.path.read_text())

    def test_window_builds_with_a_wrong_typed_value_for_every_key(self):
        """Issue #207: one wrong-typed value in settings.json (a hand
        edit, another version) must never keep the window from opening.
        Every key in DEFAULTS gets a value of the wrong type in turn."""
        for key, default in DEFAULTS.items():
            if isinstance(default, (dict, str)) or default is None:
                wrong = 5
            else:
                wrong = "x"
            with self.subTest(key=key, value=wrong):
                self.path.write_text(json.dumps({key: wrong}))
                window = self.make_window(Settings(path=self.path))
                self.assertIsNotNone(window)

    def page(self, window, cls):
        """The pane of class ``cls`` in ``window`` (issue #254: no ``_pages``)."""
        return harness.find_instance(window, cls)

    def show_pane(self, window, cls):
        """Show the pane of class ``cls`` where the window keeps it (issue #257)."""
        return window_support.show_home(window, cls)

    def test_scan_preferences_survive_a_restart(self):
        """Change resolution + source, 'restart', values are restored."""
        from studio.ui.scan_page import ScanPage

        first = self.make_window()
        scan = self.page(first, ScanPage)
        harness.set_value(harness.find(scan, "list-item", "Resolution"), 2)  # 1600 dpi
        harness.set_value(harness.find(scan, "list-item", "Source"), 1)  # Transparency Unit
        self.assertEqual(self.on_disk()["resolution_index"], 2)
        self.assertEqual(self.on_disk()["source_index"], 1)

        second = self.make_window()  # fresh window, same settings file
        scan2 = self.page(second, ScanPage)
        self.assertEqual(harness.value(harness.find(scan2, "list-item", "Resolution")), 2)
        self.assertEqual(harness.value(harness.find(scan2, "list-item", "Source")), 1)
        film = harness.find(scan2, "list-item", "Film Type", reachable=None)
        self.assertTrue(harness.is_reachable(film), "film type must reappear for TPU")

    def test_adapter_checkboxes_survive_a_restart(self):
        """Convert and Queue checkbox states persist independently.

        Each converter's check box is named after its converter, as the
        row beside it shows it (issue #254).
        """
        from studio.ui.convert_page import ConvertPage
        from studio.ui.queue_page import QueuePage

        first = self.make_window()
        convert = self.show_pane(first, ConvertPage)
        harness.toggle(harness.find(convert, "checkbox", "stub negpy"), False)
        queue = self.show_pane(first, QueuePage)
        harness.toggle(harness.find(queue, "checkbox", "stub negpy"), False)
        harness.toggle(harness.find(queue, "checkbox", "stub minilab"), True)

        disk = self.on_disk()
        self.assertEqual(disk["adapters"]["negpy"], False)
        self.assertEqual(disk["queue_adapters"]["negpy"], False)
        self.assertEqual(disk["queue_adapters"]["minilab"], True)

        second = self.make_window()
        convert2 = self.show_pane(second, ConvertPage)
        self.assertFalse(harness.value(harness.find(convert2, "checkbox", "stub negpy")))
        self.assertTrue(harness.value(harness.find(convert2, "checkbox", "stub darktable")))
        queue2 = self.show_pane(second, QueuePage)
        self.assertFalse(harness.value(harness.find(queue2, "checkbox", "stub negpy")))
        self.assertTrue(harness.value(harness.find(queue2, "checkbox", "stub minilab")))

    def test_export_options_survive_a_restart(self):
        """Contact-sheet toggle and JPEG quality persist."""
        from studio.ui.export_page import ExportPage

        first = self.make_window()
        export = self.show_pane(first, ExportPage)
        sheet = harness.find(export, "checkbox", "Generate contact sheet")
        quality = harness.find(export, "spin-button", "JPEG quality for the contact sheet")
        self.assertTrue(harness.value(sheet))
        harness.toggle(sheet, False)
        harness.set_value(quality, 80)

        disk = self.on_disk()
        self.assertEqual(disk["contact_sheet"], False)
        self.assertEqual(disk["jpeg_quality"], 80)

        second = self.make_window()
        export2 = self.show_pane(second, ExportPage)
        self.assertFalse(harness.value(harness.find(export2, "checkbox", "Generate contact sheet")))
        quality2 = harness.find(export2, "spin-button", "JPEG quality for the contact sheet")
        self.assertEqual(int(harness.value(quality2)), 80)

    def test_input_chooser_survives_non_local_files(self):
        """A chooser result without a local path must not crash.

        get_path() returns None for non-local GIO files; the settings
        write must be skipped and the input cleared gracefully (found
        during the PR #19 self-review).

        Issue #255: the chooser is a ``Gtk.FileDialog``, answered here by
        a stand-in (``tests/file_dialog_support.py``) with a remote URI.
        Issue #257: it is opened from the input row (``choose_input``), not
        Ctrl+O, which now opens files in Develop's Edit view instead.
        """
        from studio.ui.convert_page import ConvertPage

        window = self.make_window()
        convert = self.page(window, ConvertPage)
        with file_dialog_support.fake_file_dialogs() as dialogs:
            convert.choose_input()  # the input row's chooser
        self.assertEqual(dialogs.last.title, "Choose a scan TIFF")
        dialogs.last.choose("sftp://example.invalid/roll.tiff")

        self.assertIsNone(convert._input_path)
        self.assertFalse(self.path.exists(), "no settings write may happen")

    def test_export_directory_is_remembered(self):
        """A previously chosen export destination is pre-applied (and shown)."""
        from studio.ui.export_page import ExportPage

        destination = self.tmp / "archives"
        destination.mkdir()
        Settings(path=self.path).set("last_output_dir", str(destination))

        window = self.make_window()
        export = self.show_pane(window, ExportPage)
        self.assertTrue(harness.shows_text(export, str(destination)))
        self.assertFalse(harness.shows_text(export, "Not selected"))

    def test_adjustments_mode_survives_a_restart(self):
        """Issue #87: the Edit pane's Beginner toggle is restored on restart.

        With no file open the Edit pane hides its Adjustments panel, so
        the mode buttons are found whether or not they are reachable.
        """
        from studio.ui.adjust_panel import AdjustmentPanel

        first = self.make_window()
        panel = self.page(first, AdjustmentPanel)
        self.assertEqual(panel.get_mode(), "expert")
        beginner = harness.find(
            panel, "toggle-button", "Beginner adjustment controls", reachable=None
        )
        beginner.set_active(True)
        self.assertEqual(self.on_disk()["adjust_mode"], "beginner")

        second = self.make_window()  # fresh window, same settings file
        panel2 = self.page(second, AdjustmentPanel)
        self.assertEqual(panel2.get_mode(), "beginner")
        beginner2 = harness.find(
            panel2, "toggle-button", "Beginner adjustment controls", reachable=None
        )
        self.assertTrue(beginner2.get_active())
        self.assertFalse(panel2.tools["curves"].card.get_visible())

    def test_library_directory_is_remembered(self):
        """The Library page reopens at the last browsed directory."""
        from studio.ui.library_page import LibraryPage

        browsed = self.tmp / "scans"
        browsed.mkdir()
        Settings(path=self.path).set("library_dir", str(browsed))

        window = self.make_window()
        library = self.show_pane(window, LibraryPage)
        self.assertIsNotNone(harness.find(library, "list-item", str(browsed)))

    def test_stale_directories_are_not_restored(self):
        """A deleted directory must not be pre-applied anywhere."""
        from studio.ui.export_page import ExportPage
        from studio.ui.library_page import LibraryPage

        gone = str(self.tmp / "gone")
        Settings(path=self.path).update({"last_output_dir": gone, "library_dir": gone})
        window = self.make_window()
        export = self.show_pane(window, ExportPage)
        self.assertTrue(harness.shows_text(export, "Not selected"))
        self.assertFalse(harness.shows_text(export, gone))
        library = self.show_pane(window, LibraryPage)
        self.assertEqual(harness.find_all(library, "list-item", gone), [])
        self.assertFalse(harness.shows_text(library, gone))


class BatchSettingsTests(unittest.TestCase):
    """Named-batch counters (issue #105): ordered, persisted, reloadable."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.path = self.tmp / "settings.json"

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_wrong_typed_values_fall_back_to_defaults(self):
        """Issue #207: a loaded value of the wrong type for its default
        is dropped; whole-number floats still count for int settings;
        unknown keys are kept as they are."""
        self.path.write_text(
            json.dumps(
                {
                    "jpeg_quality": "high",
                    "depth_index": "x",
                    "contact_sheet": "no",
                    "batch_counters": [1],
                    "last_output_dir": 5,
                    "resolution_index": 2.0,
                    "multiexposure_offset": True,
                    "library_dir": "/films",
                    "someone_elses_key": [1, 2],
                }
            )
        )
        settings = Settings(path=self.path)
        self.assertEqual(settings.get("jpeg_quality"), 95)
        self.assertEqual(settings.get("depth_index"), 0)
        self.assertIs(settings.get("contact_sheet"), True)
        self.assertEqual(settings.get("batch_counters"), {})
        self.assertIsNone(settings.get("last_output_dir"))
        self.assertEqual(settings.get("resolution_index"), 2)
        self.assertIsInstance(settings.get("resolution_index"), int)
        self.assertEqual(settings.get("multiexposure_offset"), -40)
        self.assertEqual(settings.get("library_dir"), "/films")
        self.assertEqual(settings.get("someone_elses_key"), [1, 2])

    def test_batch_keys_default_to_empty(self):
        settings = Settings(path=self.path)
        self.assertEqual(settings.get("batch_name"), "")
        self.assertEqual(settings.get("batch_counters"), {})

    def test_reserve_batch_index_counts_up_and_persists(self):
        """One index per output; the counter survives a reload."""
        settings = Settings(path=self.path)
        self.assertEqual(settings.reserve_batch_index("Band-2026"), 1)
        self.assertEqual(settings.reserve_batch_index("Band-2026"), 2)
        self.assertEqual(settings.reserve_batch_index("Other"), 1)

        disk = json.loads(self.path.read_text())
        self.assertEqual(
            disk["batch_counters"], {"Band-2026": 2, "Other": 1}
        )

        # A fresh store over the same file continues at 3 (issue #105:
        # "the counter that continues across scans in the same batch").
        reloaded = Settings(path=self.path)
        self.assertEqual(reloaded.reserve_batch_index("Band-2026"), 3)

    def test_counter_continues_between_instances(self):
        """Two stores over one file never share an index."""
        self.assertEqual(
            Settings(path=self.path).reserve_batch_index("roll"), 1
        )
        self.assertEqual(
            Settings(path=self.path).reserve_batch_index("roll"), 2
        )

    def test_reserve_rejects_a_bad_name(self):
        """The counter helper raises ValueError on bad parameters."""
        settings = Settings(path=self.path)
        with self.assertRaises(ValueError):
            settings.reserve_batch_index("")


if __name__ == "__main__":
    unittest.main()
