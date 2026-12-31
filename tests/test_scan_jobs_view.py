"""Issue #103 (PAR-53): tests for the scan-jobs pane and its wiring.

The scanner is ALWAYS stubbed — ``studio.acquire`` is patched here and
no test in this file may ever touch a real scanner. GUI tests use the
``tests/test_edit_page.py`` skip pattern (skipped without a display).

Layers:

1. ``ScanJobsViewTests`` — the pane: a job added to the shared queue is
   listed, ``Remove`` drops the highlighted job, ``clear`` empties the
   list, ``Run Scan Jobs`` writes the expected files for N stubbed
   exposures, ``Stop`` is honest (it lands between exposures and the
   summary says so), one failing exposure does not stop the rest, and
   a scanner busy with another scan reports the honest sentence from
   ``studio.jobs``. Originals stay byte-identical (byte-compare).
   ``HonestSummaryTests`` (issue #216) — a job whose batch folder
   cannot be created fails alone and the summary counts it; the
   summary says "stopped" only when exposures were skipped, it always
   counts the failures and names the first one with its job and
   exposure number, and the progress line counts exposures
   "processed", failed ones included. Issue #313 — a Stop during any
   pass of a multi-pass exposure lets all its passes scan and merge,
   then lands before the next exposure.

2. ``WorkerThreadTests`` — the threading rule: ``jobs.run_jobs`` runs
   on a daemon thread and EVERY widget update goes through
   ``GLib.idle_add``; the worker thread never calls a widget method.

3. ``AddToScanJobsTests`` — the Preview window's "Add to Scan Jobs"
   button: sensitive only while an exposure is ticked, and it hands
   the main window one ``ScanJob`` snapshot of the ticked exposures
   (later canvas edits never change the queued job).

Issue: https://github.com/NRC2021/densilume/issues/103
Issue: https://github.com/NRC2021/densilume/issues/255 (wording, banners)

Run from the repo root:

    python3 -m unittest tests.test_scan_jobs_view -v
"""

import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: How a Stop between exposures ends the summary (issue #255's wording).
STOPPED_TAIL = ". The exposure already running finished first."


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="scan-jobs-view-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk

    import studio.acquire as acquire_module  # noqa: E402
    import studio.ui.scan_page as scan_module  # noqa: E402
    from studio import jobs  # noqa: E402
    from studio.settings import Settings  # noqa: E402
    from studio.ui.preview_window import PreviewWindow  # noqa: E402
    from studio.ui.scan_jobs_view import (  # noqa: E402
        SCAN_JOBS_FAILED_NEXT_STEP,
        SCANNER_BUSY_NEXT_STEP,
        ScanJobsView,
    )


def wait_until(predicate, timeout=10.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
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
    for name, stub in (
        ("list_scanners", lambda timeout=30: []),
    ):
        probe = mock.patch.object(scan_module, name, stub)
        probe.start()
        test_case.addCleanup(probe.stop)


def make_exposure(**values):
    """An exposure dict exactly as PreviewCanvas.make_exposure builds it."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "multisample": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
    }
    exposure.update(values)
    return exposure


def write_frame_tiff(path) -> Path:
    """A tiny real TIFF standing in for one scan."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 30), (100, 120, 140)).save(path, format="TIFF")
    return path


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for widget-building test classes."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class _ScanJobsTestCase(_DisplayTestCase):
    """Shared stubs and the view fixture — the scanner is never real."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.fail_on_call = None
        self.stop_after_call = None
        self.view = None
        self.queue = None
        for patcher in (
            mock.patch.object(acquire_module, "scan_frame", self.fake_scan_frame),
            mock.patch.object(acquire_module, "scan_frames", self.fake_scan_frames),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        stub_scanner_probes(self)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    # -- stubs ----------------------------------------------------------

    def fake_scan_frame(
        self,
        output_path,
        area_mm,
        brightness=0,
        device=None,
        resolution=400,
        source="Flatbed",
        film_type=None,
        timeout=600,
        *,
        contrast=0,
    ):
        self.scan_calls.append(
            {
                "path": str(output_path),
                "area_mm": tuple(area_mm),
                "brightness": brightness,
                "contrast": contrast,
            }
        )
        if (
            self.stop_after_call is not None
            and len(self.scan_calls) == self.stop_after_call
            and self.view is not None
        ):
            self.view.request_stop()  # the user pressed Stop (thread-safe)
        if (
            self.fail_on_call is not None
            and len(self.scan_calls) == self.fail_on_call
        ):
            raise RuntimeError("scan exploded (stubbed)")
        write_frame_tiff(output_path)
        self.scan_calls[-1]["md5"] = hashlib.md5(
            Path(output_path).read_bytes()
        ).hexdigest()
        return {"exit_code": 0, "output_path": str(output_path)}

    def fake_scan_frames(self, frames_mm, output_pattern, **kwargs):
        # Multi-sampling is exercised end to end by
        # tests.test_preview_window; here it must never fire (and
        # certainly never reach the real scanner).
        raise AssertionError("scan_frames is not expected in these tests")

    # -- fixture --------------------------------------------------------

    def make_view(self, count=3, **output):
        self.queue = jobs.JobQueue()
        self.view = ScanJobsView(settings=None, job_queue=self.queue)
        output.setdefault("dir", str(self.tmp))
        self.queue.add(
            jobs.ScanJob(
                name="roll",
                exposures=[make_exposure(brightness=n) for n in range(count)],
                output=output,
            )
        )
        self.view.refresh()
        return self.view

    @staticmethod
    def row_titles(view):
        titles = []
        row = view._job_list.get_first_child()
        while row is not None:
            titles.append(row.get_title())
            row = row.get_next_sibling()
        return titles


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanJobsViewTests(_ScanJobsTestCase):
    """The job list and an honest run (issue #103)."""

    def test_adding_a_job_lists_it(self):
        view = self.make_view(count=2)
        self.assertEqual(self.row_titles(view), ["roll"])
        row = view._job_list.get_first_child()
        self.assertEqual(row.get_subtitle(), "2 exposures")
        self.assertEqual(view._list_stack.get_visible_child_name(), "list")

    def test_remove_drops_the_highlighted_job(self):
        view = self.make_view(count=1)
        row = view._job_list.get_first_child()
        self.assertEqual(row.get_subtitle(), "1 exposure")
        view._job_list.select_row(row)
        view._remove_button.emit("clicked")
        self.assertEqual(self.queue.list(), [])
        self.assertIsNone(view._job_list.get_first_child())
        self.assertEqual(view._list_stack.get_visible_child_name(), "empty")

    def test_clear_empties_the_list(self):
        view = self.make_view(count=1)
        self.queue.add(
            jobs.ScanJob(
                name="second",
                exposures=[make_exposure()],
                output={"dir": str(self.tmp)},
            )
        )
        view.refresh()
        self.assertEqual(self.row_titles(view), ["roll", "second"])
        self.queue.clear()
        view.refresh()
        self.assertEqual(self.row_titles(view), [])
        self.assertEqual(view._list_stack.get_visible_child_name(), "empty")

    def test_run_scan_jobs_produces_the_expected_files(self):
        view = self.make_view(count=3)
        view._run_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not view._running))

        self.assertEqual(
            sorted(path.name for path in self.tmp.glob("*.tiff")),
            [
                "roll_exposure01.tiff",
                "roll_exposure02.tiff",
                "roll_exposure03.tiff",
            ],
        )
        self.assertEqual(
            view._summary_label.get_text(),
            "Done — 3 of 3 exposures scanned",
        )
        self.assertFalse(view._progress_bar.get_visible())
        # Originals are sacred: the captures stay byte-identical to
        # what the stub wrote (byte-compare, house rule).
        for call in self.scan_calls:
            self.assertEqual(
                hashlib.md5(Path(call["path"]).read_bytes()).hexdigest(),
                call["md5"],
            )

    def test_stop_is_honest_between_exposures(self):
        view = self.make_view(count=3)
        self.stop_after_call = 1
        view._run_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not view._running))

        self.assertEqual(
            [path.name for path in sorted(self.tmp.glob("*.tiff"))],
            ["roll_exposure01.tiff"],
        )
        self.assertEqual(len(self.scan_calls), 1)
        self.assertEqual(
            view._summary_label.get_text(),
            "Stopped — 1 of 3 exposures scanned" + STOPPED_TAIL,
        )

    def test_one_failing_exposure_does_not_stop_the_rest(self):
        view = self.make_view(count=3)
        self.fail_on_call = 2
        view._run_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not view._running))

        self.assertEqual(
            [path.name for path in sorted(self.tmp.glob("*.tiff"))],
            ["roll_exposure01.tiff", "roll_exposure03.tiff"],
        )
        self.assertEqual(
            view._summary_label.get_text(),
            "Done — 2 of 3 exposures scanned, 1 failed",
        )
        # The first failure, with its job and exposure, is the banner's
        # problem (issues #216, #255).
        self.assertEqual(
            harness.banner_texts(view),
            [
                "roll, exposure 2 failed: scan exploded (stubbed). "
                + SCAN_JOBS_FAILED_NEXT_STEP
            ],
        )

    def test_a_busy_scanner_reports_the_honest_sentence(self):
        view = self.make_view(count=1)
        self.assertTrue(jobs.SCANNER_LOCK.acquire(blocking=False))
        try:
            view._run_button.emit("clicked")
            self.assertTrue(wait_until(lambda: not view._running))
        finally:
            jobs.SCANNER_LOCK.release()
        self.assertEqual(
            harness.banner_texts(view),
            [f"{jobs.SCANNER_BUSY_ERROR}. {SCANNER_BUSY_NEXT_STEP}"],
        )
        self.assertEqual(view._summary_label.get_text(), "")
        self.assertEqual(self.scan_calls, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class HonestSummaryTests(_ScanJobsTestCase):
    """Issue #216: the summary counts every exposure and every failure."""

    def test_an_unwritable_batch_folder_does_not_end_the_run(self):
        blocker = self.tmp / "unplugged"
        blocker.write_bytes(b"not a folder")
        view = self.make_view(count=2, dir=str(self.tmp / "one"))
        self.queue.add(
            jobs.ScanJob(
                name="second",
                exposures=[make_exposure(), make_exposure()],
                output={"dir": str(blocker / "batch"), "batch_name": "roll"},
            )
        )
        self.queue.add(
            jobs.ScanJob(
                name="third",
                exposures=[make_exposure(), make_exposure()],
                output={"dir": str(self.tmp / "three")},
            )
        )
        view.refresh()
        view._run_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not view._running))

        self.assertEqual(len(self.scan_calls), 4)
        self.assertEqual(
            sorted(path.name for path in (self.tmp / "one").glob("*.tiff")),
            ["roll_exposure01.tiff", "roll_exposure02.tiff"],
        )
        self.assertEqual(
            sorted(path.name for path in (self.tmp / "three").glob("*.tiff")),
            ["third_exposure01.tiff", "third_exposure02.tiff"],
        )
        self.assertEqual(
            view._summary_label.get_text(),
            "Done — 4 of 6 exposures scanned, 2 failed",
        )
        [banner] = harness.banner_texts(view)
        self.assertTrue(
            banner.startswith("second, exposure 1 failed: output folder not ready: "),
            banner,
        )
        self.assertIn(str(blocker), banner)

    def test_stop_during_the_last_exposure_reports_finished(self):
        view = self.make_view(count=3)
        self.fail_on_call = 2
        self.stop_after_call = 3  # Stop pressed while the last one scans
        view._run_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not view._running))

        self.assertEqual(len(self.scan_calls), 3)
        self.assertEqual(
            view._summary_label.get_text(),
            "Done — 2 of 3 exposures scanned, 1 failed",
        )
        self.assertEqual(
            harness.banner_texts(view),
            [
                "roll, exposure 2 failed: scan exploded (stubbed). "
                + SCAN_JOBS_FAILED_NEXT_STEP
            ],
        )

    def test_a_real_stop_still_counts_the_failures(self):
        view = self.make_view(count=3)
        self.fail_on_call = 1
        self.stop_after_call = 2
        view._run_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not view._running))

        self.assertEqual(len(self.scan_calls), 2)
        self.assertEqual(
            view._summary_label.get_text(),
            "Stopped — 1 of 3 exposures scanned, 1 failed" + STOPPED_TAIL,
        )
        self.assertEqual(
            harness.banner_texts(view),
            [
                "roll, exposure 1 failed: scan exploded (stubbed). "
                + SCAN_JOBS_FAILED_NEXT_STEP
            ],
        )

    def test_the_summary_says_why_a_blocked_job_failed(self):
        """Issue #216: a lone blocked job's summary names the cause."""
        blocker = self.tmp / "unplugged"
        blocker.write_bytes(b"not a folder")
        view = self.make_view(
            count=2, dir=str(blocker / "batch"), batch_name="roll"
        )
        view._run_button.emit("clicked")
        self.assertTrue(wait_until(lambda: not view._running))

        self.assertEqual(self.scan_calls, [])
        self.assertEqual(
            view._summary_label.get_text(),
            "Done — 0 of 2 exposures scanned, 2 failed",
        )
        [banner] = harness.banner_texts(view)
        self.assertTrue(
            banner.startswith("roll, exposure 1 failed: output folder not ready: "),
            banner,
        )
        self.assertIn(str(blocker), banner)
        self.assertEqual(blocker.read_bytes(), b"not a folder")

    def run_multi_pass_view(self, count, stop_after_call):
        """Run ``count`` two-pass exposures, pressing Stop on one scan call."""
        self.queue = jobs.JobQueue()
        view = self.view = ScanJobsView(settings=None, job_queue=self.queue)
        self.queue.add(
            jobs.ScanJob(
                name="roll",
                exposures=[make_exposure(multipass=40) for _ in range(count)],
                output={"dir": str(self.tmp)},
            )
        )
        view.refresh()
        self.stop_after_call = stop_after_call
        with mock.patch.object(
            jobs.hdr,
            "merge_passes",
            lambda paths, target: (
                shutil.copyfile(paths[0], target) and {"success": True}
            ),
        ):
            view._run_button.emit("clicked")
            self.assertTrue(wait_until(lambda: not view._running))
        return view

    def assert_merged(self, stem):
        """Both passes and the merged exposure are on disk."""
        for suffix in ("_p1.tiff", "_p2.tiff", ".tiff"):
            self.assertTrue((self.tmp / f"{stem}{suffix}").is_file(), suffix)

    def test_stop_during_pass_one_of_the_last_exposure_lets_it_finish(self):
        """Issue #313: a multi-pass exposure in progress finishes.

        Stop pressed during the first pass of the LAST exposure: its
        second pass still scans and the passes merge, so nothing was
        left unscanned and the summary says "finished" (#216's rule).
        """
        view = self.run_multi_pass_view(count=2, stop_after_call=3)
        self.assertEqual(len(self.scan_calls), 4)
        self.assertEqual(
            view._summary_label.get_text(),
            "Done — 2 of 2 exposures scanned",
        )
        self.assert_merged("roll_exposure02")

    def test_stop_during_pass_one_finishes_the_exposure_then_stops(self):
        """Issue #313: pass 2 and the merge run, then the run stops."""
        view = self.run_multi_pass_view(count=2, stop_after_call=1)
        self.assertEqual(len(self.scan_calls), 2)
        self.assertEqual(
            view._summary_label.get_text(),
            "Stopped — 1 of 2 exposures scanned" + STOPPED_TAIL,
        )
        self.assert_merged("roll_exposure01")
        self.assertEqual(list(self.tmp.glob("roll_exposure02*")), [])

    def test_stop_during_the_last_pass_stops_before_the_next_exposure(self):
        """Issue #313: Stop during pass 2 lands before exposure 2."""
        view = self.run_multi_pass_view(count=2, stop_after_call=2)
        self.assertEqual(len(self.scan_calls), 2)
        self.assertEqual(
            view._summary_label.get_text(),
            "Stopped — 1 of 2 exposures scanned" + STOPPED_TAIL,
        )
        self.assert_merged("roll_exposure01")
        self.assertEqual(list(self.tmp.glob("roll_exposure02*")), [])

    def test_the_progress_line_counts_exposures_processed(self):
        """Issues #216, #255: a failed exposure is counted, never as scanned."""
        view = self.make_view(count=3)
        view._set_progress(1, 3, {"ok": True})
        view._set_progress(2, 3, {"ok": False, "error": "scan exploded"})
        self.assertEqual(
            view._summary_label.get_text(), "1 of 3 exposures scanned, 1 failed…"
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WorkerThreadTests(_ScanJobsTestCase):
    """The threading rule (issue #103): idle_add or it did not happen."""

    def test_every_widget_update_goes_through_idle_add(self):
        view = self.make_view(count=2)
        idle_threads = []
        mutation_threads = []
        main_thread = threading.get_ident()
        real_idle_add = GLib.idle_add

        def recording_idle_add(function, *args, **kwargs):
            idle_threads.append(threading.get_ident())
            return real_idle_add(function, *args, **kwargs)

        originals = {
            "set_text": Gtk.Label.set_text,
            "set_fraction": Gtk.ProgressBar.set_fraction,
            "set_visible": Gtk.ProgressBar.set_visible,
            "set_sensitive": Gtk.Widget.set_sensitive,
        }

        def track(original):
            def wrapper(widget, *args, **kwargs):
                mutation_threads.append(threading.get_ident())
                return original(widget, *args, **kwargs)

            return wrapper

        with mock.patch.object(GLib, "idle_add", recording_idle_add), mock.patch.object(
            Gtk.Label, "set_text", track(originals["set_text"])
        ), mock.patch.object(
            Gtk.ProgressBar, "set_fraction", track(originals["set_fraction"])
        ), mock.patch.object(
            Gtk.ProgressBar, "set_visible", track(originals["set_visible"])
        ), mock.patch.object(
            Gtk.Widget, "set_sensitive", track(originals["set_sensitive"])
        ):
            view._run_button.emit("clicked")
            self.assertTrue(view._running)
            self.assertTrue(wait_until(lambda: not view._running))

        # Two progress updates and the finish, at least.
        self.assertGreaterEqual(len(idle_threads), 3)
        self.assertTrue(
            any(thread != main_thread for thread in idle_threads),
            "the worker thread never queued a UI update through idle_add",
        )
        self.assertTrue(mutation_threads)
        self.assertEqual(
            {thread for thread in mutation_threads},
            {main_thread},
            "a widget was mutated outside the main thread",
        )
        self.assertEqual(
            view._summary_label.get_text(),
            "Done — 2 of 2 exposures scanned",
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AddToScanJobsTests(_DisplayTestCase):
    """The Preview window's "Add to Scan Jobs" button (issue #103)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self._windows = []
        stub_scanner_probes(self)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def tearDown(self):
        for window in self._windows:
            window.destroy()

    class FakeRoot(Gtk.Window if GTK_AVAILABLE else object):
        """The main window's seam, exactly like the on_scan_complete fakes."""

        def __init__(self):
            super().__init__()
            self.jobs = []

        def add_scan_job(self, job):
            self.jobs.append(job)

    def make_window(self, **scan_config):
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        config = {
            "resolution": 800,
            "source": "Transparency Unit",
            "film_type": "Negative Film",
            "depth_id": "16",
            "output_path": str(self.tmp / "roll.tiff"),
            "batch_name": "",
        }
        config.update(scan_config)
        window.set_scan_config(config)
        window._canvas.set_preview(None, (600, 300), (150.0, 150.0))
        return window

    def test_the_button_is_sensitive_only_while_an_exposure_is_ticked(self):
        window = self.make_window()
        button = window._add_to_scan_jobs_button
        self.assertFalse(button.get_sensitive())

        index = window._canvas.add_exposure_px((10.0, 10.0, 110.0, 110.0))
        self.assertTrue(button.get_sensitive())

        check = window._exposure_rows[index]["check"]
        check.set_active(False)  # the real tick box, its toggled handler
        self.assertFalse(button.get_sensitive())
        check.set_active(True)
        self.assertTrue(button.get_sensitive())

        window._canvas.remove_exposure(index)
        self.assertFalse(button.get_sensitive())

    def test_the_button_hands_over_one_job_snapshot(self):
        root = self.FakeRoot()
        self._windows.append(root)
        window = self.make_window()
        window.set_transient_for(root)

        first = window._canvas.add_exposure_px((0.0, 0.0, 100.0, 100.0))
        second = window._canvas.add_exposure_px((120.0, 0.0, 220.0, 100.0))
        window._canvas.exposures[first].update({"checked": True, "brightness": 7})
        window._canvas.exposures[second].update({"checked": False})

        window._add_to_scan_jobs_button.emit("clicked")

        self.assertEqual(len(root.jobs), 1)
        job = root.jobs[0]
        self.assertIsInstance(job, jobs.ScanJob)
        self.assertEqual(job.name, "roll")
        self.assertEqual(len(job.exposures), 1)
        self.assertEqual(job.exposures[0]["brightness"], 7)
        self.assertEqual(job.output["dir"], str(self.tmp))
        self.assertEqual(job.output["depth"], "16")
        self.assertEqual(job.output["batch_name"], "")
        self.assertEqual(job.output["resolution"], 800)
        self.assertEqual(job.output["source"], "Transparency Unit")
        self.assertEqual(job.output["film_type"], "Negative Film")

        # A SNAPSHOT: later canvas edits never change the queued job.
        window._canvas.exposures[first]["brightness"] = 99
        self.assertEqual(job.exposures[0]["brightness"], 7)

    def test_a_named_batch_lands_in_its_own_folder(self):
        root = self.FakeRoot()
        self._windows.append(root)
        window = self.make_window(batch_name="Band 2026")
        window.set_transient_for(root)
        window._canvas.add_exposure_px((0.0, 0.0, 100.0, 100.0))

        window._add_to_scan_jobs_button.emit("clicked")

        self.assertEqual(len(root.jobs), 1)
        job = root.jobs[0]
        self.assertEqual(job.name, "Band-2026")
        self.assertEqual(job.output["dir"], str(self.tmp / "Band-2026"))
        self.assertEqual(job.output["batch_name"], "Band-2026")

    def test_without_a_main_window_the_button_is_a_no_op(self):
        window = self.make_window()
        window._canvas.add_exposure_px((0.0, 0.0, 100.0, 100.0))
        window._add_to_scan_jobs_button.emit("clicked")  # no crash


if __name__ == "__main__":
    unittest.main()
