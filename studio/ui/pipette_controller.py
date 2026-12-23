"""Canvas pipettes for the Adjustments panel (issue #80, PAR-13).

One :class:`PipetteController` per page (the Preview window and the
Edit pane) joins three things that do not know each other:

- the panel's pipette toggles (White balance ``Add Point``, Levels
  ``Pick Black Point`` / ``Pick White Point``), which ask to arm a pick;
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
"""

import json

from .. import pipettes
from .tools._common import canvas_owner
from .tools.neutral_tool import format_gains

# --- status wording (issue #80 — quoted verbatim in the user manual) -----

ARMED_TEXT = {
    "neutral": "Click a neutral grey in the image to add neutral point {number}.",
    "black": "Click the spot that should be black.",
    "white": "Click the spot that should be white.",
}
OUTSIDE_TEXT = "Click inside the image — the pipette is still waiting."
NO_IMAGE_TEXT = "Open an image or select an exposure before using a pipette."
POINT_ADDED_TEXT = "Neutral point {number} added — white-balance gains {gains}."
POINT_MOVED_TEXT = "Neutral point {number} moved — white-balance gains {gains}."
LEVELS_PICKED_TEXT = {
    "black": "Black point set per channel: R {r} · G {g} · B {b}.",
    "white": "White point set per channel: R {r} · G {g} · B {b}.",
}
PICK_FAILED_TEXT = "Could not use that pick: {message}"


class PipetteController:
    """Arms canvas picks for the panel's pipettes and keeps the pins in sync."""

    def __init__(
        self, canvas, panel, get_image, get_box, set_status, set_tool=None,
        get_marker_box=None,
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
        self._previous_on_pick = canvas.on_pick
        canvas.on_pick = self._on_pick
        canvas.on_pin_moved = self._on_pin_moved
        panel.set_pick_handler(self.arm)
        self._neutral = panel.tools["neutral"]
        self._levels = panel.tools["levels"]
        self._neutral.on_points_changed = self.refresh_markers

    # --- arming -----------------------------------------------------------

    @property
    def armed(self):
        """The armed pipette kind, or None."""
        return self._armed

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
        self._set_status(ARMED_TEXT[kind].format(number=number))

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

    def sample(self, kind, fx, fy, radius=pipettes.SAMPLE_RADIUS):
        """``kind``'s sample at a normalised point, where its op acts.

        Raises ValueError when there is no image (or the pick is bad).
        """
        image = self._get_image()
        if image is None:
            raise ValueError("no image to sample")
        recipe = self._panel.get_recipe()
        target = pipettes.TARGET_OP[kind]
        count = pipettes.ops_before(recipe, target)
        key = (id(image), image.size, json.dumps(recipe.ops[:count], sort_keys=True))
        if self._cache is not None and self._cache[0] == key and self._cache[1] is image:
            source = self._cache[2]
        else:
            source = pipettes.op_input(image, recipe, target)
            self._cache = (key, image, source)
        return pipettes.sample_mean(source, fx, fy, radius)

    def neutral_point_at(self, x, y, radius=pipettes.SAMPLE_RADIUS):
        """A ``neutral.points`` entry for preview px ``(x, y)``, or None outside.

        ``radius=0`` samples the single pixel (the Preview window's
        ``Use as white balance`` flow, so its one-point gains match the
        RGB readout exactly). Raises ValueError on an unusable sample.
        """
        frac = self._fraction(x, y)
        if frac is None:
            return None
        return pipettes.neutral_point(*frac, self.sample("neutral", *frac, radius))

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
        self.disarm()
        try:
            rgb = self.sample(kind, *frac)
            if kind == "neutral":
                point = pipettes.neutral_point(*frac, rgb)
                if not self._neutral.add_point(point):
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
        except ValueError as exc:
            self._set_status(PICK_FAILED_TEXT.format(message=exc))

    def _on_pin_moved(self, index, x, y):
        """A pin drag ended: re-sample there and move the point (one change)."""
        frac = self._fraction(x, y, clamp=True)
        try:
            if frac is None:
                raise ValueError("no image to sample")
            point = pipettes.neutral_point(*frac, self.sample("neutral", *frac))
            if self._neutral.move_point(index, point):
                gains = self._neutral.get_op()["gains"]
                self._set_status(
                    POINT_MOVED_TEXT.format(number=index + 1, gains=format_gains(gains))
                )
                return
        except ValueError as exc:
            self._set_status(PICK_FAILED_TEXT.format(message=exc))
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
