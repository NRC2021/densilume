"""Issue #176 — the startup-checks service behind the loading overlay.

Headless tests of ``studio/startup.py`` (stdlib only, no GTK): the
checks run in parallel on worker threads, report "started" then exactly
one final event each, never raise, and are cut off by their deadline.
Also the message wording, the one-``scanimage -L`` scanner result and
the one-probe-per-name converter check. No test touches the scanner or
an installed converter: ``subprocess.run`` and the adapters are stubbed.

Issue: https://github.com/NRC2021/densilume/issues/176

Run from the repo root:

    python3 -m unittest tests.test_startup -v
"""

import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import acquire, startup  # noqa: E402
from studio.acquire import ScannerInfo  # noqa: E402

V550 = ScannerInfo("epkowa:interpreter:001:041", "Epson Perfection V550 Photo", "epkowa")
UNKNOWN_V550 = ScannerInfo("epkowa:interpreter:001:041", "Epson V550 unknown model", "epkowa")


class EventRecorder:
    """Thread-safe report callback that records every event."""

    def __init__(self):
        self._lock = threading.Lock()
        self.events = []
        self.threads = []

    def __call__(self, event):
        with self._lock:
            self.events.append(event)
            self.threads.append(threading.current_thread())

    def wait_for_final_events(self, count, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                finals = [e for e in self.events if e.kind != startup.EVENT_STARTED]
            if len(finals) >= count:
                return finals
            time.sleep(0.005)
        return [e for e in self.events if e.kind != startup.EVENT_STARTED]


def make_check(check_id, probe, describe=str, label=None):
    return startup.StartupCheck(
        check_id=check_id,
        label=label or check_id.title(),
        started_text=f"Checking {check_id}…",
        probe=probe,
        describe=describe,
    )


class StartupChecksTests(unittest.TestCase):
    """The service: parallel, ordered events, never raises, deadline."""

    def test_started_events_come_first_from_the_calling_thread(self):
        """start() reports every "started" event before returning."""
        release = threading.Event()
        self.addCleanup(release.set)
        recorder = EventRecorder()
        checks = startup.StartupChecks(
            [make_check("a", lambda: release.wait(5)), make_check("b", lambda: release.wait(5))],
            report=recorder,
        )
        checks.start()
        self.assertEqual(
            [(e.check_id, e.kind, e.text) for e in recorder.events],
            [("a", "started", "Checking a…"), ("b", "started", "Checking b…")],
        )
        self.assertTrue(all(t is threading.main_thread() for t in recorder.threads))
        self.assertFalse(checks.is_complete())

    def test_probes_run_off_the_calling_thread_and_in_parallel(self):
        """Both probes are running at the same time, neither on the main thread."""
        both_running = threading.Barrier(2, timeout=5)
        probe_threads = []

        def probe():
            probe_threads.append(threading.current_thread())
            both_running.wait()  # deadlocks (BrokenBarrierError) if run one after the other
            return "done"

        recorder = EventRecorder()
        checks = startup.StartupChecks(
            [make_check("a", probe), make_check("b", probe)], report=recorder
        )
        checks.start()
        finals = recorder.wait_for_final_events(2)
        self.assertEqual({e.kind for e in finals}, {"finished"})
        self.assertEqual(len(probe_threads), 2)
        self.assertNotIn(threading.main_thread(), probe_threads)
        self.assertTrue(checks.is_complete())

    def test_finished_event_carries_the_result_and_its_description(self):
        recorder = EventRecorder()
        checks = startup.StartupChecks(
            [make_check("a", lambda: 41, describe=lambda value: f"answer {value + 1}")],
            report=recorder,
        )
        checks.start()
        (final,) = recorder.wait_for_final_events(1)
        self.assertEqual((final.kind, final.text, final.result), ("finished", "answer 42", 41))

    def test_a_probe_that_raises_becomes_a_failed_event(self):
        """Never raises: the failure is a message and the other check finishes."""
        def broken():
            raise OSError("scanimage exploded (stubbed)")

        recorder = EventRecorder()
        checks = startup.StartupChecks(
            [make_check("scanner", broken, label="Scanner"), make_check("b", lambda: "ok")],
            report=recorder,
        )
        checks.start()
        finals = {e.check_id: e for e in recorder.wait_for_final_events(2)}
        self.assertEqual(finals["scanner"].kind, "failed")
        self.assertEqual(
            finals["scanner"].text, "Scanner check failed: scanimage exploded (stubbed)"
        )
        self.assertIsNone(finals["scanner"].result)
        self.assertEqual(finals["b"].kind, "finished")
        self.assertTrue(checks.is_complete())

    def test_a_describe_that_raises_becomes_a_failed_event(self):
        recorder = EventRecorder()
        checks = startup.StartupChecks(
            [make_check("a", lambda: None, describe=lambda result: result.missing)],
            report=recorder,
        )
        checks.start()
        (final,) = recorder.wait_for_final_events(1)
        self.assertEqual(final.kind, "failed")

    def test_a_hung_probe_times_out_and_its_late_answer_is_dropped(self):
        """The deadline reports "failed" so the overlay can close."""
        release = threading.Event()
        self.addCleanup(release.set)

        def hung():
            release.wait(5)
            return "late"

        recorder = EventRecorder()
        checks = startup.StartupChecks(
            [make_check("scanner", hung, label="Scanner")],
            report=recorder,
            deadline_seconds=0.05,
        )
        checks.start()
        (final,) = recorder.wait_for_final_events(1)
        self.assertEqual(final.kind, "failed")
        self.assertEqual(final.text, "Scanner check failed: no answer after 0.05 s")
        self.assertTrue(checks.is_complete())

        release.set()
        time.sleep(0.1)
        self.assertEqual(
            [e.kind for e in recorder.events], ["started", "failed"],
            "the late answer must not produce a second final event",
        )

    def test_a_failing_report_callback_does_not_kill_the_workers(self):
        calls = []

        def report(event):
            calls.append(event)
            raise RuntimeError("callback bug (stubbed)")

        checks = startup.StartupChecks([make_check("a", lambda: 1)], report=report)
        checks.start()
        deadline = time.monotonic() + 5
        while not checks.is_complete() and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(checks.is_complete())
        self.assertEqual([e.kind for e in calls], ["started", "finished"])

    def test_bad_parameters_raise_value_error(self):
        with self.assertRaises(ValueError):
            startup.StartupChecks([make_check("a", int), make_check("a", int)], report=print)
        with self.assertRaises(ValueError):
            startup.StartupChecks([make_check("a", int)], report=print, deadline_seconds=0)

    def test_start_twice_raises(self):
        checks = startup.StartupChecks([], report=lambda event: None)
        checks.start()
        self.assertTrue(checks.is_complete())
        with self.assertRaises(RuntimeError):
            checks.start()


class ScannerResultTests(unittest.TestCase):
    """One ``scanimage -L`` answer → state and overlay line."""

    def test_ready_not_ready_and_none(self):
        ready = startup.create_scanner_check_result([V550])
        self.assertEqual(ready.get_state(), startup.SCANNER_READY)
        self.assertIs(ready.ready_scanner, V550)
        self.assertEqual(
            startup.describe_scanner_result(ready), "Scanner ready: Epson Perfection V550 Photo"
        )

        not_ready = startup.create_scanner_check_result([UNKNOWN_V550])
        self.assertEqual(not_ready.get_state(), startup.SCANNER_NOT_READY)
        self.assertEqual(
            startup.describe_scanner_result(not_ready),
            "Scanner found but not ready — see the Scan pane",
        )

        none = startup.create_scanner_check_result([])
        self.assertEqual(none.get_state(), startup.SCANNER_NONE)
        self.assertEqual(startup.describe_scanner_result(none), "No scanner detected")

    def test_find_ready_scanner_matches_is_scanner_healthy(self):
        """The pure helper and the old entry point agree."""
        for scanners, expected in (([V550], V550), ([UNKNOWN_V550], None), ([], None)):
            self.assertIs(acquire.find_ready_scanner(scanners), expected)
            with mock.patch.object(acquire, "list_scanners", lambda timeout=30, s=scanners: s):
                self.assertEqual(acquire.is_scanner_healthy(), expected is not None)

    def test_one_scanner_check_runs_scanimage_exactly_once(self):
        """The Scan pane's probe calls ``scanimage -L`` once, not twice."""
        import_gtk_or_skip(self)
        import studio.ui.scan_page as scan_module

        calls = []

        def fake_run(command, **kwargs):
            calls.append(list(command))
            return SimpleNamespace(
                returncode=0,
                stdout="device `epkowa:interpreter:001:041' is a Epson Perfection "
                "V550 Photo flatbed scanner\n",
                stderr="",
            )

        with mock.patch.object(acquire.subprocess, "run", fake_run):
            result = scan_module.create_scanner_probe()()
        self.assertEqual(calls, [["scanimage", "-L"]])
        self.assertEqual(result.get_state(), startup.SCANNER_READY)


class ConverterAndDepthTests(unittest.TestCase):
    """Converter availability and the 48/64-bit line."""

    def test_each_converter_name_is_probed_once(self):
        """Two panes' instances of minilab cost one ``is_available()`` call."""
        probes = []

        def adapter(name, available):
            def is_available():
                probes.append(name)
                return available
            return SimpleNamespace(name=name, is_available=is_available)

        adapters = [
            adapter("negpy", True), adapter("minilab", False),
            adapter("negpy", True), adapter("minilab", False),
        ]
        availability = startup.check_converter_availability(adapters)
        self.assertEqual(availability, {"negpy": True, "minilab": False})
        self.assertEqual(probes, ["negpy", "minilab"])
        self.assertEqual(
            startup.describe_converter_result(availability), "Converters: 1 of 2 available"
        )

    def test_an_adapter_that_raises_counts_as_unavailable(self):
        def broken():
            raise subprocess.TimeoutExpired(["minilab", "--version"], 30)

        availability = startup.check_converter_availability(
            [SimpleNamespace(name="minilab", is_available=broken)]
        )
        self.assertEqual(availability, {"minilab": False})

    def test_output_depth_line(self):
        self.assertEqual(
            startup.describe_output_depth_result(("8", "16-gray", "48-rgb", "64-rgba")),
            "48/64-bit output: available",
        )
        self.assertEqual(
            startup.describe_output_depth_result(("8", "16-gray")),
            "48/64-bit output: not available",
        )


def import_gtk_or_skip(test_case):
    """Skip a test that imports a ``studio.ui`` module where PyGObject is missing."""
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk  # noqa: F401
    except Exception as exc:  # pragma: no cover - env dependent
        test_case.skipTest(f"PyGObject/GTK4 unavailable: {exc}")


if __name__ == "__main__":
    unittest.main()
