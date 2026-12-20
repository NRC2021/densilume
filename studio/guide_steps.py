"""Guided edit workflow — the step model (issue #104, PAR-54).

The guide walks a user through editing one frame: what the steps are
(:data:`STEPS`) and how the user moves through them
(:class:`GuideState`). Pure stdlib — no GTK, and it never takes or
returns a recipe; the recipe stays wherever the host keeps it.

The step order follows :data:`studio.ops.CANONICAL_ORDER` (decision
D5: issue #104's prose lists a different order, but its own acceptance
criterion — the steps flatten to the canonical order — is the one that
counts). Each step's ``op_ids`` are in canonical order across the whole
list. A step may name an op before its issue lands (``retouch``,
issue #96); such ids simply are not in the registry yet.

Issue: https://github.com/NRC2021/densilume/issues/104

Run from the repo root:

    python3 -m unittest tests.test_guide_steps -v
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    """One page of the guided workflow. Construction raises ValueError."""

    id: str
    title: str
    body: str
    op_ids: tuple[str, ...]

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id:
            raise ValueError(f"step id must be a non-empty string, got {self.id!r}")
        if not isinstance(self.title, str) or not self.title:
            raise ValueError(
                f"step title must be a non-empty string, got {self.title!r}"
            )
        if not isinstance(self.body, str) or not self.body:
            raise ValueError(f"step body must be a non-empty string, got {self.body!r}")
        if not isinstance(self.op_ids, tuple) or not all(
            isinstance(op_id, str) and op_id for op_id in self.op_ids
        ):
            raise ValueError(
                f"step op_ids must be a tuple of non-empty strings, got {self.op_ids!r}"
            )


#: The guided-edit steps, in canonical op order.
STEPS: tuple[Step, ...] = (
    Step(
        "frame",
        "Frame the photo",
        "Set the crop and rotation so the photo fills the frame. Drag the "
        "frame handles to trim away the borders and the film edge. Every "
        "later step works inside this crop.",
        ("geometry",),
    ),
    Step(
        "restoration",
        "Repair defects",
        "Remove dust, scratches and small blemishes from the scan. Work "
        "zoomed in so you can see what each repair changes. Repair a large "
        "damaged area in small pieces rather than all at once.",
        ("defect_repair", "retouch"),
    ),
    Step(
        "negative",
        "Invert the negative",
        "Turn the scanned negative into a positive image. Do this before "
        "the balance and tone steps, which expect a positive image.",
        ("invert",),
    ),
    Step(
        "balance",
        "Balance the colours",
        "Set the white balance so the film base reads as neutral. Then "
        "pick a film look if you want one, or leave it off to keep the "
        "colours as scanned.",
        ("neutral", "film_look"),
    ),
    Step(
        "tone",
        "Shape the tone",
        "Set the black point, the white point and the midtones so the "
        "photo has a full range. Use the curves when the levels alone "
        "cannot give the contrast you want.",
        ("levels", "curves"),
    ),
    Step(
        "colour",
        "Adjust the colour",
        "Adjust the saturation and the colour balance once the tone is "
        "set. Keep the changes small and check each one against the "
        "preview.",
        ("color_balance", "selective_color", "to_grey", "saturation"),
    ),
    Step(
        "local_contrast",
        "Raise local contrast",
        "Raise the contrast in the midtones so texture and detail stand "
        "out. Too much of it draws dark halos around strong edges, so "
        "ease it back if the edges look ringed.",
        ("adaptive_contrast",),
    ),
    Step(
        "grain",
        "Reduce grain and noise",
        "Smooth away film grain and scan noise if they distract from the "
        "photo. Keep the strength low, because a strong setting also "
        "softens fine detail.",
        ("grain",),
    ),
    Step(
        "sharpen",
        "Sharpen the image",
        "Sharpen last, after every other change, so the edges stay clean. "
        "Too much sharpening leaves bright halos along high-contrast "
        "edges.",
        ("sharpen",),
    ),
    Step(
        "output",
        "Export the scan",
        "Choose the format, bit depth and colour profile for the finished "
        "scan. The export is written as a new file; the original scan is "
        "never changed.",
        (),
    ),
)


class GuideState:
    """Navigation through the guided edit steps (issue #104).

    Pure navigation: it never takes or returns a recipe. The state is a
    cursor over ``steps`` plus one past-the-end position where the
    guide is :attr:`done`; :attr:`current` then stays on the last step.

    - :attr:`current` — the step shown now;
    - :meth:`next` — advance, returning the new current step, or
      ``None`` when the guide becomes (or stays) done;
    - :meth:`back` — step back, returning the new current step, or
      ``None`` at the first step; from done it cancels the finished
      state and returns the last step;
    - :meth:`skip` — like :meth:`next`, but records the step it leaves
      in :attr:`skipped`. A step on screen is never skipped, so
      :meth:`back` drops the step it lands on from that list.

    Construction raises ``ValueError`` unless ``steps`` is a non-empty
    sequence of :class:`Step`.
    """

    def __init__(self, steps):
        try:
            collected = tuple(steps)
        except TypeError:
            raise ValueError(
                f"steps must be a sequence of Step, got {steps!r}"
            ) from None
        if not collected:
            raise ValueError("steps must not be empty")
        for step in collected:
            if not isinstance(step, Step):
                raise ValueError(f"steps must hold Step objects, got {step!r}")
        self._steps = collected
        self._index = 0
        self._done = False
        self._skipped = []

    @property
    def current(self) -> Step:
        """The step shown now (the last one once the guide is done)."""
        return self._steps[self._index]

    @property
    def skipped(self) -> list[Step]:
        """The steps skipped so far, in the order they were skipped."""
        return list(self._skipped)

    @property
    def done(self) -> bool:
        """True once the user has moved past the last step."""
        return self._done

    def next(self) -> Step | None:
        """Advance to the next step.

        Returns the new current step, or ``None`` when the guide
        becomes done (that is, from the last step) or is already done,
        which changes nothing.
        """
        if self._done:
            return None
        if self._index == len(self._steps) - 1:
            self._done = True
            return None
        self._index += 1
        return self._steps[self._index]

    def back(self) -> Step | None:
        """Step back to the previous step.

        Returns the new current step, or ``None`` at the first step,
        which changes nothing. From the done state this cancels it and
        returns the last step. The step landed on is removed from
        :attr:`skipped`, since it is on screen again.
        """
        if self._done:
            self._done = False
            self._unskip(self._index)
            return self._steps[self._index]
        if self._index == 0:
            return None
        self._index -= 1
        self._unskip(self._index)
        return self._steps[self._index]

    def skip(self) -> Step | None:
        """Skip the current step and advance past it.

        The step left behind is recorded in :attr:`skipped` (at most
        once). Returns the new current step, or ``None`` when the guide
        becomes or stays done, exactly like :meth:`next`.
        """
        if self._done:
            return None
        current = self._steps[self._index]
        if current not in self._skipped:
            self._skipped.append(current)
        return self.next()

    def _unskip(self, index):
        """Drop the step at ``index`` from the skipped list, if there."""
        step = self._steps[index]
        if step in self._skipped:
            self._skipped.remove(step)
