"""The app session: what the workspaces share while the app runs (issue #257).

Today's panes pass their results to each other through the main window:
a scan feeds Convert, a conversion feeds Compare, a chosen positive
feeds Export. #257 keeps that state in one place, the **session**, so
the window's routes only write it and the workspaces of later issues
read it from here instead of from the window.

:class:`AppSession` holds, each under a fixed key:

- ``original``: the last file scanned or opened, as a path, or None;
- ``convert_input``: the file the last conversion read (Export's
  original, issue #206), or None;
- ``convert_results``: the last conversion's results (the Convert pane's
  result dict), or None;
- ``selected_positive``: the output chosen for export, or None;
- ``scan_jobs``: the one shared queue of scan jobs (``jobs.JobQueue``,
  issue #103), set once when the session is made;
- ``scanner``: a :class:`ScannerState` (a status light's state, the
  words beside it and a detail line), shown by the status bar;
- ``capabilities``: the startup checks' answers, a dict keyed by check
  id (``startup.CHECK_*``: the scanner, converters, 48/64-bit output,
  noise reduction, local contrast). The window stores each check's final
  ``startup.StartupEvent`` there as it answers ("finished" with its
  result, or "failed" with its reason), and hands the dict to every
  workspace's ``apply_startup``;
- ``activities``: the long runs going on now, oldest first, as a tuple
  of :class:`Activity`; the status bar shows the newest;
- ``selection``: the frames selected to go on to the next workspace
  (kept for D-flow, #408 and #410; empty in #257).

**Reading and writing.** Read with ``session.original`` or
``session.get("original")``; write with ``session.set("original",
path)`` (or :meth:`report_activity`, :meth:`set_capability`). A key
that is not one of the above raises ``ValueError``, so a typo can't go
unnoticed (Luz, 2027-01-01). A value is stored as given: treat it as
read-only and set a new one to change it.

**Listeners.** ``listen(key, callback)`` runs ``callback(value)`` after
each write of that key, in the order the listeners were added. An error
in one listener is logged (``logging``, with its traceback) and the
others still run: a listener can never keep a value from being stored,
and its failure is never dropped silently (Luz, 2027-01-01).

**Threads.** Only the thread that made the session (the GTK main
thread) writes to it, and its listeners run on that thread. A write from
another thread raises ``RuntimeError``: work on a worker thread reports
back through ``GLib.idle_add`` first, as the panes already do (Luz,
2027-01-01).

Stdlib only, no GTK: the session is tested without a display, and the
filmscan venv can import it.

Issue: https://github.com/NRC2021/densilume/issues/257

Run its tests from the repo root:

    python3 -m unittest tests.test_session -v
"""

import logging
import threading
from collections import namedtuple

_log = logging.getLogger(__name__)

#: Every key the session holds, in the order the module doc lists them.
KEYS = (
    "original",
    "convert_input",
    "convert_results",
    "selected_positive",
    "scan_jobs",
    "scanner",
    "capabilities",
    "activities",
    "selection",
)

#: A status light's states (the same words as ``studio.ui.kit``'s
#: ``LIGHT_*``, which this module can't import: it has no GTK).
LIGHT_STATES = ("ok", "warning", "error", "idle")

#: The scanner as the status bar shows it: ``state`` is one of
#: :data:`LIGHT_STATES`, ``words`` what the light says (the Scan pane's
#: own words, River 2026-12-30) and ``detail`` a longer line for the
#: tooltip ("" when there is none).
ScannerState = namedtuple("ScannerState", ("state", "words", "detail"))

#: What the scanner shows before its first check has answered.
SCANNER_CHECKING = ScannerState("idle", "Checking…", "")

#: One long run going on now: ``key`` names the run (one per pane run,
#: e.g. ``"convert"``), ``kind`` says whether it uses the scanner
#: (:data:`KIND_SCANNER`) or not (:data:`KIND_WORK`), and ``text`` is
#: the sentence the run shows, e.g. "2 of 5 converters finished…".
Activity = namedtuple("Activity", ("key", "kind", "text"))

#: A run that holds the scanner (a scan, a preview, scan jobs).
KIND_SCANNER = "scanner"
#: Any other long run (converting, applying a preset, exporting).
KIND_WORK = "work"
ACTIVITY_KINDS = (KIND_SCANNER, KIND_WORK)


def _check_key(key):
    if key not in KEYS:
        raise ValueError(f"unknown session key: {key!r} (known: {', '.join(KEYS)})")


class AppSession:
    """The state the workspaces share (see the module doc)."""

    __slots__ = ("_values", "_listeners", "_thread")

    def __init__(self, scan_jobs=None):
        self._thread = threading.current_thread()
        self._values = {
            "original": None,
            "convert_input": None,
            "convert_results": None,
            "selected_positive": None,
            "scan_jobs": scan_jobs,
            "scanner": SCANNER_CHECKING,
            "capabilities": {},
            "activities": (),
            "selection": (),
        }
        self._listeners = {key: [] for key in KEYS}

    # -- reading ---------------------------------------------------------

    def get(self, key):
        """The value stored under ``key`` (``ValueError`` for an unknown key)."""
        _check_key(key)
        return self._values[key]

    original = property(lambda self: self._values["original"])
    convert_input = property(lambda self: self._values["convert_input"])
    convert_results = property(lambda self: self._values["convert_results"])
    selected_positive = property(lambda self: self._values["selected_positive"])
    scan_jobs = property(lambda self: self._values["scan_jobs"])
    scanner = property(lambda self: self._values["scanner"])
    capabilities = property(lambda self: self._values["capabilities"])
    activities = property(lambda self: self._values["activities"])
    selection = property(lambda self: self._values["selection"])

    # -- writing ---------------------------------------------------------

    def set(self, key, value):
        """Store ``value`` under ``key``, then run that key's listeners.

        ``ValueError`` for an unknown key, a malformed ``scanner`` or
        ``activities`` value; ``RuntimeError`` off the session's thread.
        Returns ``value``.
        """
        _check_key(key)
        self._check_thread()
        if key == "scanner":
            value = _scanner_state(value)
        elif key == "activities":
            value = tuple(_activity(item) for item in value)
        elif key == "selection":
            value = tuple(value)
        self._values[key] = value
        self._notify(key, value)
        return value

    def set_scanner(self, state, words, detail=""):
        """Set the scanner's light: ``state`` (:data:`LIGHT_STATES`) and words."""
        return self.set("scanner", ScannerState(state, words, detail or ""))

    def set_capability(self, name, value):
        """Store one startup answer under ``capabilities[name]``."""
        capabilities = dict(self._values["capabilities"])
        capabilities[str(name)] = value
        return self.set("capabilities", capabilities)

    def report_activity(self, key, kind, text, running):
        """Start, update (``running=True``) or end (``False``) the run ``key``.

        A run keeps its place while it runs, so the newest run started
        stays last; an ended run is dropped. Ending a run that isn't
        going on changes nothing and notifies nobody.
        """
        if kind not in ACTIVITY_KINDS:
            raise ValueError(f"unknown activity kind: {kind!r}")
        current = list(self._values["activities"])
        index = next((i for i, item in enumerate(current) if item.key == key), None)
        if running:
            activity = Activity(str(key), kind, str(text))
            if index is None:
                current.append(activity)
            else:
                current[index] = activity
        elif index is None:
            return self._values["activities"]
        else:
            del current[index]
        return self.set("activities", current)

    def is_scanner_busy(self):
        """True while any run that holds the scanner is going on."""
        return any(item.kind == KIND_SCANNER for item in self._values["activities"])

    # -- listening -------------------------------------------------------

    def listen(self, key, callback):
        """Run ``callback(value)`` after each write of ``key``; returns it."""
        _check_key(key)
        if callback not in self._listeners[key]:
            self._listeners[key].append(callback)
        return callback

    def unlisten(self, key, callback):
        """Drop a listener :meth:`listen` added (nothing happens when absent)."""
        _check_key(key)
        try:
            self._listeners[key].remove(callback)
        except ValueError:
            pass

    def _notify(self, key, value):
        for callback in list(self._listeners[key]):
            try:
                callback(value)
            except Exception:
                _log.exception("a session listener for %r failed", key)

    def _check_thread(self):
        if threading.current_thread() is not self._thread:
            raise RuntimeError(
                "the session is written only on the thread that made it (the GTK "
                "main thread); report back through GLib.idle_add first"
            )


def _scanner_state(value):
    state = ScannerState(*value)
    if state.state not in LIGHT_STATES:
        raise ValueError(f"unknown scanner light state: {state.state!r}")
    if not str(state.words or "").strip():
        raise ValueError("the scanner's light always has words beside it")
    return ScannerState(state.state, str(state.words), str(state.detail or ""))


def _activity(value):
    activity = Activity(*value)
    if activity.kind not in ACTIVITY_KINDS:
        raise ValueError(f"unknown activity kind: {activity.kind!r}")
    return Activity(str(activity.key), activity.kind, str(activity.text))
