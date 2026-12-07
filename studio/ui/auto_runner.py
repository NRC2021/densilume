"""Off-thread Auto tone runs with stale-result dropping (issue #79).

GTK-free so the rules are headless-testable: the worker thread and the
main-thread hop are injectable, exactly as in
:class:`studio.ui.live_preview.LivePreviewController`. With no
injection it uses ``threading`` and ``GLib.idle_add``.

One :class:`AutoToneRunner` serves the AdjustmentPanel's ``Auto``
button. :meth:`request` runs ONE zero-argument job on a worker thread
and delivers its result (or its error message) on the main thread.
Every :meth:`request` and :meth:`cancel` bumps a generation counter; a
result whose generation is no longer current is dropped, so a
measurement taken for settings the user has since changed never
overwrites them (issue #79's probe: measuring must not block the GTK
thread, and a stale result must not apply).

Issue: https://github.com/NRC2021/densilume/issues/79

Run from the repo root:

    python3 -m unittest tests.test_auto -v
"""

import threading


class AutoToneRunner:
    """Runs one measurement at a time off-thread; drops stale results.

    ``on_result(value)`` and ``on_error(message)`` are always called on
    the main thread (through ``post_to_main``). ``job`` is a callable
    returning the result and raising on failure; it runs on
    ``start_worker``'s thread and must not touch a widget.
    """

    def __init__(self, on_result, on_error, start_worker=None, post_to_main=None):
        if start_worker is None or post_to_main is None:
            import gi

            gi.require_version("GLib", "2.0")
            from gi.repository import GLib
        self._on_result = on_result
        self._on_error = on_error
        self._start_worker = start_worker or (
            lambda fn: threading.Thread(target=fn, daemon=True).start()
        )
        self._post = post_to_main or GLib.idle_add
        #: Bumped by every request() and cancel(); a result whose
        #: generation is not current is dropped.
        self.generation = 0
        #: How many finished runs were dropped as stale (for tests).
        self.dropped = 0

    def request(self, job):
        """Start ``job`` on a worker thread; a run still in flight is dropped."""
        self.generation += 1
        generation = self.generation
        self._start_worker(lambda: self._work(generation, job))

    def cancel(self):
        """Forget the run in flight; its result is dropped on arrival."""
        self.generation += 1

    def _work(self, generation, job):
        try:
            result = job()
        except Exception as exc:  # reported on the main thread, never raised
            self._post(self._deliver, generation, None, str(exc))
            return
        self._post(self._deliver, generation, result, None)

    def _deliver(self, generation, result, error):
        if generation != self.generation:
            self.dropped += 1
            return False
        if error is not None:
            self._on_error(error)
        else:
            self._on_result(result)
        return False
