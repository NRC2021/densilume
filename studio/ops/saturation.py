"""Edit op ``saturation``: saturation and vibrance (issue #82, PAR-15).

Cross-channel by design — an HSV saturation change moves R, G and B by
different amounts depending on their spread — so this op declares NO
``lut()``: it breaks a LUT run in :mod:`studio.render` and runs through
``apply_pil``, in-process at 8-bit (the issue's scope for proxies and
8-bit output).

Parameters
----------

``saturation``
    Number in −1..1, default 0. −1 turns the image fully neutral,
    0 changes nothing, +1 doubles every pixel's saturation (clipped at
    fully saturated).

``vibrance``
    Number in 0..1, default 0. A muted-colour boost that protects
    already-saturated pixels. **The weighting, stated precisely:** for
    a pixel whose HSV saturation is ``S`` (0..1), its vibrance weight
    is

    ``weight = 1 − S``

    with ``S`` that pixel's own HSV saturation, so a fully saturated
    pixel (``S = 1``) gets no vibrance at all and a neutral pixel gets
    the full boost factor while remaining neutral (its ``S`` is 0).

Both combine into one factor per pixel, applied to ``S`` only — hue
and value (V) are untouched:

``S' = clamp( S × (1 + saturation + vibrance × (1 − S)), 0, 1 )``

The scaling is done in RGB space, so the hue never round-trips
through an 8-bit HSV quantisation. With ``max``/``min`` a pixel's
largest and smallest channel and ``span = max − min``, the clamped
factor is ``k = clamp(1 + saturation + vibrance × (1 − S), 0,
max / span)`` (the upper bound keeps ``S' ≤ 1``), and every channel
becomes ``max − k × (max − channel)``: the largest channel (V) is
kept, and the channels' spread scales by ``k``, so the hue is kept.
Pixels that need no change come back byte-identical, and neutral
greys (``span = 0``) stay exactly neutral under both parameters.

The arithmetic runs per band through ``PIL.ImageMath`` in 32-bit
float, about ten times faster than a per-pixel Python loop, so the
live preview stays responsive. Results are rounded half up
(``int(value + 0.5)``).

Identity is ``saturation`` 0 and ``vibrance`` 0. An identity request —
and any single-band ``"L"`` input, whose pixels are all neutral —
returns an equal copy on a NEW image. Other non-RGB modes convert to
``"RGB"`` first, as the other ops do. Bad parameters raise ``ValueError``
naming ``saturation.<param>``.

Issue: https://github.com/NRC2021/densilume/issues/82
"""

from PIL import Image, ImageChops, ImageMath

from ._schema import Param, check_params

ID = "saturation"
VERSION = 1
LABEL = "saturation"

PARAMS = (
    Param("saturation", "number", -1.0, 1.0, 0.0),
    Param("vibrance", "number", 0.0, 1.0, 0.0),
)


def validate(params):
    """Normalised params; raises ValueError naming the bad parameter."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True when both parameters are 0."""
    p = validate(params)
    return p["saturation"] == 0.0 and p["vibrance"] == 0.0


def apply_pil(image, params):
    """The saturation/vibrance change on a NEW image; input never touched.

    Identity and ``"L"`` input come back as an equal copy; other
    non-RGB modes convert to ``"RGB"`` first. Raises ValueError on bad
    params, before any pixel work.
    """
    p = validate(params)
    if is_identity(p) or image.mode == "L":
        return image.copy()
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    return _saturated(rgb, p["saturation"], p["vibrance"])


def _saturated(rgb, saturation, vibrance):
    """``rgb`` with HSV saturation scaled per pixel (see the module docstring).

    ``k = clamp(1 + saturation + vibrance × (1 − span / max), 0, max / span)``
    and each channel becomes ``max − k × (max − channel)``, rounded half
    up. ``max(…, 1)`` guards both divisions: where ``max`` is 0 or
    ``span`` is 0 every channel equals ``max``, so ``k`` is irrelevant
    and the pixel is returned unchanged.
    """
    bands = rgb.split()
    high = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
    low = ImageChops.darker(ImageChops.darker(bands[0], bands[1]), bands[2])
    high_f = high.convert("F")
    factor = ImageMath.lambda_eval(
        lambda a: a["min"](
            a["max"](
                1.0
                + saturation
                + vibrance * (1.0 - (a["hi"] - a["lo"]) / a["max"](a["hi"], 1.0)),
                0.0,
            ),
            a["hi"] / a["max"](a["hi"] - a["lo"], 1.0),
        ),
        hi=high_f,
        lo=low.convert("F"),
    )
    out = []
    for band in bands:
        # value >= 0.5 and <= max + 0.5, so F -> I truncation is the
        # half-up rounding, and I -> L never needs to clip.
        value = ImageMath.lambda_eval(
            lambda a: a["hi"] - a["k"] * (a["hi"] - a["c"]) + 0.5,
            hi=high_f,
            k=factor,
            c=band.convert("F"),
        )
        out.append(value.convert("I").convert("L"))
    return Image.merge("RGB", out)
