"""Debounced, generation-checked live preview renders (issue #73, PAR-03).

GTK-free so the debounce and stale-drop rules are headless-testable: the
GLib scheduler, the worker thread and the main-thread hop are injectable.
With no injection it uses GLib.timeout_add / threading / GLib.idle_add
and studio.render.render_proxy (looked up at call time, so tests can
patch it). The default render records which engine each op used
(``studio.ops.recording_engines``) and attaches a non-empty record to the
delivered image's ``info`` under ``studio.ops.ENGINES_INFO_KEY``, so the
panel can say what really ran (issue #85 review).

Issue: https://github.com/NRC2021/densilume/issues/73
"""

import threading

#: Delay after the last change before a render starts (plan §3.4).
DEBOUNCE_MS = 120


def _first_image(result):
    """render_proxy may return an image or (image, steps); take the image."""
    return result[0] if isinstance(result, tuple) else result


def _default_render(image, recipe):
    from .. import ops, render

    with ops.recording_engines() as engines:
        result = render.render_proxy(image, recipe)
    if engines:
        if result is image:  # never tag the caller's own image
            result = image.copy()
        result.info[ops.ENGINES_INFO_KEY] = dict(engines)
    return result


class LivePreviewController:
    """Turns a burst of changes into ONE background render; drops stale results.

    ``on_result(image_or_None)`` and ``on_error(message)`` are always called
    on the main thread (through ``post_to_main``). ``image_or_None`` is None
    when there is nothing to show (no source image, or a recipe with no ops).

    A request may carry a ``view``: a callable the worker runs on the
    rendered image, right after the render, to draw what the page shows
    instead of it (Selective colour's affected-area mask, Show clipping;
    issue #295). Such a result is delivered as ``on_result(image, shown)``,
    so the main thread only makes the texture. ``view`` must touch no
    widget: build it on the main thread from a snapshot of the settings
    (``AdjustmentPanel.live_view``). A view that raises is reported through
    ``on_error`` like a failed render, and a view's drawing for an older
    request is dropped with that request's preview.
    """

    def __init__(self, on_result, on_error, render_fn=None, schedule=None,
                 cancel_timer=None, start_worker=None, post_to_main=None,
                 debounce_ms=DEBOUNCE_MS):
        if schedule is None or cancel_timer is None or post_to_main is None:
            import gi

            gi.require_version("GLib", "2.0")
            from gi.repository import GLib
        self._on_result = on_result
        self._on_error = on_error
        self._render = render_fn or _default_render
        self._schedule = schedule or GLib.timeout_add
        self._cancel_timer = cancel_timer or GLib.source_remove
        self._start_worker = start_worker or (
            lambda fn: threading.Thread(target=fn, daemon=True).start()
        )
        self._post = post_to_main or GLib.idle_add
        self._debounce_ms = int(debounce_ms)
        self._timer = None
        self._pending = None
        #: Bumped by every request() and cancel(); a result whose
        #: generation is not current is dropped.
        self.generation = 0
        #: How many finished renders were dropped as stale (for tests).
        self.dropped = 0

    def request(self, image, recipe, view=None):
        """Schedule a render of ``recipe`` on ``image`` after the debounce.

        ``view`` (optional) runs on the worker after the render; see the
        class docstring (issue #295).
        """
        from ..recipe import Recipe

        self.generation += 1
        self._stop_timer()
        snapshot = Recipe.from_dict(recipe.to_dict())  # later edits never leak in
        self._pending = (image, snapshot, view)
        self._timer = self._schedule(self._debounce_ms, self._fire)

    def cancel(self):
        """Forget the pending render; any render still running is dropped."""
        self.generation += 1
        self._stop_timer()
        self._pending = None

    def _stop_timer(self):
        if self._timer is not None:
            self._cancel_timer(self._timer)
            self._timer = None

    def _fire(self):
        self._timer = None
        pending, self._pending = self._pending, None
        if pending is None:
            return False
        image, recipe, view = pending
        if image is None or not recipe.ops:
            self._on_result(None)
            return False
        generation = self.generation
        self._start_worker(lambda: self._work(generation, image, recipe, view))
        return False  # one-shot GLib timeout

    def _work(self, generation, image, recipe, view=None):
        shown = None
        try:
            result = _first_image(self._render(image, recipe))
            if view is not None and generation == self.generation:
                # Drawn here, never on the main thread (issue #295). A
                # request that is already stale skips the drawing; its
                # result is dropped on delivery either way.
                shown = view(result)
        except Exception as exc:  # reported on the main thread, never raised
            self._post(self._deliver, generation, None, str(exc))
            return
        self._post(self._deliver, generation, result, None, shown)

    def _deliver(self, generation, image, error, shown=None):
        if generation != self.generation:
            self.dropped += 1
            return False
        if error is not None:
            self._on_error(error)
        elif shown is not None:
            self._on_result(image, shown)
        else:
            self._on_result(image)
        return False
