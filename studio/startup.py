"""Startup checks behind the loading overlay (issue #176).

When the main window opens, five slow probes have to answer before the
app is ready to use:

- the scanner (``scanimage -L``, up to 30 s);
- the converters (each adapter's ``is_available()``; minilab runs
  ``minilab --version``, up to 30 s);
- 48/64-bit output support (the filmscan venv probe, up to 30 s);
- edge-preserving noise reduction (``studio.denoise.check``, which runs
  the venv's real denoise code path, up to 20 s; issue #97);
- local contrast (``studio.venv_worker.opencv_check``: can the filmscan
  venv import OpenCV, up to 30 s; issue #180).

Run on the GTK main loop, they froze the window long enough for the
desktop to offer "Force Quit". This module runs them instead, each on
its own daemon thread, and reports every step through a callback:
first a "started" event per check, then exactly one "finished" or
"failed" event per check. The window turns the events into lines on
the loading overlay and hands each result to the pane that needs it.

GTK-free on purpose (stdlib only), so the service is testable headless.
The report callback is called from worker threads; the caller is
responsible for marshalling events onto its UI thread (the window uses
``GLib.idle_add``).

Never raises once started: a probe that raises becomes a "failed"
event, and a probe that has not answered by ``deadline_seconds``
becomes a "failed" event too, so the overlay always closes. A late
answer from a timed-out probe is dropped.
"""

import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, Optional, Sequence, Tuple

from .acquire import ScannerInfo, find_ready_scanner

#: Event kinds, in the order a check emits them.
EVENT_STARTED = "started"
EVENT_FINISHED = "finished"
EVENT_FAILED = "failed"

#: Ids of the five startup checks.
CHECK_SCANNER = "scanner"
CHECK_CONVERTERS = "converters"
CHECK_OUTPUT_DEPTHS = "output-depths"
CHECK_NOISE_REDUCTION = "noise-reduction"
CHECK_LOCAL_CONTRAST = "local-contrast"

#: Seconds a check may take before it is reported as failed. Longer
#: than every probe's own subprocess timeout (30 s), so a probe that
#: times out normally reports its own result first.
CHECK_DEADLINE_SECONDS = 45.0

#: Overlay heading and the user-facing step messages. The user manual
#: quotes these verbatim (docs/USER_MANUAL.md → Starting the app).
OVERLAY_HEADING = "Starting Densilume Studio…"
SCANNER_STARTED_TEXT = "Looking for the scanner…"
CONVERTERS_STARTED_TEXT = "Checking the converters…"
OUTPUT_DEPTHS_STARTED_TEXT = "Checking 48/64-bit output support…"
NOISE_REDUCTION_STARTED_TEXT = "Checking noise reduction…"
LOCAL_CONTRAST_STARTED_TEXT = "Checking local contrast…"

#: Scanner states (``ScannerCheckResult.get_state()``).
SCANNER_READY = "ready"
SCANNER_NOT_READY = "not-ready"
SCANNER_NONE = "none"

#: Depth ids that only the filmscan venv can write.
DEEP_OUTPUT_DEPTHS = ("48-rgb", "64-rgba")


@dataclass(frozen=True)
class ScannerCheckResult:
    """What one ``scanimage -L`` call found.

    ``scanners`` is every device it listed; ``ready_scanner`` is the
    healthy V550 among them, or None.
    """

    scanners: Tuple[ScannerInfo, ...]
    ready_scanner: Optional[ScannerInfo]

    def get_state(self) -> str:
        """``SCANNER_READY``, ``SCANNER_NOT_READY`` or ``SCANNER_NONE``."""
        if self.ready_scanner is not None:
            return SCANNER_READY
        if self.scanners:
            return SCANNER_NOT_READY
        return SCANNER_NONE


@dataclass(frozen=True)
class StartupCheck:
    """One startup check: a blocking probe plus how to describe its result.

    ``probe`` runs on a worker thread and must not touch GTK.
    ``describe`` turns the probe's result into the one-line message the
    overlay shows; it also runs on the worker thread. ``label`` names
    the check in a failure message ("Scanner check failed: …").
    """

    check_id: str
    label: str
    started_text: str
    probe: Callable[[], Any]
    describe: Callable[[Any], str]


@dataclass(frozen=True)
class StartupEvent:
    """One step of one check, as reported to the caller.

    ``result`` is the probe's return value on a "finished" event and
    None otherwise.
    """

    check_id: str
    kind: str
    text: str
    result: Any = None


def create_scanner_check_result(scanners: Iterable[ScannerInfo]) -> ScannerCheckResult:
    """Build the scanner result from one ``list_scanners()`` answer."""
    scanners = tuple(scanners or ())
    return ScannerCheckResult(scanners=scanners, ready_scanner=find_ready_scanner(scanners))


def describe_scanner_result(result: ScannerCheckResult) -> str:
    """One overlay line for the scanner check."""
    state = result.get_state()
    if state == SCANNER_READY:
        return f"Scanner ready: {result.ready_scanner.model}"
    if state == SCANNER_NOT_READY:
        return "Scanner found but not ready — see the Scan pane"
    return "No scanner detected"


def check_converter_availability(adapters: Sequence[Any]) -> Dict[str, bool]:
    """Ask each converter once whether it can run; ``{name: available}``.

    Adapters are checked once per name, in order, so two panes that hold
    their own instances of the same converter cost one probe. An
    adapter whose ``is_available()`` raises counts as unavailable;
    this function never raises.
    """
    availability = {}
    for adapter in adapters:
        name = adapter.name
        if name in availability:
            continue
        try:
            availability[name] = bool(adapter.is_available())
        except Exception:
            availability[name] = False
    return availability


def describe_converter_result(availability: Dict[str, bool]) -> str:
    """One overlay line for the converter check."""
    available_count = sum(1 for available in availability.values() if available)
    return f"Converters: {available_count} of {len(availability)} available"


def describe_output_depth_result(depth_ids: Sequence[str]) -> str:
    """One overlay line for the 48/64-bit output check."""
    if all(depth_id in depth_ids for depth_id in DEEP_OUTPUT_DEPTHS):
        return "48/64-bit output: available"
    return "48/64-bit output: not available"


def describe_noise_reduction_result(status: Dict[str, Any]) -> str:
    """One overlay line for the noise-reduction check (``studio.denoise.check``)."""
    if status.get("available"):
        return "Noise reduction: edge-preserving (filmscan venv)"
    return f"Noise reduction: median-filter fallback — {status.get('reason')}"


def describe_local_contrast_result(available: bool) -> str:
    """One overlay line for the local-contrast check (``OpenCvCheck.run``)."""
    if available:
        return "Local contrast: CLAHE (filmscan venv)"
    return "Local contrast: PIL fallback — the filmscan venv cannot run CLAHE"


def describe_failure(label: str, reason: str) -> str:
    """One overlay line for a check that raised or timed out."""
    return f"{label} check failed: {reason}"


class StartupChecks:
    """Runs the startup checks in parallel and reports every step.

    Call ``start()`` once. It reports one "started" event per check
    from the calling thread, then starts one daemon thread per check.
    Each check then reports exactly one "finished" or "failed" event,
    from its worker thread or its deadline timer.
    """

    def __init__(
        self,
        checks: Sequence[StartupCheck],
        report: Callable[[StartupEvent], None],
        deadline_seconds: float = CHECK_DEADLINE_SECONDS,
    ):
        check_ids = [check.check_id for check in checks]
        if len(set(check_ids)) != len(check_ids):
            raise ValueError(f"startup check ids must be unique, got {check_ids!r}")
        if deadline_seconds <= 0:
            raise ValueError(f"deadline must be positive, got {deadline_seconds!r}")
        self._checks = tuple(checks)
        self._report = report
        self._deadline_seconds = float(deadline_seconds)
        self._lock = threading.Lock()
        self._reported_check_ids = set()
        self._timers = {}
        self._started = False

    def get_check_ids(self) -> Tuple[str, ...]:
        """The ids of every check, in the order they were given."""
        return tuple(check.check_id for check in self._checks)

    def is_complete(self) -> bool:
        """True once every check has reported its final event."""
        with self._lock:
            return len(self._reported_check_ids) == len(self._checks)

    def start(self) -> None:
        """Report the "started" events, then run every check in the background."""
        with self._lock:
            if self._started:
                raise RuntimeError("startup checks were already started")
            self._started = True
        for check in self._checks:
            self._report_safely(
                StartupEvent(check.check_id, EVENT_STARTED, check.started_text)
            )
        for check in self._checks:
            timer = threading.Timer(self._deadline_seconds, self._time_out_check, args=(check,))
            timer.daemon = True
            with self._lock:
                self._timers[check.check_id] = timer
            timer.start()
            worker = threading.Thread(
                target=self._run_check,
                args=(check,),
                name=f"startup-check-{check.check_id}",
                daemon=True,
            )
            worker.start()

    def _run_check(self, check: StartupCheck) -> None:
        """Worker body: probe, describe, report. Never raises."""
        try:
            result = check.probe()
            text = check.describe(result)
        except Exception as error:
            reason = str(error) or type(error).__name__
            self._finish_check(
                StartupEvent(check.check_id, EVENT_FAILED, describe_failure(check.label, reason))
            )
            return
        self._finish_check(StartupEvent(check.check_id, EVENT_FINISHED, text, result))

    def _time_out_check(self, check: StartupCheck) -> None:
        """Deadline timer body: report the check as failed if it is still running."""
        seconds = f"{self._deadline_seconds:g}"
        self._finish_check(
            StartupEvent(
                check.check_id,
                EVENT_FAILED,
                describe_failure(check.label, f"no answer after {seconds} s"),
            )
        )

    def _finish_check(self, event: StartupEvent) -> None:
        """Report a check's final event once; later ones are dropped."""
        with self._lock:
            if event.check_id in self._reported_check_ids:
                return
            self._reported_check_ids.add(event.check_id)
            timer = self._timers.pop(event.check_id, None)
        if timer is not None:
            timer.cancel()
        self._report_safely(event)

    def _report_safely(self, event: StartupEvent) -> None:
        """Hand an event to the caller; a failing callback never kills a worker."""
        try:
            self._report(event)
        except Exception:
            pass
