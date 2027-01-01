"""The scan-jobs pane — queued scan jobs run in sequence (issue #103).

A :class:`ScanJobsView` lists the :class:`studio.jobs.ScanJob` entries
of one shared :class:`studio.jobs.JobQueue` and runs them as one batch:

- ``Remove`` drops the highlighted job from the queue;
- ``Run Scan Jobs`` runs every queued job with
  :func:`studio.jobs.run_jobs` on a daemon thread;
- ``Stop`` is honest — the exposure in progress finishes and the stop
  lands between exposures; the summary line says so;
- one exposure's failure is recorded and the rest continue;
- EVERY widget update goes through ``GLib.idle_add`` — the worker
  thread never touches a widget (a hard GTK rule);
- :meth:`ScanJobsView.request_stop` is thread-safe (a plain flag) so a
  host pane stops the batch exactly like the ``Stop`` button.

Jobs are added by the Preview window's "Add to Scan Jobs" button onto
the main window's shared queue; the list is rebuilt whenever the view
is shown, after each action and through :meth:`ScanJobsView.refresh`.
The per-exposure narration while scanning lives in :mod:`studio.jobs`.

Issue: https://github.com/NRC2021/densilume/issues/103

Run from the repo root:

    python3 -m unittest tests.test_scan_jobs_view -v
"""

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gtk, GLib

from .. import jobs
from . import kit
from .a11y import set_accessible_label

#: The one sentence of a Scan Jobs run (issue #255): it counts exposures
#: scanned; the stop lands between exposures.
EXPOSURES_SCANNED = kit.EXPOSURES_SCANNED

#: The next step each error banner gives (issue #255).
SCAN_JOBS_FAILED_NEXT_STEP = (
    "If the scanner stopped answering, power-cycle it and wait for a solid "
    "green light; then run the scan jobs again."
)
SCANNER_BUSY_NEXT_STEP = (
    "Wait for the other scan to finish, then click Run Scan Jobs again."
)

#: Its errors in the Queue pane's banner, apart from the other modes';
#: also the key of its run on the main window's status bar (#257).
SCAN_JOBS_ACTION = "scan jobs"


class ScanJobsView(Gtk.Box):
    """The queued scan jobs: list, run, honest stop (issue #103).

    Built as ``ScanJobsView(settings, job_queue)`` — the Queue pane
    hosts one of these in its "Scan Jobs" mode and shares the main
    window's :class:`studio.jobs.JobQueue` with the Preview window's
    "Add to Scan Jobs" button. ``settings`` is accepted for the pane
    contract (the jobs carry their own output settings); ``job_queue``
    defaults to a private queue when omitted.

    The contract: the list mirrors ``job_queue.list()`` (refreshed when
    shown, after every action and on demand through :meth:`refresh`);
    ``Run Scan Jobs`` snapshots the queue and runs it on a daemon
    thread — every widget update from that thread goes through
    ``GLib.idle_add``; the progress bar counts exposures across all
    jobs and the summary line reports the outcome honestly (finished
    / stopped between exposures / the scanner-busy sentence).
    """

    def __init__(self, settings=None, job_queue=None, banner=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, **kwargs)
        self.set_margin_top(12)
        self.set_margin_bottom(12)
        self.set_margin_start(12)
        self.set_margin_end(12)

        self._settings = settings
        self._job_queue = job_queue if job_queue is not None else jobs.JobQueue()
        self._jobs_by_row = {}
        self._running = False
        self._stop_requested = False
        self._landed = {"ok": 0, "failed": 0}
        #: Errors go to the host pane's banner (the Queue pane passes its
        #: own, issue #255); a view built on its own shows its own.
        self._banner = banner
        if self._banner is None:
            self._banner = kit.ErrorBanner()
            self.append(self._banner)

        self._build_ui()
        self.refresh()
        self.connect("map", lambda *_args: self.refresh())

    # --- UI construction -------------------------------------------------

    def _build_ui(self):
        # --- job list ----------------------------------------------------
        self._list_stack = Gtk.Stack()
        self._list_stack.set_vexpand(True)
        self._list_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.append(self._list_stack)

        self._empty_page = Adw.StatusPage(
            icon_name="view-list-symbolic",
            title="No scan jobs queued",
            description=(
                "Add ticked exposures from the Preview window to queue "
                "them here."
            ),
        )
        self._list_stack.add_named(self._empty_page, "empty")

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_min_content_height(160)
        self._list_stack.add_named(scrolled, "list")

        self._job_list = Gtk.ListBox()
        self._job_list.add_css_class("boxed-list")
        self._job_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._job_list.connect("row-selected", self._on_row_selected)
        scrolled.set_child(self._job_list)
        self._list_stack.set_visible_child_name("empty")

        # --- controls ----------------------------------------------------
        controls_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        controls_box.set_halign(Gtk.Align.CENTER)
        controls_box.set_margin_top(8)
        self.append(controls_box)

        self._remove_button = Gtk.Button(label="Remove")
        self._remove_button.set_tooltip_text("Remove the highlighted job")
        set_accessible_label(self._remove_button, "Remove job")
        self._remove_button.connect("clicked", self._on_remove_clicked)
        controls_box.append(self._remove_button)

        self._run_button = Gtk.Button(label="Run Scan Jobs")
        self._run_button.add_css_class("suggested-action")
        self._run_button.add_css_class("pill")
        self._run_button.set_tooltip_text("Run the queued scan jobs")
        set_accessible_label(self._run_button, "Run Scan Jobs")
        self._run_button.connect("clicked", self._on_run_clicked)
        controls_box.append(self._run_button)

        self._stop_button = Gtk.Button(label="Stop")
        self._stop_button.set_tooltip_text(
            "Stop after the exposure in progress (it finishes honestly)"
        )
        set_accessible_label(self._stop_button, "Stop scan jobs")
        self._stop_button.connect("clicked", self._on_stop_clicked)
        controls_box.append(self._stop_button)

        # --- progress ----------------------------------------------------
        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_visible(False)
        self.append(self._progress_bar)

        self._summary_label = kit.status_line()
        self.append(self._summary_label)

        self._update_controls()

    # --- the job list ----------------------------------------------------

    def refresh(self):
        """Rebuild the list from ``job_queue`` (issue #103)."""
        child = self._job_list.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._job_list.remove(child)
            child = next_child
        self._jobs_by_row = {}
        queued = self._job_queue.list()
        for job in queued:
            count = len(job.exposures)
            row = kit.plain_row(
                title=job.name,
                subtitle=f"{count} exposure" + ("s" if count != 1 else ""),
            )
            row.set_activatable(False)
            self._jobs_by_row[row] = job
            self._job_list.append(row)
        self._list_stack.set_visible_child_name("list" if queued else "empty")
        self._update_controls()

    def _on_row_selected(self, list_box, row):
        self._update_controls()

    def _update_controls(self):
        """Run/Remove/Stop sensibility — one place, always honest."""
        has_jobs = bool(self._job_queue.list())
        self._run_button.set_sensitive(has_jobs and not self._running)
        self._remove_button.set_sensitive(
            self._job_list.get_selected_row() is not None and not self._running
        )
        self._stop_button.set_sensitive(self._running)

    def _on_remove_clicked(self, button):
        """``Remove``: drop the highlighted job from the queue."""
        row = self._job_list.get_selected_row()
        if row is None or self._running:
            return
        job = self._jobs_by_row.get(row)
        if job is not None:
            self._job_queue.remove(job)
        self.refresh()

    # --- running ---------------------------------------------------------

    def request_stop(self):
        """Ask the batch to stop — thread-safe, a plain flag (issue #103).

        The exposure in progress finishes; the stop lands between
        exposures. The same seam the host pane's Escape uses.
        """
        self._stop_requested = True

    def is_running(self):
        """True while a batch runs on the worker thread."""
        return self._running

    def _on_stop_clicked(self, button):
        self.request_stop()

    def _on_run_clicked(self, button):
        """``Run Scan Jobs``: one daemon thread for the whole batch."""
        if self._running:
            return
        queued = self._job_queue.list()
        if not queued:
            return
        self._running = True
        self._stop_requested = False
        total = sum(len(job.exposures) for job in queued)
        self._landed = {"ok": 0, "failed": 0}
        self._banner.clear(SCAN_JOBS_ACTION)  # a new try: its last error is over
        self._progress_bar.set_fraction(0.0)
        self._progress_bar.set_visible(True)
        self._show_summary(EXPOSURES_SCANNED.running(0, total))
        self._update_controls()
        threading.Thread(
            target=self._run_worker, args=(queued, total), daemon=True
        ).start()

    def _show_summary(self, text):
        """Show the run's sentence here and on the status bar (issue #257).

        While the run goes on the status bar shows the same sentence and
        the scanner light says it is scanning; once the run has ended
        (``_running`` is False) it leaves the status bar.
        """
        self._summary_label.set_text(text)
        kit.report_activity(
            self, SCAN_JOBS_ACTION, kit.ACTIVITY_SCANNER, text, self._running
        )

    def _run_worker(self, queued, total):
        """Daemon thread: every exposure of every job (issue #103).

        The worker NEVER touches a widget — the progress and the end of
        the batch reach the UI through ``GLib.idle_add`` only.
        """
        try:
            results = jobs.run_jobs(
                queued,
                stop_check=lambda: self._stop_requested,
                progress=lambda done, all_done, result: GLib.idle_add(
                    self._set_progress, done, all_done, result
                ),
            )
            run_error = None
        except Exception as exc:  # run_jobs' body never raises; belt and braces
            results = []
            run_error = str(exc)
        GLib.idle_add(self._run_finished, results, total, run_error, queued)

    def _set_progress(self, done, total, result=None):
        """Idle callback: one exposure landed (scanned or failed).

        The count is the exposures scanned; a failed one is counted
        apart, as ", N failed" (issues #216, #255).
        """
        self._progress_bar.set_fraction(done / total if total else 1.0)
        ok = isinstance(result, dict) and bool(result.get("ok"))
        self._landed["ok" if ok else "failed"] += 1
        self._show_summary(
            EXPOSURES_SCANNED.running(
                self._landed["ok"], total, self._landed["failed"]
            )
        )
        return GLib.SOURCE_REMOVE

    def _run_finished(self, results, total, run_error, queued=()):
        """Idle callback: the batch ended — honest summary (issue #103).

        When exposures failed, the first failure is named with its job
        and exposure number, as the preview window does (issue #216).
        """
        self._running = False
        self._progress_bar.set_visible(False)
        if run_error is not None:
            self._show_summary("")
            self._banner.show(
                f"Scan jobs failed: {run_error}",
                SCAN_JOBS_FAILED_NEXT_STEP,
                action=SCAN_JOBS_ACTION,
            )
        elif results and all(
            result.get("error") == jobs.SCANNER_BUSY_ERROR
            for result in results
        ):
            # The scanner belongs to another scan: nothing ran and the
            # honest sentence comes from studio.jobs, never restated.
            self._show_summary("")
            self._banner.show(
                jobs.SCANNER_BUSY_ERROR,
                SCANNER_BUSY_NEXT_STEP,
                action=SCAN_JOBS_ACTION,
            )
        else:
            ok = sum(1 for result in results if result.get("ok"))
            failed = sum(1 for result in results if result.get("error"))
            # "Stopped" only when exposures were really skipped: a Stop
            # pressed during the last exposure lets the run finish
            # (issue #216). Failures are counted either way.
            skipped = len(results) < total or any(
                result.get("stopped") for result in results
            )
            if skipped:
                summary = EXPOSURES_SCANNED.stopped(ok, total, failed)
            else:
                summary = EXPOSURES_SCANNED.finished(ok, total, failed)
            self._show_summary(summary)
            kit.show_toast(self, summary)
            if failed:
                # The first failure is named with its job and exposure
                # number (issue #216).
                first = _first_failure(results, queued)
                self._banner.show(
                    first or "An exposure failed",
                    SCAN_JOBS_FAILED_NEXT_STEP,
                    action=SCAN_JOBS_ACTION,
                    announce=False,  # the summary toast says it failed
                )
        self._update_controls()
        return GLib.SOURCE_REMOVE


def _first_failure(results, queued):
    """``"<job>, exposure <n> failed: <error>"`` for the first failure (#216).

    ``run_jobs`` returns one record per exposure, job by job and in
    order (a stop only cuts the tail), so the records line up with the
    queued jobs' exposures. Returns None when nothing failed.
    """
    places = [
        (job.name, nn)
        for job in queued
        for nn in range(1, len(job.exposures) + 1)
    ]
    for index, result in enumerate(results):
        error = result.get("error")
        if not error:
            continue
        if index < len(places):
            name, nn = places[index]
            return f"{name}, exposure {nn} failed: {error}"
        return error
    return None
