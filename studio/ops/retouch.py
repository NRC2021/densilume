"""Edit op ``retouch``: clone and heal brush strokes (issue #96).

Strokes are stored in the recipe and replayed byte-identically on
every render. This is a pure, GTK-free core: the brush UI lives
elsewhere. The op has no ``lut``, so it breaks LUT fusion exactly like
``defect_repair`` and 16/48-bit renders refuse it honestly through
``studio.render._fused_luts``.

Stroke geometry is normalised (decision D2): the preview renders after
``render_proxy`` shrinks the image to 1200 px, so pixel coordinates
would land in the wrong place at the wrong resolution. ``points`` and
``offset`` are fractions of the width/height (0 is the first pixel, 1
the last), and ``radius`` is a fraction of the LONG edge.

Two modes (each stroke runs in order, on the pixels the strokes before
it left):

- ``clone`` composites the shifted image through the feathered mask —
  the offset names where the pixels come from: a stroke at (x, y)
  copies from (x + dx, y + dy);
- ``heal`` fills the stroke's hard mask with
  :func:`studio.adjust.ring_median_fill` (decision D3: the
  deterministic in-process fill factored out of ``adjust.smart_heal``,
  never the venv inpaint, so replay is byte-identical in every
  environment).

A pixel where the mask is 0 is always copied unchanged.

Issue: https://github.com/NRC2021/densilume/issues/96
"""

import math

from PIL import Image, ImageChops

from .. import adjust
from ._schema import UnknownSettingError

ID = "retouch"
VERSION = 1
LABEL = "retouch"
#: Custom ``validate`` (the strokes are a list of dicts, not scalars).
PARAMS = ()

#: The stroke modes.
MODES = ("clone", "heal")

#: At most this many strokes per recipe op.
MAX_STROKES = 500

#: At most this many points per stroke.
MAX_POINTS = 2000

#: The smallest brush radius: a fraction of the image's long edge. It
#: is the brush slider's own minimum, so every stroke the app paints
#: passes; a smaller one (a damaged file) would stamp millions of
#: sub-pixel circles and stall the render (issue #200).
MIN_RADIUS = 0.005

#: The largest brush radius: a fraction of the image's long edge.
MAX_RADIUS = 0.25

#: Heal fills where the feathered mask is at least this strong (the
#: stroke's hard mask); clone blends through the full feather instead.
_HARD_LEVEL = 128
_HARD_LUT = [255 if value >= _HARD_LEVEL else 0 for value in range(256)]

#: Circles are stamped along the polyline at radius/4 (issue #96).
_STAMP_SPACING = 4.0

#: Feathered-disc templates, keyed by their exact geometry. Building
#: one is a pure-Python pixel loop, and strokes share brush settings.
_STAMP_CACHE = {}
_STAMP_CACHE_MAX = 16

_STROKE_KEYS = ("mode", "points", "radius", "hardness", "offset")


def _normalise_stroke(stroke, index):
    """A normalised stroke dict; raises ValueError naming the stroke.

    Accepts plain JSON types (lists where the normalised form keeps
    lists) and never mutates the input. The result is exactly what the
    recipe stores: ``mode``, ``points``, ``radius``, ``hardness``, and
    ``offset`` for a clone stroke only.
    """
    name = f"{ID}.strokes[{index}]"
    if not isinstance(stroke, dict):
        raise ValueError(f"{name} must be a dict, got {stroke!r}")
    unknown = sorted(str(key) for key in stroke if key not in _STROKE_KEYS)
    if unknown:
        raise ValueError(f"{name} has unknown key(s): {', '.join(unknown)}")
    mode = stroke.get("mode")
    if not isinstance(mode, str) or mode not in MODES:
        raise ValueError(f"{name}.mode must be one of {', '.join(MODES)}; got {mode!r}")
    points = stroke.get("points")
    if not isinstance(points, (list, tuple)):
        raise ValueError(f"{name}.points must be a list of points, got {points!r}")
    if not 1 <= len(points) <= MAX_POINTS:
        raise ValueError(
            f"{name}.points must hold 1..{MAX_POINTS} points, got {len(points)}"
        )
    norm_points = []
    for i, point in enumerate(points):
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            raise ValueError(f"{name}.points[{i}] must be a pair of numbers, got {point!r}")
        norm_points.append(
            [
                adjust._number(point[0], f"{name}.points[{i}][0]", 0.0, 1.0),
                adjust._number(point[1], f"{name}.points[{i}][1]", 0.0, 1.0),
            ]
        )
    radius = adjust._number(stroke.get("radius"), f"{name}.radius", MIN_RADIUS, MAX_RADIUS)
    hardness = adjust._number(stroke.get("hardness"), f"{name}.hardness", 0.0, 1.0)
    stroke_out = {
        "mode": mode,
        "points": norm_points,
        "radius": radius,
        "hardness": hardness,
    }
    if mode == "heal":
        if "offset" in stroke:
            raise ValueError(f"{name} is a heal stroke and must not set 'offset'")
        return stroke_out
    if "offset" not in stroke:
        raise ValueError(f"{name} is a clone stroke and needs an 'offset'")
    offset = stroke.get("offset")
    if not isinstance(offset, (list, tuple)) or len(offset) != 2:
        raise ValueError(f"{name}.offset must be a pair of numbers, got {offset!r}")
    stroke_out["offset"] = [
        adjust._number(offset[0], f"{name}.offset[0]", -1.0, 1.0),
        adjust._number(offset[1], f"{name}.offset[1]", -1.0, 1.0),
    ]
    return stroke_out


def validate(params):
    """Normalised params ``{"strokes": [...]}``; raises ValueError.

    Custom schema (``PARAMS`` is empty): at most :data:`MAX_STROKES`
    strokes, each one normalised by :func:`_normalise_stroke`. The
    input dict is never mutated.
    """
    if not isinstance(params, dict):
        raise ValueError(f"{ID} params must be a dict, got {params!r}")
    unknown = sorted(str(key) for key in params if key != "strokes")
    if unknown:
        raise UnknownSettingError(
            f"{ID} has unknown parameter(s): {', '.join(unknown)}", unknown
        )
    strokes = params.get("strokes", [])
    if not isinstance(strokes, (list, tuple)):
        raise ValueError(f"{ID}.strokes must be a list, got {strokes!r}")
    if len(strokes) > MAX_STROKES:
        raise ValueError(
            f"{ID}.strokes must hold at most {MAX_STROKES} strokes, got {len(strokes)}"
        )
    return {
        "strokes": [
            _normalise_stroke(stroke, index) for index, stroke in enumerate(strokes)
        ]
    }


def is_identity(params):
    """True when the op is set to change nothing (no strokes)."""
    return not validate(params)["strokes"]


def _stamp_template(extent, radius_px, hardness):
    """The feathered disc stamp for one brush geometry (cached)."""
    key = (extent, radius_px, hardness)
    template = _STAMP_CACHE.get(key)
    if template is None:
        if len(_STAMP_CACHE) >= _STAMP_CACHE_MAX:
            _STAMP_CACHE.pop(next(iter(_STAMP_CACHE)))
        template = _build_stamp_template(extent, radius_px, hardness)
        _STAMP_CACHE[key] = template
    return template


def _build_stamp_template(extent, radius_px, hardness):
    """A (2*extent+1)-square "L" disc: 255 at the core, linear falloff.

    Plain float math, no resampling, so the same stroke stamps the same
    bytes in every environment (decision D3). The falloff runs from
    ``hardness * radius`` out to ``radius`` pixels from the centre.
    """
    diameter = 2 * extent + 1
    inner = hardness * radius_px
    span = radius_px - inner
    data = bytearray(diameter * diameter)
    for j in range(diameter):
        dy = j - extent
        row = j * diameter
        for i in range(diameter):
            dx = i - extent
            distance = math.sqrt(float(dx * dx + dy * dy))
            if distance <= inner:
                value = 255.0
            elif distance >= radius_px:
                value = 0.0
            else:
                value = 255.0 * (radius_px - distance) / span
            data[row + i] = int(round(value))
    return Image.frombytes("L", (diameter, diameter), bytes(data))


def _stamp_centres(size, points, spacing):
    """Pixel-space stamp centres along a normalised polyline.

    Every vertex is stamped (and the polyline's end), with stamps every
    ``spacing`` pixels along each segment.
    """
    w, h = size
    pixels = [(x * (w - 1), y * (h - 1)) for x, y in points]
    if len(pixels) == 1:
        return list(pixels)
    centres = []
    for (x0, y0), (x1, y1) in zip(pixels, pixels[1:]):
        length = math.hypot(x1 - x0, y1 - y0)
        steps = max(1, int(math.ceil(length / spacing)))
        for k in range(steps):
            t = k / steps
            centres.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
    centres.append(pixels[-1])
    return centres


def stroke_mask(size, stroke) -> Image:
    """The feathered stamp mask of one stroke on a ``size`` canvas.

    Public helper (issue #96): circles of ``radius`` times the canvas's
    long edge are stamped along the stroke's polyline at a spacing of
    radius/4, feathered by ``hardness`` (1.0 = a hard edge, 0.0 = a
    linear falloff from the centre). ``size`` is a ``(width, height)``
    pair of positive ints and ``stroke`` is a stroke dict (validated
    like the op's params).

    Returns a NEW "L" image of ``size``: 255 at full stamp strength,
    0 outside the stroke. Raises ValueError on bad input.
    """
    if (
        not isinstance(size, (list, tuple))
        or len(size) != 2
        or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 1
            for value in size
        )
    ):
        raise ValueError(f"size must be a pair of positive ints, got {size!r}")
    norm = _normalise_stroke(stroke, 0)
    w, h = size
    radius_px = norm["radius"] * max(w, h)
    extent = max(1, int(math.ceil(radius_px)))
    template = _stamp_template(extent, radius_px, norm["hardness"])
    diameter = 2 * extent + 1
    mask = Image.new("L", (w, h), 0)
    for cx, cy in _stamp_centres(size, norm["points"], radius_px / _STAMP_SPACING):
        x0 = int(round(cx)) - extent
        y0 = int(round(cy)) - extent
        tx0 = max(0, -x0)
        ty0 = max(0, -y0)
        tx1 = min(diameter, w - x0)
        ty1 = min(diameter, h - y0)
        if tx0 >= tx1 or ty0 >= ty1:
            continue
        box = (x0 + tx0, y0 + ty0, x0 + tx1, y0 + ty1)
        region = mask.crop(box)
        patch = template.crop((tx0, ty0, tx1, ty1))
        mask.paste(ImageChops.lighter(region, patch), box)
    return mask


def _apply_clone(image, mask, offset):
    """Composite the offset-shifted image through ``mask``; a NEW image.

    The normalised offset names where the pixels come from: a stroke at
    (x, y) copies from (x + dx, y + dy), scaled by the canvas width and
    height like the points are. Where the shifted source falls outside
    the image, the pixel keeps its own value (the copy is filled with
    the input before the shift).
    """
    w, h = image.size
    dx = int(round(offset[0] * (w - 1)))
    dy = int(round(offset[1] * (h - 1)))
    shifted = image.copy()
    shifted.paste(image, (-dx, -dy))
    return Image.composite(shifted, image, mask)


def apply_pil(image, params):
    """Apply the strokes in order; a NEW image, the input untouched.

    Geometry is normalised (decision D2), so one recipe renders the
    same at proxy and at full resolution. Clone strokes composite the
    shifted image through the feathered mask; heal strokes run
    ``adjust.ring_median_fill`` on the stroke's hard mask (decision
    D3). A pixel where a stroke's mask is 0 is copied unchanged.
    """
    strokes = validate(params)["strokes"]
    work = adjust._work_copy(image)
    for stroke in strokes:
        mask = stroke_mask(work.size, stroke)
        if stroke["mode"] == "clone":
            work = _apply_clone(work, mask, stroke["offset"])
        else:
            work = adjust.ring_median_fill(work, mask.point(_HARD_LUT))
    return work
