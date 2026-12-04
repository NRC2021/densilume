"""Edit op ``curves``: gradation curves, master and R/G/B (issue #78, PAR-11).

Four independent 1-D curves -- ``master`` plus ``r``/``g``/``b`` -- each
a list of control points ``[in, out]`` in 0..255. The points are
interpolated with a Fritsch--Carlson monotone cubic (the published
1980 method: monotone data gives a monotone curve, no overshoot) and
sampled to 256 entries per channel, so the op joins the per-channel
LUT run (issue #72).

Semantics: the per-channel curve applies first, the master curve last
(``out = master(channel(v))``), so the master grade shapes the final
value. On a single-band ``L`` image the three composed tables must
agree before anything is applied -- the same rule the render engine's
L-mode fusion uses -- and disagreeing per-channel curves raise
ValueError rather than silently dropping part of the edit.

Endpoints are pinned: every curve starts at ``[0, 0]`` and ends at
``[255, 255]``, in-values are strictly increasing and out-values
non-decreasing. That contract is what makes the sampled curve monotone
and keeps every LUT entry inside 0..255.

Issue: https://github.com/NRC2021/densilume/issues/78
"""

import bisect

from PIL import Image

from ._schema import Param, check_params

ID = "curves"
VERSION = 1
LABEL = "curves"

#: The four curve slots, in recipe-param order.
CHANNELS = ("master", "r", "g", "b")

#: The default straight-through curve; identity at the defaults.
DEFAULT_POINTS = [[0, 0], [255, 255]]

PARAMS = tuple(
    Param(name, "points", 2, None, [list(point) for point in DEFAULT_POINTS])
    for name in CHANNELS
)


def validate(params):
    """Normalised params; raises ValueError on any malformed curve."""
    p = check_params(ID, params, PARAMS)
    for name in CHANNELS:
        _check_curve(name, p[name])
    return p


def _check_curve(name, points):
    """One channel's contract: pinned ends, strict ins, non-decreasing outs."""
    label = f"{ID}.{name}"
    for entry in points:
        if len(entry) != 2:
            raise ValueError(
                f"{label} points must be [in, out] pairs, got {entry!r}"
            )
    if points[0] != [0.0, 0.0]:
        raise ValueError(f"{label} must start at [0, 0], got {points[0]!r}")
    if points[-1] != [255.0, 255.0]:
        raise ValueError(f"{label} must end at [255, 255], got {points[-1]!r}")
    for index in range(1, len(points)):
        prev_in, prev_out = points[index - 1]
        cur_in, cur_out = points[index]
        if cur_in <= prev_in:
            raise ValueError(
                f"{label} in-values must be strictly increasing, "
                f"got {cur_in} after {prev_in}"
            )
        if cur_out < prev_out:
            raise ValueError(
                f"{label} out-values must be non-decreasing, "
                f"got {cur_out} after {prev_out}"
            )


def is_identity(params):
    """True when every channel is the straight-through diagonal.

    The default two-point curve qualifies, and so does any longer
    curve whose points all sit on the ``out == in`` line: the monotone
    cubic through collinear points is that same line, so it renders
    exactly like the default (to floating-point rounding).
    """
    p = validate(params)
    return all(x == y for name in CHANNELS for x, y in p[name])


# --- Fritsch--Carlson monotone cubic --------------------------------------


def _tangents(points):
    """One monotone tangent per control point (Fritsch--Carlson 1980).

    ``points`` must already satisfy the curve contract: strictly
    increasing in-values, non-decreasing out-values. Flat runs get a
    zero tangent, so the curve never dips below or overshoots them.
    """
    count = len(points)
    h = [points[i + 1][0] - points[i][0] for i in range(count - 1)]
    delta = [(points[i + 1][1] - points[i][1]) / h[i] for i in range(count - 1)]
    m = [0.0] * count
    m[0] = delta[0]
    m[count - 1] = delta[-1]
    for i in range(1, count - 1):
        if delta[i - 1] * delta[i] <= 0.0:
            m[i] = 0.0
        else:
            w1 = 2.0 * h[i] + h[i - 1]
            w2 = h[i] + 2.0 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / delta[i - 1] + w2 / delta[i])
    return m


def _value_at(points, tangents, x):
    """Evaluate the monotone cubic at ``x``.

    The result is clamped to the enclosing segment's out-range, which
    is the belt-and-braces no-overshoot guarantee on top of the
    monotone tangents. Control points evaluate exactly.
    """
    xs = [point[0] for point in points]
    segment = bisect.bisect_right(xs, x) - 1
    segment = min(max(segment, 0), len(points) - 2)
    x0, y0 = points[segment]
    x1, y1 = points[segment + 1]
    h = x1 - x0
    t = (x - x0) / h
    t = min(max(t, 0.0), 1.0)
    t2 = t * t
    t3 = t2 * t
    h00 = 2.0 * t3 - 3.0 * t2 + 1.0
    h10 = t3 - 2.0 * t2 + t
    h01 = -2.0 * t3 + 3.0 * t2
    h11 = t3 - t2
    value = (
        h00 * y0
        + h10 * (tangents[segment] * h)
        + h01 * y1
        + h11 * (tangents[segment + 1] * h)
    )
    low, high = (y0, y1) if y0 <= y1 else (y1, y0)
    return min(high, max(low, value))


def sample_curve(points):
    """The curve through ``points`` as 256 floats, one per 8-bit input.

    Raises ValueError on points that break the curve contract (the
    same rules :func:`validate` enforces). Endpoints come out exactly
    ``0.0`` and ``255.0``; every entry stays in 0..255.
    """
    checked = [list(point) for point in points]
    _check_curve("points", checked)  # the helper prefixes the op id
    if len(checked) == 2:
        # Two points are a straight line: slope-intercept form keeps the
        # default identity curve EXACT (255/255 == 1.0, so every sample
        # is the input value itself, not a 1e-13 polynomial rounding).
        (x0, y0), (x1, y1) = checked
        slope = (y1 - y0) / (x1 - x0)
        return [y0 + slope * (float(v) - x0) for v in range(256)]
    tangents = _tangents(checked)
    return [_value_at(checked, tangents, float(v)) for v in range(256)]


def _sample_at(table, x):
    """Linearly sample a 0..255 float table at ``x`` (render.py's rule)."""
    if x <= 0.0:
        return table[0]
    if x >= 255.0:
        return table[255]
    lower = int(x)
    fraction = x - lower
    return table[lower] + (table[lower + 1] - table[lower]) * fraction


def lut(params):
    """Per-channel float LUTs ``[r, g, b]``, 256 entries each, in 0..255.

    Unrounded, for LUT fusion (PAR-02): each channel is
    ``master(channel(v))`` sampled at every 8-bit input. Rounding each
    entry gives exactly the integer table :func:`apply_pil` uses.
    """
    p = validate(params)
    master = sample_curve(p["master"])
    return [
        [_sample_at(master, value) for value in sample_curve(p[name])]
        for name in ("r", "g", "b")
    ]


def apply_pil(image, params):
    """The curves on a NEW image; the input is untouched.

    Any non-``L`` mode is normalised to RGB like ``adjust.levels``.
    A single-band ``L`` image applies the composed table only when all
    three channel tables agree (the render engine's L-mode rule);
    disagreeing per-channel curves raise ValueError rather than
    silently ignoring part of the edit.
    """
    tables = lut(params)
    if image.mode == "L":
        if not (tables[0] == tables[1] == tables[2]):
            raise ValueError(
                f"{ID}: per-channel curves need an RGB image; "
                "a single-band image can only use the shared curve"
            )
        return image.point([int(round(value)) for value in tables[0]])
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    r, g, b = rgb.split()
    return Image.merge(
        "RGB",
        (
            r.point([int(round(value)) for value in tables[0]]),
            g.point([int(round(value)) for value in tables[1]]),
            b.point([int(round(value)) for value in tables[2]]),
        ),
    )
