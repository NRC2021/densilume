"""Canvas pipettes for the Adjustments panel (issue #80, PAR-13).

One :class:`PipetteController` per page (the Preview window and the
Edit pane) joins three things that do not know each other:

- the panel's pipette toggles (White balance ``Add Point``, Levels
  ``Pick Black Point`` / ``Pick White Point``, Selective colour
  ``Pick Hue``), which ask to arm a pick;
- the :class:`~studio.ui.preview_canvas.PreviewCanvas`, which reports
  the click (``on_pick``) and pin drags (``on_pin_moved``);
- the image the recipe applies to, which the page supplies through
  ``get_image()`` together with ``get_box()`` — where that image sits
  on the canvas, ``(x0, y0, width, height)`` in preview px (the
  selected exposure's box in the Preview window; the whole base image
  in the Edit pane).

A pick is ONE-SHOT: arming switches the canvas to the pick tool, the
next click inside the image samples it and the previous tool comes
back. Samples come from :func:`studio.pipettes.sample_for`, i.e. from
the image as the target op sees it (rendered through the ops before
it), never from the raw source. Each pick, move or removal reaches
the panel as ONE tool call, hence one "changed" (one undo step in the
Edit pane).

Background sampling (issue #298). The Edit pane samples the full-size
file, so the render in front of the target op (Smart Heal above all)
can take seconds. With ``background=True`` a pick or pin move that
needs that render runs it on a worker thread
(``threading.Thread(daemon=True)``) and applies the result on the
window thread through ``GLib.idle_add``; a sample that needs no render
(nothing before the target op, or the cached render) is still read at
once. The values are exactly the synchronous ones: the worker samples
the image and a snapshot of the recipe as they were at the click.
While a sample is being read, a further click or pin drop is ignored
(the pipette keeps waiting; a dropped pin goes back to its point). The
result is applied only if, back on the window thread, the image is the
same object and the ops before the target op are unchanged (for a pin
move, the points too); otherwise it is dropped with ``STALE_TEXT``. A
change to the target op or a later one keeps the pick, since the
sample a new click would read is the same. The Preview window works in
the background too (issue #177): its crop is smaller, but Smart Heal on
an ``Ultra`` preview still takes seconds. ``get_image()`` must therefore
return the same object while the picture has not changed.

The neutral points are drawn as numbered canvas pins
(:meth:`refresh_markers`) whenever the White balance tool's points
change, and dragging a pin re-samples it at its new spot. Pins are
placed in ``get_marker_box()`` when the page supplies one (the Preview
window holds the drag-start box there while an exposure box is moved
or resized, so the markers stay on their spot of film), else in
``get_box()``.

A pick also interrupts a canvas tool that owns the canvas through
``tools._common.claim_canvas`` (the Retouch brush, the densitometer's
``Pick``, issue #81): arming takes the canvas's ``on_pick`` for the one
click and gives it back afterwards, unless another canvas tool took the
canvas while the pipette waited, which is the user's newer choice.

Issue: https://github.com/NRC2021/densilume/issues/80
Issue: https://github.com/NRC2021/densilume/issues/177
Issue: https://github.com/NRC2021/densilume/issues/179
"""

import json
import threading

from .. import pipettes
from ..recipe import Recipe
from .tools.neutral_tool import ADD_POINT_FULL_TOOLTIP, format_gains
from .tools._common import canvas_owner

# --- status wording (issue #80 — quoted verbatim in the user manual) -----

ARMED_TEXT = {
    "neutral": "Click a neutral grey in the image to add neutral point {number}.",
    "black": "Click the spot that should be black.",
    "white": "Click the spot that should be white.",
    "hue": "Click a colour in the image to centre {range} on it.",
}
OUTSIDE_TEXT = "Click inside the image — the pipette is still waiting."
NO_IMAGE_TEXT = "Open an image or select an exposure before using a pipette."
POINT_ADDED_TEXT = "Neutral point {number} added — white-balance gains {gains}."
POINT_MOVED_TEXT = "Neutral point {number} moved — white-balance gains {gains}."
LEVELS_PICKED_TEXT = {
    "black": "Black point set per channel: R {r} · G {g} · B {b}.",
    "white": "White point set per channel: R {r} · G {g} · B {b}.",
}
HUE_PICKED_TEXT = "{range} is now centred on hue {hue}°."
# Issue #179: a grey has no hue, so the range keeps the one it has.
HUE_GREY_TEXT = "That spot is grey, so it has no hue to pick. {range} stays at {hue}°."
PICK_FAILED_TEXT = "Could not use that pick: {message}"
# Issue #298: a pick read off the window thread.
SAMPLING_TEXT = "Reading the picked spot…"
BUSY_TEXT = "Still reading the last pick — click again when it is done."
STALE_TEXT = "The picture changed before the pick was read, so it was not used — pick again."


class _SampleJob:
    """One background sample: what it reads and how its result is used."""

    def __init__(self, image, key, kind, frac, apply, failed, still_valid, radius):
        self.image = image
        self.key = key
        self.kind = kind
        self.frac = frac
        self.apply = apply
        self.failed = failed
        self.still_valid = still_valid
        self.radius = radius


class PipetteController:
    """Arms canvas picks for the panel's pipettes and keeps the pins in sync."""

    def __init__(
        self, canvas, panel, get_image, get_box, set_status, set_tool=None,
        get_marker_box=None, background=False, start_worker=None, post_to_main=None,
    ):
        self._canvas = canvas
        self._panel = panel
        self._get_image = get_image
        self._get_box = get_box
        self._get_marker_box = get_marker_box if get_marker_box is not None else get_box
        self._set_status = set_status
        self._set_tool = set_tool if set_tool is not None else canvas.set_tool
        self._armed = None
        self._restore_tool = None
        #: Issue #81: the canvas's ``on_pick`` and its canvas-tool owner
        #: at arming time, handed back when the pick ends.
        self._restore_pick = None
        self._restore_owner = None
        #: (key, image, rendered): the last op-input render, so dragging
        #: a pin on a big file does not re-render the ops before it.
        self._cache = None
        #: Issues #298, #177: render off the window thread (both pages).
        self._background = bool(background)
        self._start_worker = start_worker or (
            lambda fn: threading.Thread(target=fn, daemon=True).start()
        )
        if post_to_main is None:
            import gi

            gi.require_version("GLib", "2.0")
            from gi.repository import GLib

            post_to_main = GLib.idle_add
        self._post = post_to_main
        #: The _SampleJob being read on the worker, or None.
        self._job = None
        self._previous_on_pick = canvas.on_pick
        canvas.on_pick = self._on_pick
        canvas.on_pin_moved = self._on_pin_moved
        panel.set_pick_handler(self.arm)
        self._neutral = panel.tools["neutral"]
        self._levels = panel.tools["levels"]
        self._selective_color = panel.tools["selective_color"]
        self._neutral.on_points_changed = self.refresh_markers

    # --- arming -----------------------------------------------------------

    @property
    def armed(self):
        """The armed pipette kind, or None."""
        return self._armed

    @property
    def busy(self):
        """True while a pick or pin move is being read off the window thread."""
        return self._job is not None

    def arm(self, kind):
        """Wait for one canvas click for ``kind``; None disarms."""
        if kind is None:
            self.disarm()
            return
        if kind not in pipettes.KINDS:
            raise ValueError(f"pipette kind must be one of {pipettes.KINDS}, got {kind!r}")
        if self._get_image() is None or self._get_box() is None:
            self._panel.show_armed(None)
            self._set_status(NO_IMAGE_TEXT)
            return
        if self._armed is None:
            self._restore_tool = self._canvas.get_tool()
            # Issue #81: the click is this pipette's even when another
            # canvas tool (the densitometer's Pick) holds ``on_pick``.
            self._restore_pick = self._canvas.on_pick
            self._restore_owner = canvas_owner(self._canvas)
            self._canvas.on_pick = self._on_pick
        self._armed = kind
        if self._canvas.get_tool() != "pick":
            self._set_tool("pick")
        self._panel.show_armed(kind)
        number = len(self._neutral.points()) + 1
        self._set_status(
            ARMED_TEXT[kind].format(
                number=number, range=self._selective_color.selected_range_label()
            )
        )

    def disarm(self):
        """Stop waiting; the canvas gets its previous tool back.

        Only while the canvas is still on the pick tool this pipette
        switched to: a tool chosen while the pipette waited (the Retouch
        brush, the densitometer's Pick, the Preview window's tool
        buttons) is the user's newer choice and stays. The canvas's
        ``on_pick`` goes back to its holder at arming time on the same
        terms (issue #81).
        """
        restore = self._restore_tool
        restore_pick = self._restore_pick
        was_armed = self._armed is not None
        # Issue #81: a canvas tool that claimed the canvas meanwhile now
        # owns it, its tool mode and its on_pick: leave them alone.
        same_owner = canvas_owner(self._canvas) is self._restore_owner
        self._armed = None
        self._restore_tool = None
        self._restore_pick = None
        self._restore_owner = None
        if was_armed and same_owner and self._canvas.on_pick == self._on_pick:
            self._canvas.on_pick = restore_pick
        if (
            was_armed
            and same_owner
            and restore is not None
            and self._canvas.get_tool() == "pick"
            and restore != "pick"
        ):
            self._set_tool(restore)
        self._panel.show_armed(None)

    # --- geometry + sampling ----------------------------------------------

    def _fraction(self, x, y, clamp=False):
        """Preview px -> normalised image fractions, or None outside the image."""
        box = self._get_box()
        if box is None:
            return None
        x0, y0, width, height = (float(value) for value in box)
        if width <= 0 or height <= 0:
            return None
        fx = (float(x) - x0) / width
        fy = (float(y) - y0) / height
        if clamp:
            return (min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0))
        if not (0.0 <= fx < 1.0 and 0.0 <= fy < 1.0):
            return None
        return (fx, fy)

    @staticmethod
    def _source_key(image, recipe, target):
        """The cache key of ``image`` rendered through the ops before ``target``."""
        count = pipettes.ops_before(recipe, target)
        return (id(image), image.size, json.dumps(recipe.ops[:count], sort_keys=True))

    def _cached_source(self, key, image):
        if self._cache is not None and self._cache[0] == key and self._cache[1] is image:
            return self._cache[2]
        return None

    def _sample_then(
        self, kind, frac, apply, failed, still_valid=None, radius=None
    ):
        """Read ``kind``'s sample at ``frac``, then call ``apply(rgb)``.

        ``radius`` None is the kind's own box (``pipettes.sample_radius``).
        Synchronous (``apply`` runs before this returns) unless the
        controller works in the background AND the sample needs a
        render: then the render runs on a worker and ``apply`` runs
        later on the window thread, only if the sample is still current
        (issue #298). ``failed(message_or_None)`` runs instead when the
        sample cannot be used: a message for an error, None for a
        result made stale meanwhile. Raises ValueError (synchronously)
        when there is no image or no valid recipe.
        """
        image = self._get_image()
        if image is None:
            raise ValueError("no image to sample")
        recipe = self._panel.get_recipe()
        target = pipettes.TARGET_OP[kind]
        key = self._source_key(image, recipe, target)
        source = self._cached_source(key, image)
        if source is None and (
            not self._background or pipettes.ops_before(recipe, target) == 0
        ):
            source = pipettes.op_input(image, recipe, target)  # no render needed
            self._cache = (key, image, source)
        if source is not None:
            apply(self._read_box(source, kind, frac, radius))
            return
        # Snapshot: later edits on the window thread never leak into the
        # worker's render (the LivePreviewController does the same).
        snapshot = Recipe.from_dict(recipe.to_dict())
        job = _SampleJob(image, key, kind, frac, apply, failed, still_valid, radius)
        self._job = job
        self._set_status(SAMPLING_TEXT)
        self._start_worker(lambda: self._read_sample(job, snapshot, target))

    @staticmethod
    def _read_box(source, kind, frac, radius):
        """``kind``'s sample of the rendered ``source`` at ``frac``."""
        if radius is None:
            radius = pipettes.sample_radius(kind, source.size)
        return pipettes.sample_mean(source, *frac, radius)

    def _read_sample(self, job, recipe, target):
        """Worker thread: render and sample, then hand back to the window thread."""
        try:
            source = pipettes.op_input(job.image, recipe, target)
            rgb = self._read_box(source, job.kind, job.frac, job.radius)
        except Exception as exc:  # reported on the window thread, never raised
            self._post(self._sample_done, job, None, None, str(exc))
            return
        self._post(self._sample_done, job, source, rgb, None)

    def _job_is_current(self, job):
        """True when ``job``'s sample is what a click now would read."""
        image = self._get_image()
        if image is not job.image:
            return False
        try:
            recipe = self._panel.get_recipe()
            key = self._source_key(image, recipe, pipettes.TARGET_OP[job.kind])
        except ValueError:
            return False
        if key != job.key:
            return False
        return job.still_valid is None or job.still_valid()

    def _sample_done(self, job, source, rgb, error):
        """Window thread: apply a finished sample, or drop it."""
        if job is not self._job:
            return False
        self._job = None
        if error is not None:
            job.failed(error)
        elif not self._job_is_current(job):
            job.failed(None)
        else:
            self._cache = (job.key, job.image, source)
            try:
                job.apply(rgb)
            except ValueError as exc:
                job.failed(str(exc))
        return False  # one-shot idle callback

    def pick_neutral_point(self, x, y, apply, failed, radius=pipettes.SAMPLE_RADIUS):
        """Read a ``neutral.points`` entry at preview px ``(x, y)``; False outside.

        ``apply(point)`` gets it, or ``failed(message_or_None)`` runs, by
        the rules of a pipette click (:meth:`_sample_then`): at once when
        nothing has to be rendered first, else when the worker is done.
        ``radius=0`` samples the single pixel (the Preview window's
        ``Use as white balance`` flow, so its one-point gains match the
        RGB readout exactly). While another pick is being read this one
        is not used (``BUSY_TEXT``). Raises ValueError on an unusable
        sample read at once.
        """
        frac = self._fraction(x, y)
        if frac is None:
            return False
        if self.busy:
            self._set_status(BUSY_TEXT)
            return True
        self._sample_then(
            "neutral", frac,
            apply=lambda rgb: apply(pipettes.neutral_point(*frac, rgb)),
            failed=failed,
            radius=radius,
        )
        return True

    # --- canvas hooks -----------------------------------------------------

    def _on_pick(self, x, y):
        kind = self._armed
        if kind is None:
            if self._previous_on_pick is not None:
                self._previous_on_pick(x, y)
            return
        frac = self._fraction(x, y)
        if frac is None:
            self._set_status(OUTSIDE_TEXT)
            return  # still armed: let the user try again
        if self.busy:
            self._set_status(BUSY_TEXT)
            return  # still armed: one pick at a time (issue #298)
        self.disarm()
        apply = self._pick_applier(kind, frac)
        try:
            self._sample_then(
                kind, frac,
                apply=apply,
                failed=self._pick_failed,
            )
        except ValueError as exc:
            self._pick_failed(str(exc))

    def _pick_applier(self, kind, frac):
        """What to do with the sample of a ``kind`` pick, decided at the click.

        A hue goes to the custom range selected then, even if another one
        is selected by the time a background sample is read (issue #179).
        """
        if kind == "hue":
            name = self._selective_color.selected_range()
            label = self._selective_color.selected_range_label()
            return lambda rgb: self._apply_hue(name, label, rgb)
        return lambda rgb: self._apply_pick(kind, frac, rgb)

    def _apply_hue(self, name, label, rgb):
        """Centre custom range ``name`` on the sample's hue; a grey changes nothing."""
        hue = pipettes.picked_hue(rgb)
        if hue is None:
            kept = int(round(self._selective_color.range_center(name))) % 360
            self._set_status(HUE_GREY_TEXT.format(range=label, hue=kept))
            return
        self._selective_color.set_range_center(name, hue)
        self._set_status(HUE_PICKED_TEXT.format(range=label, hue=hue))

    def _apply_pick(self, kind, frac, rgb):
        """Use a pick's sample: add a neutral point or set black/white."""
        if kind == "neutral":
            point = pipettes.neutral_point(*frac, rgb)
            if not self._neutral.add_point(point):
                # Four points already (an undo while the pick was read):
                # say so rather than leave "Reading the picked spot…".
                self._pick_failed(ADD_POINT_FULL_TOOLTIP)
                return
            gains = self._neutral.get_op()["gains"]
            self._set_status(
                POINT_ADDED_TEXT.format(
                    number=len(self._neutral.points()), gains=format_gains(gains)
                )
            )
        else:
            self._levels.apply_pick(kind, rgb)
            r, g, b = (int(round(value)) for value in rgb)
            self._set_status(LEVELS_PICKED_TEXT[kind].format(r=r, g=g, b=b))

    def _pick_failed(self, message):
        """A pick that cannot be used: an error message, or None when stale."""
        if message is None:
            self._set_status(STALE_TEXT)
        else:
            self._set_status(PICK_FAILED_TEXT.format(message=message))

    def _on_pin_moved(self, index, x, y):
        """A pin drag ended: re-sample there and move the point (one change)."""
        frac = self._fraction(x, y, clamp=True)
        if self.busy:
            self._set_status(BUSY_TEXT)
            self.refresh_markers()  # put the pin back where its point is
            return
        points = self._neutral.points()

        def failed(message):
            self._pick_failed(message)
            self.refresh_markers()  # put the pin back where its point is

        try:
            if frac is None:
                raise ValueError("no image to sample")
            self._sample_then(
                "neutral", frac,
                apply=lambda rgb: self._apply_move(index, frac, rgb),
                failed=failed,
                still_valid=lambda: self._neutral.points() == points,
            )
        except ValueError as exc:
            failed(str(exc))

    def _apply_move(self, index, frac, rgb):
        """Use a pin move's sample: move point ``index`` there."""
        point = pipettes.neutral_point(*frac, rgb)
        if self._neutral.move_point(index, point):
            gains = self._neutral.get_op()["gains"]
            self._set_status(
                POINT_MOVED_TEXT.format(number=index + 1, gains=format_gains(gains))
            )
            return
        self.refresh_markers()  # put the pin back where its point is

    # --- markers ----------------------------------------------------------

    def refresh_markers(self):
        """Draw one numbered pin per neutral point (none without an image)."""
        points = self._neutral.points()
        box = self._get_marker_box()
        if not points or box is None:
            self._canvas.clear_pins()
            return
        x0, y0, width, height = (float(value) for value in box)
        self._canvas.set_pins([
            {
                "x": x0 + point["x"] * width,
                "y": y0 + point["y"] * height,
                "label": str(index + 1),
            }
            for index, point in enumerate(points)
        ])
