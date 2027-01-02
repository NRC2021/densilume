"""What the main window's status bar shows (issue #257, Block 9).

The status bar along the bottom of the window shows the scanner's light
with the Scan page's own words (River R8) and the newest running job's
sentence, or ``No jobs running``. The panes never touch the bar: they
report through ``kit.report_scanner`` and ``kit.report_activity``, the
window writes the session, and the bar follows the session.

- ``ReportHostTests``: the two reports find the main window the way a
  toast does, through parents and transient parents; a pane on its own
  drops them; the kit's run kinds are the session's.
- ``ScannerLightTests``: no scanner gives the error light and "No scanner
  detected"; a ready scanner gives the ok light, the Scan page's words
  and the device in the tooltip; a Refresh shows ``Checking…`` until the
  check answers.
- ``RunningJobsTests``: each long run shows the sentence it already
  shows in its pane while it runs, then leaves the bar: a Convert run
  ("N of 5 converters finished…"), Start Scan (``Scanning…`` on the
  light), converting selected frames, Edit's ``Apply Preset to All
  Files…``, ``Export Archive``, Run Queue and Run Scan Jobs (Luz,
  2027-01-01, change 4). Cutting the frames out first is reported to
  the session too, but it runs in one loop on the GTK thread, so the
  bar is never drawn with its sentence: the test checks the report, not
  the screen.

Probes, converters, scans, exports and scan jobs are stubbed; no
scanner, converter tool or real settings file is touched, and no window
is presented. GUI tests skip without a display.

Issue: https://github.com/NRC2021/densilume/issues/257

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_status_bar -v
"""

import sys
import threading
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

GTK_AVAILABLE = window_support.GTK_AVAILABLE

#: What a healthy V550 looks like to the stubbed scanner probe.
HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041", model="Epson Perfection V550 Photo"
)
READY_WORDS = "Epson Perfection V550 — Ready"
NO_JOBS = "No jobs running"
LEVELS = {"op": "levels", "v": 1, "black": 10, "mid": 1.0, "white": 240}


def passing_run(adapter, input_path, out_dir, options=None):
    """A converter run that passes and writes nothing."""
    return SimpleNamespace(
        exit_code=0, outputs=[], warnings=[], image_stats={}, duration_seconds=0.1
    )


class Gate:
    """Holds a stubbed run until the test lets it go."""

    def __init__(self, test_case):
        self.started = threading.Event()
        self.release = threading.Event()
        test_case.addCleanup(self.release.set)  # never leave a worker blocked

    def wait(self):
        self.started.set()
        if not self.release.wait(10):
            raise RuntimeError("the test never let the run go")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ReportHostTests(unittest.TestCase):
    """The reports reach the main window the way toasts do."""

    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def test_a_report_reaches_the_host_through_parents_and_transient_parents(self):
        from studio.ui import kit

        calls = []

        class Host(self.Gtk.Window):
            def report_scanner(self, state, words, detail=""):
                calls.append(("scanner", state, words, detail))

            def report_activity(self, key, kind, text, running):
                calls.append(("activity", key, kind, text, running))

        host = Host()
        self.addCleanup(host.destroy)
        inner = self.Gtk.Button()
        box = self.Gtk.Box()
        box.append(inner)
        host.set_child(box)
        kit.report_scanner(inner, kit.LIGHT_OK, "Ready", "Device: x")
        other = self.Gtk.Window()  # like the Preview window
        self.addCleanup(other.destroy)
        other.set_transient_for(host)
        other_button = self.Gtk.Button()
        other.set_child(other_button)
        kit.report_activity(other_button, "test scan", kit.ACTIVITY_SCANNER, "Test…", True)
        self.assertEqual(
            calls,
            [
                ("scanner", kit.LIGHT_OK, "Ready", "Device: x"),
                ("activity", "test scan", kit.ACTIVITY_SCANNER, "Test…", True),
            ],
        )
        # A pane built on its own has no host: nothing happens.
        kit.report_scanner(self.Gtk.Button(), kit.LIGHT_ERROR, "No scanner detected")
        kit.report_activity(self.Gtk.Button(), "x", kit.ACTIVITY_WORK, "y", True)
        self.assertEqual(len(calls), 2)

    def test_the_run_kinds_are_the_sessions(self):
        from studio import session
        from studio.ui import kit

        self.assertEqual(kit.ACTIVITY_SCANNER, session.KIND_SCANNER)
        self.assertEqual(kit.ACTIVITY_WORK, session.KIND_WORK)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class _StatusBarCase(unittest.TestCase):
    """The real window with stubbed probes, and its status bar."""

    @classmethod
    def setUpClass(cls):
        cls.Gtk = window_support.require_display()

    def setUp(self):
        self.tmp = window_support.isolate(self, prefix="pn-status-bar-")

    def make_window(self, scanners=()):
        from studio.ui.shell.status_bar import StatusBar

        window = window_support.build_window(self, self.tmp, scanners=scanners)
        harness.finish_work_before_cleanup(self)
        self.bar = harness.find_instance(window, StatusBar)
        self.light = self.bar.get_scanner_light()
        # Every sentence the bar's jobs line is given, in order.
        self.sentences = []
        window.session.listen(
            "activities",
            lambda runs: self.sentences.append(runs[-1].text if runs else NO_JOBS),
        )
        return window

    def light_name(self):
        return harness.accessible_name(self.light.get_light())

    def wait_for_jobs_text(self, text, timeout=10.0):
        self.assertTrue(
            harness.wait_until(lambda: self.bar.get_jobs_text() == text, timeout=timeout),
            f"the jobs line never said {text!r}; it says {self.bar.get_jobs_text()!r}",
        )

    def choose_in_dialog(self, control, *paths):
        with file_dialog_support.fake_file_dialogs() as dialogs:
            harness.click(control)
        dialogs.last.choose(*paths)
        harness.wait_idle()


class ScannerLightTests(_StatusBarCase):
    """The light uses the Scan page's words, the detail in its tooltip."""

    def test_no_scanner_gives_the_error_light_and_the_scan_page_words(self):
        self.make_window(scanners=())
        self.assertEqual(self.light_name(), "Scanner: No scanner detected")
        self.assertIn("error", self.light.get_light().get_css_classes())
        self.assertEqual(
            self.light.get_tooltip_text(),
            "No scanner detected\nConnect the V550, power it on, and click Refresh.",
        )
        self.assertEqual(self.bar.get_jobs_text(), NO_JOBS)

    def test_a_ready_scanner_turns_the_light_on_with_its_words(self):
        self.make_window(scanners=[HEALTHY_SCANNER])
        self.assertEqual(self.light_name(), f"Scanner: {READY_WORDS}")
        self.assertIn("success", self.light.get_light().get_css_classes())
        self.assertEqual(
            self.light.get_tooltip_text(),
            f"{READY_WORDS}\nDevice: {HEALTHY_SCANNER.device_name}",
        )

    def test_refresh_shows_checking_until_the_check_answers(self):
        import studio.ui.scan_page as scan_module
        from studio.ui.scan_page import ScanPage

        window = self.make_window(scanners=[HEALTHY_SCANNER])
        scan = window_support.show_home(window, ScanPage)
        gate = Gate(self)

        def slow_probe(timeout=30):
            gate.wait()
            return []

        with mock.patch.object(scan_module, "list_scanners", slow_probe):
            harness.click(harness.find_labelled(scan, "button", "Refresh"))
            self.assertTrue(gate.started.wait(10))
            self.assertEqual(self.light_name(), "Scanner: Checking…")
            self.assertIn("dim-label", self.light.get_light().get_css_classes())
            gate.release.set()
            self.assertTrue(
                harness.wait_until(
                    lambda: self.light_name() == "Scanner: No scanner detected"
                ),
                self.light_name(),
            )


class RunningJobsTests(_StatusBarCase):
    """Each long run shows its own sentence while it runs, then leaves."""

    def test_a_convert_run_shows_its_sentence_then_no_jobs_running(self):
        import studio.ui.convert_page as convert_module
        from studio.ui.convert_page import ConvertPage

        gate = Gate(self)

        def gated(adapter, input_path, out_dir, options=None):
            gate.wait()
            return passing_run(adapter, input_path, out_dir, options)

        window = self.make_window()
        convert = window_support.show_home(window, ConvertPage)
        scan = window_support.write_tiff(self.tmp, "scan.tif")
        convert.set_input_path(str(scan))
        with mock.patch.object(convert_module, "run_with_recovery", side_effect=gated):
            harness.click(harness.find(convert, "button", "Convert"))
            self.assertEqual(self.bar.get_jobs_text(), "0 of 5 converters finished…")
            gate.release.set()
            self.wait_for_jobs_text(NO_JOBS)
        self.assertTrue(harness.shows_text(convert, "Done — 5 of 5 converters finished"))
        self.assertIn("4 of 5 converters finished…", self.sentences)
        self.assertNotIn("Done — 5 of 5 converters finished", self.sentences)

    def test_a_scan_shows_scanning_on_the_light_then_the_light_comes_back(self):
        import studio.acquire as acquire_module
        import studio.ui.scan_page as scan_module
        from studio.ui.scan_page import ScanPage

        gate = Gate(self)

        def slow_scan(output_path, **_kwargs):
            gate.wait()
            raise acquire_module.AcquisitionError("lamp error")

        window = self.make_window(scanners=[HEALTHY_SCANNER])
        scan = window_support.show_home(window, ScanPage)
        self.choose_in_dialog(harness.find(scan, "list-item", "Save to…"), self.tmp / "roll.tiff")
        with mock.patch.object(scan_module, "scan_8bit", slow_scan):
            harness.click(harness.find_labelled(scan, "button", "Start Scan"))
            self.assertTrue(gate.started.wait(10))
            self.assertEqual(self.light_name(), "Scanner: Scanning…")
            self.assertEqual(self.bar.get_jobs_text(), "Scanning…")
            gate.release.set()
            self.wait_for_jobs_text(NO_JOBS)
        self.assertEqual(self.light_name(), f"Scanner: {READY_WORDS}")

    def test_cutting_out_frames_and_converting_them_show_their_sentences(self):
        """Cutting out frames reports its sentence; the conversions show theirs.

        ``self.sentences`` records what reaches the session, the bar's
        source. The conversions run on worker threads, so the bar shows
        their "N of 10 conversions finished…" line. Cutting the frames
        out runs in one loop on the GTK thread before them: its "0 of 2
        frames extracted…" is reported (checked here) but the main loop
        never runs until the loop ends, so the bar is never drawn with
        it. This test does not claim a person sees that line.
        """
        import studio.ui.convert_page as convert_module
        from studio.ui.convert_page import ConvertPage

        window = self.make_window()
        convert = window_support.show_home(window, ConvertPage)
        window.on_scan_complete(str(window_support.write_tiff(self.tmp, "strip.tif")))
        frames = {
            "frames": [
                {"x0": 0, "y0": 0, "x1": 40, "y1": 64},
                {"x0": 48, "y0": 0, "x1": 96, "y1": 64},
            ],
            "axis": "horizontal",
        }
        with mock.patch.object(convert_module, "detect_frames", lambda *_a, **_k: frames):
            harness.click(window_support.showing(convert, "list-item", "Detect frames"))
        harness.wait_idle()
        with mock.patch.object(convert_module, "run_with_recovery", side_effect=passing_run):
            harness.click(harness.find(convert, "button", "Convert Selected Frames"))
            self.wait_for_jobs_text(NO_JOBS)
        self.assertEqual(self.sentences[0], "0 of 2 frames extracted…")
        self.assertIn("0 of 10 conversions finished…", self.sentences)
        self.assertEqual(self.sentences[-1], NO_JOBS)

    def test_apply_preset_to_all_files_shows_its_sentence(self):
        from studio import presets
        from studio.ui.edit_page import EditPage

        presets.save_preset(presets.default_presets_dir(), "Warm", [LEVELS])
        window = self.make_window()
        files = [str(window_support.write_tiff(self.tmp, f"f{n}.tif")) for n in (1, 2)]
        self.assertEqual(window.open_in_develop(files), 2)
        edit = window_support.show_home(window, EditPage)
        harness.wait_idle()
        results = edit.apply_preset_to_all("Warm", run_sync=True)
        self.assertEqual([item.get("ok") for item in results], [True, True])
        harness.wait_idle()
        self.assertEqual(self.sentences[0], "0 of 2 files saved…")
        self.assertEqual(self.sentences[-1], NO_JOBS)
        self.assertEqual(self.bar.get_jobs_text(), NO_JOBS)

    def test_export_archive_shows_exporting(self):
        from studio.ui.export_page import ExportPage

        gate = Gate(self)

        def slow_export(*_args, **_kwargs):
            gate.wait()
            raise OSError("No space left on device")

        window = self.make_window()
        export = window_support.show_home(window, ExportPage)
        scan = window_support.write_tiff(self.tmp, "scan.tiff")
        positive = window_support.write_tiff(self.tmp, "positive.tiff")
        export.set_export_data(str(scan), str(positive), {})
        (self.tmp / "archives").mkdir()
        self.choose_in_dialog(
            harness.find(export, "list-item", "Choose destination…"), self.tmp / "archives"
        )
        with mock.patch("studio.export.export_scan", side_effect=slow_export):
            harness.click(harness.find_labelled(export, "button", "Export Archive"))
            self.assertTrue(gate.started.wait(10))
            self.assertEqual(self.bar.get_jobs_text(), "Exporting…")
            gate.release.set()
            self.wait_for_jobs_text(NO_JOBS)

    def test_run_queue_shows_its_sentence(self):
        import studio.ui.queue_page as queue_module
        from studio.ui.queue_page import QueuePage

        window = self.make_window()
        files = [str(window_support.write_tiff(self.tmp, f"q{n}.tif")) for n in (1, 2)]
        window.handle_opened_files(files)
        queue = harness.find_instance(window, QueuePage)
        with mock.patch.object(queue_module, "run_with_recovery", side_effect=passing_run):
            harness.click(harness.find(queue, "button", "Run Queue"))
            self.assertEqual(self.bar.get_jobs_text(), "0 of 2 files converted…")
            self.wait_for_jobs_text(NO_JOBS)
        self.assertEqual(self.sentences[0], "0 of 2 files converted…")

    def test_run_scan_jobs_shows_scanning_on_the_light(self):
        from studio import jobs
        from studio.ui.queue_page import QueuePage
        from studio.ui.scan_jobs_view import ScanJobsView

        gate = Gate(self)

        def slow_run_jobs(queued, stop_check=None, progress=None):
            gate.wait()
            return [{"ok": True, "path": str(self.tmp / "roll_001.tiff")}]

        window = self.make_window(scanners=[HEALTHY_SCANNER])
        window.add_scan_job(
            jobs.ScanJob(
                name="roll",
                exposures=[dict(checked=True, mm=(0.0, 0.0, 12.7, 12.7))],
                output={"dir": str(self.tmp)},
            )
        )
        queue = window_support.show_home(window, QueuePage)
        harness.toggle(harness.find(queue, "toggle-button", "Scan Jobs mode"), True)
        # The list refreshes when it is mapped; a test window never maps.
        harness.find_instance(queue, ScanJobsView).refresh()
        with mock.patch.object(jobs, "run_jobs", slow_run_jobs):
            harness.click(harness.find(queue, "button", "Run Scan Jobs"))
            self.assertTrue(gate.started.wait(10))
            self.assertEqual(self.light_name(), "Scanner: Scanning…")
            self.assertEqual(self.bar.get_jobs_text(), "0 of 1 exposure scanned…")
            gate.release.set()
            self.wait_for_jobs_text(NO_JOBS)
        self.assertEqual(self.light_name(), f"Scanner: {READY_WORDS}")


if __name__ == "__main__":
    unittest.main()
