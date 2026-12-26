"""Persistent filmscan-venv subprocess client (issue #76, PAR-06).

One long-lived ``venv_worker_script.py`` process serves line-delimited JSON
requests. Images are exchanged as TIFF paths, never as Python objects. This
module uses only the standard library; numpy and tifffile are imported by the
script under the sanctioned filmscan venv.

``available()`` probes the optional dependency once. ``VenvWorker.request()``
serialises requests, applies a per-request timeout, and restarts the process
when it crashes or stops speaking the protocol. The interrupted request still
fails: it is never silently retried against possibly stale image paths.
Callers such as ``studio.render.render_file`` catch ``VenvWorkerError`` and use
their PIL fallback, reporting that fallback in their result dictionary.

``opencv_check`` answers a second question, for local contrast only (issue
#180): can the venv import OpenCV too? It is apart from ``available()``
because 16- and 48-bit saves work without OpenCV.

Issue: https://github.com/NRC2021/densilume/issues/76
Issue: https://github.com/NRC2021/densilume/issues/180
"""

import atexit
import json
import math
import select
import subprocess
import threading
import time
from pathlib import Path

VENV_PYTHON = Path.home() / ".venvs" / "filmscan" / "bin" / "python"
VENV_SCRIPT = Path(__file__).with_name("venv_worker_script.py")
PROBE_TIMEOUT = 30
REQUEST_TIMEOUT = 120

_AVAILABLE_CACHE = None
_WORKER = None
_WORKER_LOCK = threading.Lock()


class VenvWorkerError(RuntimeError):
    """A worker request failed; the caller may use its honest fallback."""


class VenvWorkerTimeout(VenvWorkerError):
    """A worker request exceeded its deadline and was not retried."""


def _probe_venv():
    if not VENV_PYTHON.is_file() or not VENV_SCRIPT.is_file():
        return False
    try:
        probe = subprocess.run(
            [str(VENV_PYTHON), "-c", "import numpy, tifffile"],
            capture_output=True,
            timeout=PROBE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def available():
    """True when the filmscan venv can run the worker; never raises."""
    global _AVAILABLE_CACHE
    if _AVAILABLE_CACHE is None:
        _AVAILABLE_CACHE = _probe_venv()
    return _AVAILABLE_CACHE


class OpenCvCheck:
    """Whether the filmscan venv can run local contrast's CLAHE (issue #180).

    CLAHE is the one worker request that needs OpenCV, so it has its own
    probe. The probe runs once, in :meth:`run`; the window calls that with
    the startup checks, on a worker thread. The UI thread only ever reads
    :meth:`get_answer`, which never waits.
    """

    def __init__(self, python_path=None):
        #: The venv python to ask; None means :data:`VENV_PYTHON`.
        self._python_path = python_path
        self._answer = None
        self._lock = threading.Lock()

    def run(self):
        """True when the venv imports OpenCV and the worker's other modules.

        Blocks for up to :data:`PROBE_TIMEOUT` seconds the first time, so
        never call it on the GTK thread. Later and concurrent callers get
        the one probe's answer. Never raises.
        """
        with self._lock:
            if self._answer is None:
                self._answer = self._probe()
            return self._answer

    def get_answer(self):
        """The answer of a finished :meth:`run`, or None; never waits."""
        return self._answer

    def _probe(self):
        python_path = Path(self._python_path or VENV_PYTHON)
        if not python_path.is_file() or not VENV_SCRIPT.is_file():
            return False
        try:
            probe = subprocess.run(
                [str(python_path), "-c", "import cv2, numpy, tifffile"],
                capture_output=True,
                timeout=PROBE_TIMEOUT,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return probe.returncode == 0


#: The app's one OpenCV check (issue #180).
opencv_check = OpenCvCheck()


def _timeout_value(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"worker timeout must be a positive number, got {value!r}")
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"worker timeout must be a positive number, got {value!r}")
    return float(value)


class VenvWorker:
    """One persistent worker; synchronous requests are protected by a lock."""

    def __init__(self, python_path=None, script_path=None, timeout=REQUEST_TIMEOUT):
        self.python_path = Path(python_path) if python_path is not None else VENV_PYTHON
        self.script_path = Path(script_path) if script_path is not None else VENV_SCRIPT
        self.timeout = _timeout_value(timeout)
        self._process = None
        self._lock = threading.Lock()
        self._next_id = 0

    @property
    def pid(self):
        process = self._process
        return process.pid if process is not None and process.poll() is None else None

    def start(self):
        """Start the process if needed and return ``self``."""
        with self._lock:
            self._start_locked()
        return self

    def _start_locked(self):
        if self._process is not None and self._process.poll() is None:
            return
        self._stop_locked()
        if not self.python_path.is_file():
            raise VenvWorkerError(f"venv python not found: {self.python_path}")
        if not self.script_path.is_file():
            raise VenvWorkerError(f"venv worker script not found: {self.script_path}")
        try:
            self._process = subprocess.Popen(
                [str(self.python_path), str(self.script_path)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                bufsize=1,
            )
        except OSError as exc:
            raise VenvWorkerError(f"could not start venv worker: {exc}") from exc

    def _stop_locked(self):
        """Stop and reap the process; return its last stderr line, if any."""
        process = self._process
        self._process = None
        if process is None:
            return ""
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
            _stdout, stderr = process.communicate(timeout=2)
        except (OSError, subprocess.SubprocessError):
            try:
                process.kill()
                _stdout, stderr = process.communicate(timeout=2)
            except Exception:
                stderr = ""
        lines = (stderr or "").strip().splitlines()
        return lines[-1] if lines else ""

    def _recover_locked(self, message, timed_out=False):
        detail = self._stop_locked()
        if detail:
            message = f"{message}: {detail}"
        try:
            self._start_locked()
            message = f"{message}; worker restarted"
        except VenvWorkerError as exc:
            message = f"{message}; worker restart failed: {exc}"
        error_type = VenvWorkerTimeout if timed_out else VenvWorkerError
        return error_type(message)

    def request(self, operation, timeout=None, **params):
        """Run one request and return its result; raise VenvWorkerError on failure.

        A transport failure, timeout, malformed response or crash restarts the
        worker before the exception is returned to the caller. The failed
        request itself is never retried. A well-formed remote error does not
        restart an otherwise healthy worker.
        """
        if not isinstance(operation, str) or not operation:
            raise ValueError(f"worker operation must be a non-empty string, got {operation!r}")
        deadline_seconds = self.timeout if timeout is None else _timeout_value(timeout)
        with self._lock:
            self._next_id += 1
            request_id = self._next_id
            payload = {"id": request_id, "op": operation, **params}
            try:
                encoded = json.dumps(
                    payload, separators=(",", ":"), allow_nan=False
                ) + "\n"
            except (TypeError, ValueError) as exc:
                raise ValueError(f"worker request is not JSON serialisable: {exc}") from exc

            self._start_locked()
            process = self._process
            try:
                process.stdin.write(encoded)
                process.stdin.flush()
                line = self._readline_locked(process, deadline_seconds)
            except VenvWorkerTimeout as exc:
                raise self._recover_locked(str(exc), timed_out=True) from exc
            except (BrokenPipeError, OSError) as exc:
                error = self._recover_locked(f"venv worker crashed during request: {exc}")
                raise error from exc
            except VenvWorkerError as exc:
                raise self._recover_locked(str(exc)) from exc

            try:
                response = json.loads(line)
            except ValueError as exc:
                error = self._recover_locked("venv worker returned invalid JSON")
                raise error from exc
            if not isinstance(response, dict) or response.get("id") != request_id:
                raise self._recover_locked("venv worker returned a mismatched response")
            if response.get("ok") is not True:
                raise VenvWorkerError(
                    str(response.get("error") or "venv worker reported an unknown error")
                )
            if "result" not in response:
                raise self._recover_locked("venv worker response has no result")
            return response["result"]

    def _readline_locked(self, process, timeout):
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise VenvWorkerTimeout(f"venv worker request timed out after {timeout:g}s")
            if process.poll() is not None:
                raise VenvWorkerError("venv worker crashed during request")
            readable, _writable, _exceptional = select.select(
                [process.stdout], [], [], remaining
            )
            if not readable:
                raise VenvWorkerTimeout(f"venv worker request timed out after {timeout:g}s")
            line = process.stdout.readline()
            if line:
                return line
            raise VenvWorkerError("venv worker closed its output during request")

    def close(self):
        """Stop the process and reap it; safe to call more than once."""
        with self._lock:
            self._stop_locked()


def get_worker():
    """Return the process-wide worker used by render_file."""
    global _WORKER
    with _WORKER_LOCK:
        if _WORKER is None:
            _WORKER = VenvWorker()
        return _WORKER


def request(operation, timeout=None, **params):
    """Convenience wrapper around the process-wide persistent worker."""
    return get_worker().request(operation, timeout=timeout, **params)


def shutdown():
    """Close the shared worker, leaving it available for a later cold start."""
    global _WORKER
    with _WORKER_LOCK:
        worker = _WORKER
        _WORKER = None
    if worker is not None:
        worker.close()


atexit.register(shutdown)
