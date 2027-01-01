"""The Queue pane's modes — ``studio/ui/queue_page.py`` (issue #103).

GUI tests, skipped without a display (the ``tests/test_edit_page.py``
skip pattern). Covered here:

1. the mode switcher ``Convert`` | ``Apply Preset`` | ``Scan Jobs``
   persists in the ``queue_mode`` setting across a QueuePage rebuild;
2. Apply Preset: N TIFFs give N renders and N sidecars, the stop
   between files is honest (it stops, it does not fake a result), one
   file's failure does not stop the rest, non-TIFFs appear in the list
   as ``Not a TIFF — skipped``, and decision D7 holds — a preset
   MERGES its ops while ``Settings File…`` REPLACES the op set;
3. Convert mode is unchanged: today's widgets and the run/stop
   summaries are pinned;
4. the Escape seam of ``window._on_action_cancel`` — ``_running`` and
   ``request_stop()`` — keeps its meaning in every mode;
5. Convert's run bookkeeping (issue #213): a read-only folder is one
   file's error and the queue carries on, each summary counts its own
   run, a file where nothing passed gets the error icon, and the run
   always ends with Run Queue clickable again.

Adapters and saves are stubbed, the scanner is never touched, and
every test byte-compares its sources afterwards (originals are
sacred).

Issues: https://github.com/NRC2021/densilume/issues/103,
https://github.com/NRC2021/densilume/issues/213 and
https://github.com/NRC2021/densilume/issues/255 (wording, banners)

Run from the repo root:

    python3 -m unittest tests.test_queue_page -v
"""

import inspect
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import startup  # noqa: E402  (GTK-free)

from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}
GRAIN = {"op": "grain", "v": 1, "strength": 2}
#: File-specific strokes (decision D4, issue #165): one file's own and
#: another file's, which must never be copied onto it.
RETOUCH_OWN = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.9, 0.9]], "radius": 0.05, "hardness": 1.0}
    ],
}
RETOUCH_OTHER = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.1, 0.2]], "radius": 0.02, "hardness": 0.5}
    ],
}


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-queue-page-", dir=_SCRATCH_BASE)
    ).resolve()


def fake_adapters():
    """Adapter stand-ins — the installed converter tools are never read."""
    return [
        SimpleNamespace(
            name="negpy",
            description="NegPy converter",
            is_available=lambda: True,
        ),
        SimpleNamespace(
            name="darktable",
            description="darktable converter",
            is_available=lambda: True,
        ),
        SimpleNamespace(
            name="minilab",
            description="minilab converter",
            is_available=lambda: True,
        ),
    ]


def wait_until(predicate, timeout=10.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


def stub_scanner_probes(test_case):
    """House rule: every test that pumps the main loop stubs the probe.

    Pumping dispatches leftover idle device probes from OTHER tests'
    ScanPages — they must hit a stub here, never the real
    ``scanimage -L``.
    """
    import studio.ui.scan_page as scan_module

    for name, stub in (
        ("list_scanners", lambda timeout=30: []),
    ):
        probe = mock.patch.object(scan_module, name, stub)
        probe.start()
        test_case.addCleanup(probe.stop)


class _QueuePageTestCase(unittest.TestCase):
    """Display canary plus the shared fixture (skips without a display)."""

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
        from PIL import Image

        from studio.settings import Settings
        import studio.ui.queue_page as queue_module

        self.queue_module = queue_module
        self.tmp = make_scratch_dir()
        self.preset_dir = self.tmp / "presets"
        self.preset_dir.mkdir(parents=True)
        self.settings_path = self.tmp / "settings.json"
        self.src = self.tmp / "a.tiff"
        self.src2 = self.tmp / "b.tiff"
        self.src3 = self.tmp / "c.tiff"
        self.png = self.tmp / "x.png"
        Image.new("RGB", (64, 48), (120, 90, 60)).save(self.src)
        Image.new("RGB", (32, 32), (10, 20, 30)).save(self.src2)
        Image.new("RGB", (40, 30), (5, 6, 7)).save(self.src3)
        Image.new("RGB", (8, 8), (1, 2, 3)).save(self.png)
        self.bytes_before = {
            path: path.read_bytes()
            for path in (self.src, self.src2, self.src3, self.png)
        }
        self.patches = [
            mock.patch.object(
                queue_module, "get_all_adapters", fake_adapters
            ),
            mock.patch(
                "studio.presets.default_presets_dir",
                lambda: self.preset_dir,
            ),
            mock.patch(
                "studio.render.render_proxy",
                side_effect=lambda image, recipe: image,
            ),
        ]
        for patcher in self.patches:
            patcher.start()
        stub_scanner_probes(self)
        self.settings = Settings(path=self.settings_path)
        self.page = self.make_page()

    def tearDown(self):
        for patcher in self.patches:
            patcher.stop()
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_page(self, settings=None, job_queue=None):
        page = self.queue_module.QueuePage(
            settings=settings if settings is not None else self.settings,
            job_queue=job_queue,
        )
        # The window asks the converters at startup (issue #176); a
        # standalone page gets the stubbed answer applied directly.
        page.apply_adapter_availability(
            startup.check_converter_availability(page.get_adapters())
        )
        return page


class ModeSwitcherTests(_QueuePageTestCase):
    """The ``Convert`` | ``Apply Preset`` | ``Scan Jobs`` switcher."""

    def test_switcher_labels_and_the_scan_jobs_host(self):
        """Three modes in order; the scan page hosts ScanJobsView."""
        page = self.page
        self.assertEqual(
            [
                page._mode_buttons[mode].get_label()
                for mode in self.queue_module.MODES
            ],
            ["Convert", "Apply Preset", "Scan Jobs"],
        )
        self.assertIs(
            page._mode_stack.get_child_by_name("scan"), page._scan_jobs_view
        )

    def test_constructor_takes_job_queue(self):
        """window.py probes for the ``job_queue`` parameter (issue #103)."""
        parameters = inspect.signature(
            self.queue_module.QueuePage.__init__
        ).parameters
        self.assertIn("job_queue", parameters)
        self.assertIn("settings", parameters)

    def test_job_queue_reaches_the_scan_jobs_view(self):
        """The shared queue is the view's queue, not a private one."""
        from studio import jobs

        queue = jobs.JobQueue()
        page = self.make_page(job_queue=queue)
        self.assertIs(page._scan_jobs_view._job_queue, queue)

    def test_mode_persists_across_a_rebuild(self):
        """queue_mode survives a QueuePage rebuild (a fresh Settings)."""
        from studio.settings import Settings

        self.page.set_mode("preset")
        self.assertEqual(self.settings.get("queue_mode"), "preset")
        rebuilt = self.make_page(settings=Settings(path=self.settings_path))
        self.assertEqual(rebuilt.get_mode(), "preset")
        self.assertTrue(rebuilt._mode_buttons["preset"].get_active())

    def test_unknown_saved_mode_falls_back_to_convert(self):
        """A corrupt queue_mode never leaves the pane without a body."""
        from studio.settings import Settings

        self.settings.set("queue_mode", "banana")
        rebuilt = self.make_page(settings=Settings(path=self.settings_path))
        self.assertEqual(rebuilt.get_mode(), "convert")
        self.assertTrue(rebuilt._mode_buttons["convert"].get_active())


class ApplyPresetTests(_QueuePageTestCase):
    """The Apply Preset body (issue #103, decision D7)."""

    def setUp(self):
        super().setUp()
        from studio import presets

        presets.save_preset(self.preset_dir, "Warm", [LEVELS])
        self.page.set_mode("preset")

    def test_the_summary_counts_kept_unreadable_settings(self):
        """Issue #144: the summary counts the unreadable sidecars kept."""
        from studio.recipe import sidecar_path

        sidecar_path(self.src).write_text("{not json", encoding="utf-8")
        for source in (self.src, self.src2):
            self.page._add_preset_file(str(source))
        results = self.page.apply_preset("Warm", run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        self.assertEqual(
            self.page._preset_summary_label.get_text(),
            "Done — 2 of 2 files saved; 1 settings file(s) this "
            "version could not read kept",
        )
        kept = self.tmp / f"{self.src.name}.lumenosity.unreadable-1.json"
        self.assertEqual(kept.read_text(encoding="utf-8"), "{not json")

    def test_n_files_give_n_renders_and_n_sidecars(self):
        """Three TIFFs in: three renders and three sidecars out."""
        from studio.recipe import sidecar_path

        for source in (self.src, self.src2, self.src3):
            self.page._add_preset_file(str(source))
        results = self.page.apply_preset("Warm", run_sync=True)
        self.assertEqual(len(results), 3)
        self.assertTrue(all(item["ok"] for item in results), results)
        self.assertEqual(
            self.page._preset_summary_label.get_text(),
            "Done — 3 of 3 files saved",
        )
        for source in (self.src, self.src2, self.src3):
            edited = self.tmp / f"{source.stem}_edited.tiff"
            self.assertTrue(edited.is_file())
            self.assertTrue(sidecar_path(source).is_file())
        self.assertEqual(len(list(self.tmp.glob("*_edited.tiff"))), 3)

    def test_stop_between_items_is_honest(self):
        """A stop stops — one real result, the rest never faked."""
        from studio import edit_io
        from studio.recipe import sidecar_path

        real_save = edit_io.save_edit

        def save_then_stop(src, recipe, render_file=None):
            result = real_save(src, recipe, render_file)
            # The user presses Stop as the first file lands: the stop
            # must land between files, never mid-file.
            self.page.request_stop()
            return result

        for source in (self.src, self.src2, self.src3):
            self.page._add_preset_file(str(source))
        with mock.patch("studio.edit_io.save_edit", save_then_stop):
            results = self.page.apply_preset("Warm", run_sync=True)

        self.assertEqual(len(results), 1, "the stop must not fake results")
        self.assertTrue(results[0]["ok"], results[0])
        self.assertEqual(Path(results[0]["path"]), self.src)
        self.assertEqual(
            self.page._preset_summary_label.get_text(),
            "Stopped — 1 of 3 files saved. The file already running finished first.",
        )
        # File one really landed; files two and three were never touched.
        self.assertTrue((self.tmp / "a_edited.tiff").is_file())
        self.assertTrue(sidecar_path(self.src).is_file())
        self.assertFalse((self.tmp / "b_edited.tiff").exists())
        self.assertFalse(sidecar_path(self.src2).exists())
        self.assertFalse((self.tmp / "c_edited.tiff").exists())
        self.assertFalse(sidecar_path(self.src3).exists())

    def test_one_failure_does_not_stop_the_rest(self):
        """A failure on file two is recorded; files one and three save."""
        from studio import edit_io
        from studio.recipe import sidecar_path

        real_save = edit_io.save_edit

        def flaky_save(src, recipe, render_file=None):
            if Path(src) == self.src2:
                return {
                    "ok": False,
                    "render": None,
                    "sidecar": None,
                    "message": "stubbed failure",
                }
            return real_save(src, recipe, render_file)

        for source in (self.src, self.src2, self.src3):
            self.page._add_preset_file(str(source))
        with mock.patch("studio.edit_io.save_edit", flaky_save):
            results = self.page.apply_preset("Warm", run_sync=True)

        self.assertEqual(len(results), 3)
        self.assertEqual(
            [item["ok"] for item in results], [True, False, True]
        )
        self.assertEqual(
            self.page._preset_summary_label.get_text(),
            "Done — 2 of 3 files saved, 1 failed",
        )
        # The failure is a banner with its next step (issue #255).
        self.assertEqual(
            harness.banner_texts(self.page),
            [
                f'Preset "Warm" could not be saved to {self.src2.name}: '
                f"stubbed failure. {self.queue_module.PRESET_FAILED_NEXT_STEP}"
            ],
        )
        self.assertTrue((self.tmp / "a_edited.tiff").is_file())
        self.assertTrue((self.tmp / "c_edited.tiff").is_file())
        self.assertFalse((self.tmp / "b_edited.tiff").exists())
        self.assertTrue(sidecar_path(self.src).is_file())
        self.assertFalse(sidecar_path(self.src2).exists())

    def test_non_tiffs_appear_as_skipped(self):
        """Other files appear in the list as ``Not a TIFF — skipped``."""
        self.page._add_preset_file(str(self.png))
        self.page._add_preset_file(str(self.src))
        self.assertEqual(self.page._preset_queue[0]["tiff"], False)
        self.assertEqual(
            self.page._preset_queue[0]["row"].get_subtitle(),
            "Not a TIFF — skipped",
        )
        results = self.page.apply_preset("Warm", run_sync=True)
        self.assertEqual(len(results), 1)
        self.assertEqual(
            self.page._preset_summary_label.get_text(),
            "Done — 1 of 1 file saved",
        )
        self.assertFalse((self.tmp / "x_edited.tiff").exists())
        self.assertTrue((self.tmp / "a_edited.tiff").exists())

    def test_preset_merges_and_settings_file_replaces(self):
        """Decision D7: a preset merges ops; Settings File… replaces."""
        from studio import presets
        from studio.recipe import (
            Recipe,
            load_sidecar,
            save as save_recipe,
            save_sidecar,
        )

        presets.save_preset(self.preset_dir, "Warm2", [GRAIN])
        # A preset MERGES: the file keeps its levels and gains grain.
        save_sidecar(Recipe(ops=[LEVELS]), self.src)
        self.page._add_preset_file(str(self.src))
        results = self.page.apply_preset("Warm2", run_sync=True)
        self.assertTrue(results[0]["ok"], results[0])
        self.assertEqual(load_sidecar(self.src)["recipe"].ops, [LEVELS, GRAIN])

        # A settings file REPLACES the whole op set (decision D7).
        self.page.clear_preset_list()  # Clear Queue, once confirmed
        save_sidecar(Recipe(ops=[LEVELS]), self.src2)
        settings_file = self.tmp / "settings_recipe.json"
        save_recipe(Recipe(ops=[GRAIN]), settings_file)
        self.page._add_preset_file(str(self.src2))
        results = self.page.apply_settings_file(
            str(settings_file), run_sync=True
        )
        self.assertTrue(results[0]["ok"], results[0])
        self.assertEqual(load_sidecar(self.src2)["recipe"].ops, [GRAIN])
        self.assertEqual(
            self.page._preset_summary_label.get_text(),
            "Done — 1 of 1 file saved",
        )

    def test_settings_file_keeps_each_files_own_strokes(self):
        """Issue #165: Settings File… never copies retouch strokes.

        A's sidecar (levels + A's strokes) applied to B and C: both get
        A's levels; B keeps its own strokes, C gains none, and A's
        sidecar and every source are byte-unchanged.
        """
        from studio.recipe import Recipe, load_sidecar, save_sidecar, sidecar_path

        save_sidecar(Recipe(ops=[RETOUCH_OTHER, LEVELS]), self.src)
        save_sidecar(Recipe(ops=[RETOUCH_OWN, GRAIN]), self.src2)
        settings_file = sidecar_path(self.src)
        settings_bytes = settings_file.read_bytes()
        for source in (self.src2, self.src3):
            self.page._add_preset_file(str(source))
        results = self.page.apply_settings_file(str(settings_file), run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        self.assertEqual(
            load_sidecar(self.src2)["recipe"].ops, [RETOUCH_OWN, LEVELS]
        )
        self.assertEqual(load_sidecar(self.src3)["recipe"].ops, [LEVELS])
        self.assertEqual(settings_file.read_bytes(), settings_bytes)

    def test_hand_written_preset_keeps_each_files_own_strokes(self):
        """Issue #165: Apply Preset never applies a preset's strokes."""
        from studio import presets
        from studio.recipe import Recipe, load_sidecar, save_sidecar

        # save_preset validates but does not filter: like a hand-written file.
        preset_file = presets.save_preset(
            self.preset_dir, "Hand", [RETOUCH_OTHER, LEVELS]
        )
        preset_bytes = preset_file.read_bytes()
        save_sidecar(Recipe(ops=[RETOUCH_OWN, GRAIN]), self.src2)
        for source in (self.src2, self.src3):
            self.page._add_preset_file(str(source))
        results = self.page.apply_preset("Hand", run_sync=True)
        self.assertTrue(all(item["ok"] for item in results), results)
        self.assertEqual(
            load_sidecar(self.src2)["recipe"].ops, [RETOUCH_OWN, LEVELS, GRAIN]
        )
        self.assertEqual(load_sidecar(self.src3)["recipe"].ops, [LEVELS])
        self.assertEqual(preset_file.read_bytes(), preset_bytes)

    @unittest.skipUnless(
        "densitometer" in __import__("studio.ops", fromlist=["REGISTRY"]).REGISTRY,
        "densitometer op not in this build (PR #164)",
    )
    def test_settings_file_keeps_each_files_own_points(self):
        """Issue #165: Settings File… never copies densitometer points."""
        from studio.recipe import Recipe, load_sidecar, save_sidecar, sidecar_path

        own = {"op": "densitometer", "v": 1, "points": [[0.9, 0.9, 1]]}
        other = {"op": "densitometer", "v": 1, "points": [[0.1, 0.2, 3]]}
        save_sidecar(Recipe(ops=[LEVELS, other]), self.src)
        save_sidecar(Recipe(ops=[own]), self.src2)
        self.page._add_preset_file(str(self.src2))
        results = self.page.apply_settings_file(
            str(sidecar_path(self.src)), run_sync=True
        )
        self.assertTrue(results[0]["ok"], results[0])
        ops = load_sidecar(self.src2)["recipe"].ops
        self.assertIn(LEVELS, ops)
        self.assertIn(own, ops)
        self.assertNotIn(other, ops)

    def test_apply_unknown_preset_reports(self):
        """A missing preset fails in a banner (issue #255), never a crash."""
        self.page._add_preset_file(str(self.src))
        self.assertEqual(self.page.apply_preset("Gone", run_sync=True), [])
        [banner] = harness.banner_texts(self.page)
        self.assertIn("not found", banner)
        self.assertTrue(
            banner.endswith(self.queue_module.PRESET_UNREADABLE_NEXT_STEP), banner
        )


class ConvertModeTests(_QueuePageTestCase):
    """Convert mode is today's behaviour, pinned (issue #103)."""

    def test_todays_widgets_and_labels_are_unchanged(self):
        """The Convert body keeps its pre-switcher widgets and strings."""
        page = self.page
        self.assertEqual(page.get_mode(), "convert")
        self.assertEqual(page._run_button.get_label(), "Run Queue")
        self.assertEqual(page._list_stack.get_visible_child_name(), "empty")
        self.assertEqual(page._empty_page.props.title, "Queue is empty")
        self.assertEqual(
            sorted(page._adapter_checks), ["darktable", "minilab", "negpy"]
        )
        self.assertTrue(page._adapter_checks["negpy"].get_active())
        self.assertTrue(page._adapter_checks["darktable"].get_active())
        self.assertFalse(page._run_button.get_sensitive())
        self.assertTrue(page._run_button.get_tooltip_text())

    def test_queue_entry_shape_is_unchanged(self):
        """_add_to_queue keeps the {"path", "status", "result"} contract."""
        self.page._add_to_queue(str(self.src))
        entry = self.page._queue[0]
        self.assertEqual(entry["path"], str(self.src))
        self.assertEqual(entry["status"], "pending")
        self.assertIsNone(entry["result"])
        self.assertIn("row", entry)
        self.assertIn("icon", entry)
        self.assertEqual(self.page._list_stack.get_visible_child_name(), "list")

    def test_run_queue_behaviour_is_unchanged(self):
        """Two files through both default adapters: 2 of 2 files converted."""
        calls = []

        def fake_run(adapter, input_path, out_dir, options):
            calls.append((adapter.name, input_path))
            return SimpleNamespace(exit_code=0, outputs=[], warnings=[])

        self.page._add_to_queue(str(self.src))
        self.page._add_to_queue(str(self.src2))
        self.page._update_run_state()
        self.assertTrue(self.page._run_button.get_sensitive())
        with mock.patch.object(
            self.queue_module, "run_with_recovery", fake_run
        ):
            self.page._run_button.emit("clicked")
            self.assertTrue(wait_until(lambda: not self.page._running))
        self.assertEqual(len(calls), 4)
        self.assertEqual(
            self.page._progress_label.get_text(),
            "Done — 2 of 2 files converted",
        )
        for entry in self.page._queue:
            self.assertEqual(entry["status"], "done")
            self.assertEqual(
                sorted(entry["result"]), ["darktable", "negpy"]
            )
            for info in entry["result"].values():
                self.assertEqual(info["status"], "pass")
                self.assertEqual(info["outputs"], [])
                self.assertEqual(info["warnings"], [])

    def test_escape_stops_between_conversions(self):
        """Escape: the conversion in flight finishes, the rest waits."""
        calls = []

        def fake_run(adapter, input_path, out_dir, options):
            calls.append(input_path)
            if len(calls) == 1:
                self.page.request_stop()  # Escape lands mid-batch
            return SimpleNamespace(exit_code=0, outputs=[], warnings=[])

        self.page._adapter_checks["darktable"].set_active(False)
        self.page._add_to_queue(str(self.src))
        self.page._add_to_queue(str(self.src2))
        self.page._update_run_state()
        with mock.patch.object(
            self.queue_module, "run_with_recovery", fake_run
        ):
            self.page._run_button.emit("clicked")
            self.assertTrue(wait_until(lambda: not self.page._running))
        self.assertEqual(calls, [str(self.src)])
        self.assertEqual(
            self.page._progress_label.get_text(),
            "Stopped — 1 of 2 files converted. "
            "The conversion already running finished first.",
        )
        self.assertEqual(self.page._queue[0]["status"], "done")
        self.assertEqual(self.page._queue[1]["status"], "pending")


class ConvertBookkeepingTests(_QueuePageTestCase):
    """Issue #213: the Convert run's bookkeeping is honest.

    A read-only folder is one file's error, not a hung pane; each run's
    summary counts that run only; a file where nothing passed gets the
    error icon; the run always ends with Run Queue clickable again.
    """

    def run_queue(self, fake_run):
        """Click Run Queue with stub conversions; wait for the end."""
        with mock.patch.object(
            self.queue_module, "run_with_recovery", fake_run
        ):
            self.page._run_button.emit("clicked")
            self.assertTrue(
                wait_until(lambda: not self.page._running),
                "the pane stayed running",
            )

    def icon_of(self, entry):
        return entry["icon"].get_icon_name()

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0,
        "root writes into read-only folders",
    )
    def test_a_read_only_folder_is_that_files_error_and_the_queue_carries_on(self):
        """#213: file 2's folder is read-only — files 1 and 3 still run."""
        from PIL import Image

        locked = self.tmp / "locked"
        locked.mkdir()
        src_locked = locked / "b.tiff"
        Image.new("RGB", (16, 16), (7, 8, 9)).save(src_locked)
        self.bytes_before[src_locked] = src_locked.read_bytes()
        # Cleanups run last-in first-out: unlock, then remove.
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(os.chmod, locked, 0o755)
        os.chmod(locked, 0o555)
        if os.access(locked, os.W_OK):
            self.skipTest("this filesystem ignores folder permissions")

        calls = []

        def fake_run(adapter, input_path, out_dir, options):
            calls.append((adapter.name, input_path))
            return SimpleNamespace(exit_code=0, outputs=[], warnings=[])

        self.page._adapter_checks["darktable"].set_active(False)
        for path in (self.src, src_locked, self.src3):
            self.page._add_to_queue(str(path))
        self.run_queue(fake_run)

        self.assertEqual(
            calls, [("negpy", str(self.src)), ("negpy", str(self.src3))]
        )
        self.assertEqual(
            self.page._progress_label.get_text(),
            "Done — 2 of 3 files converted, 1 failed",
        )
        first, locked_entry, third = self.page._queue
        self.assertEqual(locked_entry["status"], "error")
        info = locked_entry["result"]["negpy"]
        self.assertEqual(info["status"], "error")
        self.assertIn("Permission denied", info["warnings"][0])
        self.assertEqual(self.icon_of(locked_entry), "dialog-error-symbolic")
        self.assertEqual(
            locked_entry["row"].get_subtitle(),
            f"{src_locked} — failed: negpy",
        )
        for entry in (first, third):
            self.assertEqual(entry["status"], "done")
            self.assertEqual(self.icon_of(entry), "emblem-ok-symbolic")
        self.assertTrue(self.page._run_button.get_sensitive())

    def test_a_second_run_counts_only_that_run(self):
        """#213: a rerun with another converter is not "3/2"."""
        def first_run(adapter, input_path, out_dir, options):
            failed = input_path == str(self.src2)
            return SimpleNamespace(
                exit_code=1 if failed else 0, outputs=[], warnings=[]
            )

        def second_run(adapter, input_path, out_dir, options):
            return SimpleNamespace(exit_code=0, outputs=[], warnings=[])

        self.page._adapter_checks["darktable"].set_active(False)
        self.page._add_to_queue(str(self.src))
        self.page._add_to_queue(str(self.src2))
        self.run_queue(first_run)
        self.assertEqual(
            self.page._progress_label.get_text(),
            "Done — 1 of 2 files converted, 1 failed",
        )

        self.page._adapter_checks["negpy"].set_active(False)
        self.page._adapter_checks["minilab"].set_active(True)
        self.run_queue(second_run)

        self.assertEqual(
            self.page._progress_label.get_text(),
            "Done — 2 of 2 files converted",
        )
        for entry in self.page._queue:
            self.assertEqual(sorted(entry["result"]), ["minilab"])
            self.assertEqual(entry["status"], "done")
            self.assertEqual(self.icon_of(entry), "emblem-ok-symbolic")
            # The earlier run's failure no longer shows in the detail.
            self.assertEqual(entry["row"].get_subtitle(), entry["path"])

    def test_failed_files_get_the_error_icon_and_partial_ones_name_the_failure(self):
        """#213: nothing passed → error icon; a partial pass keeps the check."""
        def fake_run(adapter, input_path, out_dir, options):
            passed = input_path == str(self.src2) and adapter.name == "negpy"
            return SimpleNamespace(
                exit_code=0 if passed else 1, outputs=[], warnings=[]
            )

        self.page._add_to_queue(str(self.src))
        self.page._add_to_queue(str(self.src2))
        self.run_queue(fake_run)

        self.assertEqual(
            self.page._progress_label.get_text(),
            "Done — 1 of 2 files converted, 1 failed",
        )
        # Three conversions failed: one banner, with the next step (#255).
        self.assertEqual(
            harness.banner_texts(self.page),
            [f"3 conversions failed. {self.queue_module.CONVERSIONS_FAILED_NEXT_STEP}"],
        )
        all_failed, partial = self.page._queue
        self.assertEqual(all_failed["status"], "error")
        self.assertEqual(self.icon_of(all_failed), "dialog-error-symbolic")
        self.assertEqual(
            all_failed["row"].get_subtitle(),
            f"{self.src} — failed: negpy, darktable",
        )
        self.assertEqual(partial["status"], "done")
        self.assertEqual(self.icon_of(partial), "emblem-ok-symbolic")
        self.assertEqual(
            partial["row"].get_subtitle(), f"{self.src2} — failed: darktable"
        )

    def test_a_failure_detail_shows_a_path_with_markup_characters_verbatim(self):
        """#213: the failure detail is plain text, so ``&`` and ``<`` show.

        As Pango markup, "Rolls & Scans/<3>.tiff" fails to parse and the
        row goes blank (#219); the detail switches markup off instead of
        escaping, so it stays right once #219's plain rows are in.
        """
        from PIL import Image

        folder = self.tmp / "Rolls & Scans"
        folder.mkdir()
        odd = folder / "<3>.tiff"
        Image.new("RGB", (16, 16), (7, 8, 9)).save(odd)
        self.bytes_before[odd] = odd.read_bytes()

        def fake_run(adapter, input_path, out_dir, options):
            return SimpleNamespace(exit_code=1, outputs=[], warnings=[])

        self.page._adapter_checks["darktable"].set_active(False)
        self.page._add_to_queue(str(odd))
        self.run_queue(fake_run)

        (entry,) = self.page._queue
        self.assertEqual(entry["status"], "error")
        self.assertFalse(entry["row"].get_use_markup())
        self.assertEqual(entry["row"].get_subtitle(), f"{odd} — failed: negpy")

    def test_an_unexpected_worker_error_never_leaves_the_pane_running(self):
        """#213: the run always ends — honestly — and Run Queue comes back."""
        calls = []

        def fake_run(adapter, input_path, out_dir, options):
            calls.append(input_path)
            return SimpleNamespace(exit_code=0, outputs=[], warnings=[])

        self.page._adapter_checks["darktable"].set_active(False)
        self.page._add_to_queue(str(self.src))
        self.page._add_to_queue(str(self.src2))
        # A seam for "something outside one conversion broke": the
        # worker looks the converter up before its per-file try.
        del self.page._adapters["negpy"]
        self.run_queue(fake_run)

        self.assertEqual(calls, [])
        # Issue #255: the broken run is a banner with its next step.
        self.assertEqual(
            harness.banner_texts(self.page),
            [
                "The queue failed: KeyError: 'negpy'. "
                + self.queue_module.QUEUE_FAILED_NEXT_STEP
            ],
        )
        self.assertEqual(self.page._progress_label.get_text(), "")
        for entry in self.page._queue:
            self.assertEqual(entry["status"], "pending")
            self.assertEqual(self.icon_of(entry), "content-loading-symbolic")
        self.assertTrue(self.page._run_button.get_sensitive())


class EscapeContractTests(_QueuePageTestCase):
    """``_running`` / ``request_stop()`` keep their meaning (window.py)."""

    def test_request_stop_is_the_panes_one_stop(self):
        """The flag window._on_action_cancel relies on, and no widgets."""
        page = self.page
        page.request_stop()
        self.assertTrue(page._stop_requested)
        self.assertFalse(page._progress_bar.get_visible())
        self.assertFalse(page._preset_progress_bar.get_visible())
        self.assertFalse(page._running)

    def test_running_and_stop_cover_scan_jobs_mode(self):
        """Scan Jobs runs count as running; Escape reaches the view."""
        from studio import jobs

        queue = jobs.JobQueue()
        queue.add(
            jobs.ScanJob(
                name="roll", exposures=[{}], output={"dir": str(self.tmp)}
            )
        )
        page = self.make_page(job_queue=queue)
        page.set_mode("scan")
        view = page._scan_jobs_view
        view.refresh()

        started = threading.Event()
        release = threading.Event()  # never set: a plain 10 ms poll
        seen = []

        def fake_run_jobs(queued, stop_check=None, progress=None):
            started.set()
            while not (stop_check is not None and stop_check()):
                release.wait(0.01)
            seen.append(stop_check is not None and stop_check())
            return [{"ok": False, "stopped": True, "error": None}]

        with mock.patch.object(jobs, "run_jobs", fake_run_jobs):
            view._run_button.emit("clicked")
            self.assertTrue(started.wait(5.0))
            # window._on_action_cancel's was_running sees this.
            self.assertTrue(page._running)
            self.assertTrue(view.is_running())
            page.request_stop()
            self.assertTrue(wait_until(lambda: not page._running))

        self.assertEqual(seen, [True], "the stop must reach the batch")
        self.assertTrue(page._stop_requested)
        self.assertEqual(
            view._summary_label.get_text(),
            "Stopped — 0 of 1 exposure scanned. "
            "The exposure already running finished first.",
        )


if __name__ == "__main__":
    unittest.main()
