"""Histograms of the picture Levels and Curves receive (issue #177).

With a negative conversion on, those two tools work on the converted
positive, so their histograms must show that and not the orange-cast
negative. :func:`count_stages` renders the picture up to each tool and
counts it; :class:`StageHistograms` runs that on a worker thread a
moment after the last change and drops every result that is out of date.

The counts are made from the live preview's reduced copy
(``render.proxy_image``), so a slider drag never renders the full-size
file. What runs before the conversion (Smart Heal, retouching) is by far
the slowest part and seldom changes, so its picture is kept.

GTK-free: the GLib timer, the worker thread and the hop to the main
thread are injectable, as in :mod:`studio.ui.live_preview`.

Issue: https://github.com/NRC2021/densilume/issues/177

Run from the repo root:

    python3 -m unittest tests.test_converted_measure -v
"""

import json
import threading
import traceback

from .. import adjust, auto, ops
from ..recipe import Recipe
from ..render import proxy_image
from .auto_runner import AutoToneRunner
from .live_preview import DEBOUNCE_MS

#: The tools with a histogram, by op id.
HISTOGRAM_OPS = ("levels", "curves")

#: The op whose input is kept between counts.
_CONVERSION_OP = "invert"


def split_at_conversion(recipe):
    """``recipe`` as two: the ops before the negative conversion, and the rest."""
    position = ops.CANONICAL_ORDER.index(_CONVERSION_OP)
    before, rest = [], []
    for op in recipe.ops:
        runs_first = ops.CANONICAL_ORDER.index(op["op"]) < position
        (before if runs_first else rest).append(op)
    return Recipe(ops=before), Recipe(ops=rest)


def count_stages(unconverted, recipe):
    """``{op id: adjust.histogram}`` of what each histogram tool receives.

    ``unconverted`` is the picture the conversion receives and ``recipe``
    holds the conversion and the ops after it.
    """
    return {
        op_id: adjust.histogram(auto.measurement_image(unconverted, recipe, before=op_id))
        for op_id in HISTOGRAM_OPS
    }


class StageHistograms:
    """Counts off the main thread; ``on_counts(counts_or_None)`` runs on it.

    ``counts`` is ``{op id: histogram}`` for :data:`HISTOGRAM_OPS`, or
    None when the picture could not be rendered (the live preview reports
    why). Only the newest request is ever delivered.
    """

    def __init__(self, on_counts, schedule=None, cancel_timer=None,
                 start_worker=None, post_to_main=None, debounce_ms=DEBOUNCE_MS):
        if schedule is None or cancel_timer is None:
            import gi

            gi.require_version("GLib", "2.0")
            from gi.repository import GLib
        self._schedule = schedule or GLib.timeout_add
        self._cancel_timer = cancel_timer or GLib.source_remove
        self._debounce_ms = int(debounce_ms)
        self._timer = None
        self._runner = AutoToneRunner(
            on_counts,
            lambda _message: on_counts(None),
            start_worker=start_worker,
            post_to_main=post_to_main,
        )
        #: ``(source, key, picture)``: the last picture the conversion received.
        self._unconverted = None
        self._lock = threading.Lock()

    def request_converted(self, source, recipe, single_band=False):
        """Count ``source`` rendered up to each tool under ``recipe``."""
        snapshot = Recipe.from_dict(recipe.to_dict())  # later edits never leak in
        self._start(lambda: self._count_converted(source, snapshot, single_band))

    def request_source(self, source):
        """Count ``source`` itself, whole, for every tool."""
        self._start(lambda: dict.fromkeys(HISTOGRAM_OPS, adjust.histogram(source)))

    def cancel(self):
        """Forget the counts asked for; any still being made are dropped."""
        if self._timer is not None:
            self._cancel_timer(self._timer)
            self._timer = None
        self._runner.cancel()

    def forget_source(self):
        """:meth:`cancel`, and let go of the picture kept between counts."""
        self.cancel()
        self._unconverted = None

    def _start(self, job):
        self.cancel()
        self._timer = self._schedule(self._debounce_ms, self._fire, job)

    def _fire(self, job):
        self._timer = None
        self._runner.request(job)
        return False  # one-shot GLib timeout

    def _count_converted(self, source, recipe, single_band):
        """Worker thread: the counts of ``source`` under ``recipe``."""
        try:
            before, rest = split_at_conversion(recipe)
            return count_stages(self._get_unconverted(source, before, single_band), rest)
        except ValueError:
            raise  # a setting this picture cannot render: the live preview says so
        except Exception:
            traceback.print_exc()
            raise

    def _get_unconverted(self, source, before, single_band):
        """The preview copy of ``source`` with the ops before the conversion done."""
        key = (json.dumps(before.ops, sort_keys=True), single_band)
        with self._lock:  # a second worker waits for the first one's picture
            kept = self._unconverted
            if kept is not None and kept[0] is source and kept[1] == key:
                return kept[2]
            picture = proxy_image(source)
            if single_band:
                # A grey file renders as one grey channel (studio.render).
                picture = picture.convert("L")
            picture = auto.measurement_image(picture, before, before=_CONVERSION_OP)
            self._unconverted = (source, key, picture)
            return picture
