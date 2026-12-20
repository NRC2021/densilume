"""Edit op ``densitometer``: pinned measurement points (issue #81, PAR-14).

A measurement-only op. It stores up to :data:`MAX_POINTS` pinned
points in the recipe, so they survive a save and a reload with the
file's settings sidecar, and it NEVER changes pixels:

- :data:`MEASUREMENT_ONLY` is True, so :mod:`studio.render` and
  :func:`studio.ops.apply_ops` skip it: it adds no processing step, it
  never breaks a LUT run, and 16/48-bit renders do not refuse a recipe
  that holds it (``studio.render._fused_luts`` skips it too);
- as a second guard, :func:`apply_pil` returns an unchanged work copy and
  :func:`lut` is the identity, so a consumer that does not know the flag
  still renders the same pixels.

Points are file-specific, like retouch strokes (decision D4): they name
positions in one image, so ``studio.recipe_edit.NON_TRANSFERABLE_OPS``
keeps them out of copy/paste and presets.

Schema (``points`` uses the shared ``"points"`` param kind)::

    {"op": "densitometer", "v": 1,
     "points": [[0.25, 0.40, 3], [0.80, 0.10, 1]]}

Each point is ``[x, y, radius]``: ``x``/``y`` are normalised fractions
of the image width/height (decision D2's pattern: 0 = the left/top
edge, 1 = the right/bottom edge; see :func:`studio.measure.pixel_of`)
and ``radius`` is the averaging box side, 1, 3 or 5 px
(:data:`studio.measure.RADII`). The order is the pin order; the UI
numbers points from 1 in that order.

Issue: https://github.com/NRC2021/densilume/issues/81
"""

from .. import adjust, measure
from ._schema import Param, check_params

ID = "densitometer"
VERSION = 1
LABEL = "densitometer"

#: At most this many pinned points (issue #81).
MAX_POINTS = 8

#: Marks the op as never rendering (see the module docstring).
MEASUREMENT_ONLY = True

PARAMS = (Param("points", "points", 0, MAX_POINTS, []),)


def validate(params):
    """Normalised params ``{"points": [[x, y, radius], ...]}``; raises ValueError.

    ``x`` and ``y`` must be in 0..1 and ``radius`` one of 1, 3 or 5
    (normalised to an int). The input is never mutated.
    """
    checked = check_params(ID, params, PARAMS)
    points = []
    for index, point in enumerate(checked["points"]):
        name = f"{ID}.points[{index}]"
        if len(point) != 3:
            raise ValueError(f"{name} must be [x, y, radius], got {point!r}")
        x, y, radius = point
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError(f"{name} x and y must be in 0..1, got {point!r}")
        try:
            radius = measure.check_radius(radius)
        except ValueError:
            raise ValueError(
                f"{name} radius must be one of {measure.RADII}, got {point[2]!r}"
            ) from None
        points.append([x, y, radius])
    return {"points": points}


def is_identity(params):
    """True only with no points: an empty op carries nothing.

    With points it is False even though the op never changes pixels:
    the op still carries data and must not be pruned as a no-op.
    Rendering follows :data:`MEASUREMENT_ONLY`, not this answer.
    """
    return not validate(params)["points"]


def apply_pil(image, params):
    """An unchanged work copy of ``image`` (the op never renders).

    "L" and "RGB" come back as they are; any other mode comes back
    converted to "RGB", like every op at identity (issue #209).
    """
    validate(params)
    return adjust._work_copy(image)


def lut(params):
    """Identity per-channel LUTs (the op never changes a value)."""
    validate(params)
    return [[float(value) for value in range(256)] for _ in range(3)]
