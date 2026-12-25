"""Pure pipette helpers: neutral points, black/white points, picked hues (#80, #179).

GTK-free and headless-testable (stdlib + PIL + :mod:`studio.render`).
Every function raises ValueError on a bad parameter and never mutates
its inputs.

Sampling happens WHERE THE OP ACTS: a neutral point is read from the
source rendered through the recipe ops that come before ``neutral`` in
``ops.CANONICAL_ORDER`` (defect repair, retouch strokes, …), and a
black/white point from the source rendered through the ops before
``levels`` (which includes the white balance and the film look). A hue
for a custom range of ``selective_color`` (issue #179) is read from the
source rendered through the ops before that one. The raw source is only
used when no op precedes the target op.

A sample is the mean of a ``(2 * SAMPLE_RADIUS + 1)`` square box
(clipped to the image) around the picked pixel, so one noisy grain
does not decide the colour. A hue is the most sensitive to grain, so its
box is that many pixels of the live preview, and more of the full-size
file (:func:`sample_radius`).

Coordinates are normalised (decision D2 of the ``retouch`` op): ``fx``
and ``fy`` are fractions of the width and height in 0..1; the pixel is
``min(width - 1, int(fx * width))``.

Issue: https://github.com/NRC2021/densilume/issues/80
Issue: https://github.com/NRC2021/densilume/issues/177
Issue: https://github.com/NRC2021/densilume/issues/179
"""

from PIL import Image, ImageStat

from . import adjust
from . import ops as oplib
from .ops import levels as levels_op
from .ops import neutral as neutral_op
from .ops import selective_color as selective_color_op
from .recipe import Recipe
from .render import PROXY_MAX_EDGE, render

#: Box half-size for a sample, in pixels of the sampled image.
SAMPLE_RADIUS = 2

#: The largest box half-size :func:`sample_mean` takes.
MAX_SAMPLE_RADIUS = 64

#: A sample whose :func:`studio.ops.selective_color.chroma_factor` is below
#: this has no usable hue (issue #179): its channels are less than 8 levels
#: apart, so grain would decide the angle, and selective colour itself would
#: hardly touch it.
GREY_CHROMA_FACTOR = 0.125

#: The pipette kinds a page can arm.
KINDS = ("neutral", "black", "white", "hue")

#: Which op each pipette kind samples in front of.
TARGET_OP = {
    "neutral": neutral_op.ID,
    "black": levels_op.ID,
    "white": levels_op.ID,
    "hue": selective_color_op.ID,
}


def ops_before(recipe, op_id):
    """How many of ``recipe``'s ops run before ``op_id`` (canonical order)."""
    if not isinstance(recipe, Recipe):
        raise ValueError(f"ops_before needs a Recipe, got {recipe!r}")
    if op_id not in oplib.CANONICAL_ORDER:
        raise ValueError(f"unknown op {op_id!r}")
    limit = oplib.CANONICAL_ORDER.index(op_id)
    return sum(
        1 for op in recipe.ops if oplib.CANONICAL_ORDER.index(op["op"]) < limit
    )


def op_input(image, recipe, op_id):
    """``image`` as ``op_id`` sees it: rendered through the ops before it.

    Returns ``image`` itself when no op precedes ``op_id`` (the render
    engine's ``upto=0`` contract); otherwise a NEW image.
    """
    return render(image, recipe, upto=ops_before(recipe, op_id))[0]


def _fraction(value, name):
    return adjust._number(value, name, 0.0, 1.0)


def pixel_at(size, fx, fy):
    """The ``(x, y)`` pixel a normalised point lands on in a ``size`` image."""
    width, height = size
    fx = _fraction(fx, "fx")
    fy = _fraction(fy, "fy")
    return (min(width - 1, int(fx * width)), min(height - 1, int(fy * height)))


def sample_mean(image, fx, fy, radius=SAMPLE_RADIUS):
    """Mean ``[r, g, b]`` floats of the box around the normalised point.

    The box is ``2 * radius + 1`` pixels square, clipped to the image.
    A single-band image reports its grey value on all three channels.
    """
    if not isinstance(image, Image.Image):
        raise ValueError(f"sample_mean needs a PIL image, got {image!r}")
    radius = adjust._integer(radius, "radius", 0, MAX_SAMPLE_RADIUS)
    width, height = image.size
    if width < 1 or height < 1:
        raise ValueError("sample_mean needs a non-empty image")
    x, y = pixel_at(image.size, fx, fy)
    box = (
        max(0, x - radius),
        max(0, y - radius),
        min(width, x + radius + 1),
        min(height, y + radius + 1),
    )
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    return [float(value) for value in ImageStat.Stat(rgb.crop(box)).mean[:3]]


def _kind(kind):
    if kind not in KINDS:
        raise ValueError(f"pipette kind must be one of {', '.join(KINDS)}, got {kind!r}")
    return kind


def sample_radius(kind, size):
    """The ``kind`` pipette's box half-size on a ``size`` image.

    :data:`SAMPLE_RADIUS` for the neutral, black and white picks. A hue is
    read over the same number of LIVE PREVIEW pixels instead (issue #179):
    on a file larger than the preview the box grows by as much as the
    preview shrinks it, so a click averages the 5 x 5 pixels the user sees,
    not a few grains of the full-size scan.
    """
    _kind(kind)
    if kind != "hue":
        return SAMPLE_RADIUS
    scale = max(1.0, max(size) / PROXY_MAX_EDGE)
    side = (2 * SAMPLE_RADIUS + 1) * scale
    return min(MAX_SAMPLE_RADIUS, int(round((side - 1) / 2)))


def sample_for(image, recipe, kind, fx, fy, radius=None):
    """The ``kind`` pipette's sample: :func:`sample_mean` of :func:`op_input`.

    ``radius`` None is the kind's own box (:func:`sample_radius`).
    """
    source = op_input(image, recipe, TARGET_OP[_kind(kind)])
    if radius is None:
        radius = sample_radius(kind, source.size)
    return sample_mean(source, fx, fy, radius)


def picked_hue(rgb):
    """The hue of a sampled colour in whole degrees 0..359, or None for a grey.

    The centre a custom range of selective colour gets from a click (issue
    #179): :func:`studio.ops.selective_color.rgb_hue`, rounded to the whole
    degree the ``Custom hue`` row shows. A sample below
    :data:`GREY_CHROMA_FACTOR` is None. Raises ValueError unless ``rgb`` is
    three numbers in 0..255.
    """
    hue = selective_color_op.rgb_hue(*_triple(rgb))
    if selective_color_op.chroma_factor(max(rgb) - min(rgb)) < GREY_CHROMA_FACTOR:
        return None
    return int(round(hue)) % 360


def _triple(rgb):
    if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
        raise ValueError(f"rgb must be 3 numbers, got {rgb!r}")
    return [adjust._number(value, "rgb", 0.0, 255.0) for value in rgb]


def convert_colour(rgb, recipe):
    """``rgb`` after ``recipe``'s negative conversion, as an ``(r, g, b)`` tuple.

    For a colour picked outside the picture the recipe applies to (issue
    #177): there is no picture to render there, but white balance runs
    after the conversion, so its gains must fit the converted colour.
    ``rgb`` comes back as it is when the recipe has no conversion.
    """
    conversion = [op for op in recipe.ops if op["op"] == "invert"]
    if not conversion:
        return tuple(rgb)
    pixel = Image.new("RGB", (1, 1), tuple(rgb))
    return render(pixel, Recipe(ops=conversion))[0].convert("RGB").getpixel((0, 0))


def neutral_point(fx, fy, rgb):
    """One validated ``neutral.points`` entry ``{"x", "y", "rgb"}``."""
    return neutral_op.validate(
        {"points": [{"x": fx, "y": fy, "rgb": list(rgb)}]}
    )["points"][0]


def points_gains(points):
    """The ``neutral`` gains for 1–4 point dicts: ``adjust.neutral_point_gains``."""
    return list(adjust.neutral_point_gains([point["rgb"] for point in points]))


#: Float slack for :func:`remap_points`: a point on an edge the box
#: change kept in place stays (clamped onto the edge), not dropped for a
#: rounding error.
REMAP_EPSILON = 1e-9


def _box(value, name):
    """``(left, top, width, height)`` floats with a positive size."""
    return neutral_op.check_box(value, name)


def remap_points(points, old_box, new_box):
    """Neutral points re-expressed in a moved or resized box (issue #80).

    ``points`` are ``neutral.points`` dicts whose ``x``/``y`` are
    fractions of ``old_box``. Both boxes are ``(left, top, width,
    height)`` in one absolute unit; the Preview window passes mm on the
    scanner bed. Each point keeps its absolute position, the spot of
    film it was picked from, and becomes a fraction of ``new_box``. A
    point that lands outside ``new_box`` (beyond 0..1; the edges count
    as inside) is dropped. ``rgb`` stays as it was sampled: nothing is
    re-sampled and the gains are never re-fitted here (River's decision
    of 2026-12-21). Equal boxes give the points back as they are, with
    no float round trip (issue #318: a reload into an unmoved box).

    Returns a NEW list, possibly empty, in the original order. Raises
    ValueError on a bad point or box.
    """
    old_left, old_top, old_width, old_height = _box(old_box, "old_box")
    new_left, new_top, new_width, new_height = _box(new_box, "new_box")
    if not points:
        return []
    checked = neutral_op.validate({"points": list(points)})["points"]
    if (old_left, old_top, old_width, old_height) == (new_left, new_top, new_width, new_height):
        return checked
    kept = []
    for point in checked:
        fx = (old_left + point["x"] * old_width - new_left) / new_width
        fy = (old_top + point["y"] * old_height - new_top) / new_height
        if not (
            -REMAP_EPSILON <= fx <= 1.0 + REMAP_EPSILON
            and -REMAP_EPSILON <= fy <= 1.0 + REMAP_EPSILON
        ):
            continue
        kept.append({
            "x": min(max(fx, 0.0), 1.0),
            "y": min(max(fy, 0.0), 1.0),
            "rgb": list(point["rgb"]),
        })
    return kept


def _picked_triple(triple, kind, level):
    """``triple`` with its black (or white) point at ``level``, black < white."""
    black, mid, white = triple
    if kind == "black":
        black = min(level, white - 1)
    else:
        white = max(level, black + 1)
    return [int(black), float(mid), int(white)]


def levels_with_pick(params, kind, rgb, single_band=False):
    """NEW ``levels`` params with per-channel black or white set from ``rgb``.

    ``params`` are the current ``levels`` params (``None`` = identity).
    ``kind`` ``"black"`` sets each channel's black point to the rounded
    sample, ``"white"`` its white point, so the picked colour renders to
    0 (or 255) on every channel. Every channel gets an explicit
    ``r``/``g``/``b`` override whose other two values are the channel's
    current effective ones. Each channel keeps ``black < white``: a
    black pick at or above the channel's white point stops one level
    below it, a white pick at or below the black point one level above.

    ``single_band=True`` is a grey ("L") file, where only the master
    levels apply (the Levels card locks the per-channel rows away): the
    pick moves the MASTER black (or white) point to the sample's mean
    level and leaves no ``r``/``g``/``b`` override, which would hide the
    master values. Overrides that all agree — the only ones a grey file
    can render — are folded into the master first, so the pick starts
    from what the file shows.
    """
    if kind not in ("black", "white"):
        raise ValueError(f"levels pipette kind must be 'black' or 'white', got {kind!r}")
    values = _triple(rgb)
    p = levels_op.validate(dict(params or {}))
    master = [p["black"], p["mid"], p["white"]]
    effective = [
        p.get(key) if p.get(key) is not None else master
        for key in levels_op.CHANNEL_PARAMS
    ]
    if single_band:
        current = effective[0] if effective[0] == effective[1] == effective[2] else master
        level = int(round(sum(values) / 3.0))
        black, mid, white = _picked_triple(current, kind, level)
        return levels_op.validate({"black": black, "mid": mid, "white": white})
    result = dict(p)
    for channel, key in enumerate(levels_op.CHANNEL_PARAMS):
        level = int(round(values[channel]))
        result[key] = _picked_triple(effective[channel], kind, level)
    return levels_op.validate(result)
