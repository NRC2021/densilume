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

Both combine into one factor per pixel,

``k = 1 + saturation + vibrance × (1 − S)``,

which scales the pixel's colour around its own Rec.601 brightness
``Y = 0.299 R + 0.587 G + 0.114 B``. Every channel becomes

``c' = Y + k × (c − Y)``

so brightness (Y) is kept, and so is the hue, because every channel's
distance from Y scales by the same ``k``. ``k`` is clamped to ``0``
below and, per pixel, to the largest value that keeps every channel in
0..255 above, so a boost never clips a channel and shifts the hue.
Saturation −1 gives ``k = 0``: a grey at the pixel's own brightness,
as in SilverFast, Photoshop and Lightroom (pure blue becomes
(29, 29, 29), not white). Pixels that need no change come back
byte-identical, and neutral greys (all channels equal Y) stay exactly
neutral under both parameters.

The arithmetic runs per band through ``PIL.ImageMath`` in 32-bit
float, about ten times faster than a per-pixel Python loop, so the
live preview stays responsive. A tall image runs in strips of rows
(:mod:`._rows`): the same bytes with bounded memory. Results are rounded half up
(``int(value + 0.5)``).

Identity is ``saturation`` 0 and ``vibrance`` 0. Any single-band
``"L"`` input, whose pixels are all neutral, returns an equal copy on a
NEW image. An identity request returns a NEW copy in the work mode
every op uses (``adjust._work_copy``): ``"L"`` and ``"RGB"`` keep their
mode, any other mode (RGBA, say) converts to ``"RGB"``, exactly as at a
non-zero setting. Bad parameters raise ``ValueError``
naming ``saturation.<param>``.

Issue: https://github.com/NRC2021/densilume/issues/82
"""

from PIL import Image, ImageChops, ImageMath

from .. import adjust
from ._rows import apply_in_row_strips
from ._schema import Param, check_params

ID = "saturation"
VERSION = 1
LABEL = "saturation"

#: An ``"L"`` input comes back unchanged at every setting (see
#: :func:`apply_pil`), so a 16/48-bit render of a one-channel file skips
#: this op rather than falling back to 8 bits (issue #290).
LEAVES_GREY_UNCHANGED = True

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

    ``"L"`` input comes back as an equal copy, identity as a work-mode
    copy (``"L"``/``"RGB"`` kept, anything else converted to ``"RGB"``);
    other non-RGB modes convert to ``"RGB"`` first. Raises ValueError on bad
    params, before any pixel work.
    """
    p = validate(params)
    if is_identity(p) or image.mode == "L":
        return adjust._work_copy(image)
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    return apply_in_row_strips(_saturated, rgb, p["saturation"], p["vibrance"])


#: Rec.601 brightness weights: the Y every pixel keeps.
_LUMA = (0.299, 0.587, 0.114)

#: Guards the per-pixel clamp's divisions where a pixel is (nearly) grey.
_TINY = 1e-6


def _saturated(rgb, saturation, vibrance):
    """``rgb`` with its colour scaled around each pixel's brightness.

    See the module docstring: ``k = clamp(1 + saturation + vibrance ×
    (1 − S), 0, k_max)`` with ``S = span / max`` the HSV saturation and
    ``k_max`` the largest factor that keeps every channel in 0..255, and
    each channel becomes ``Y + k × (c − Y)``, rounded half up. ``k_max``
    is at least 1 for every pixel, so desaturation is never limited.
    """
    bands = rgb.split()
    high = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
    low = ImageChops.darker(ImageChops.darker(bands[0], bands[1]), bands[2])
    floats = [band.convert("F") for band in bands]
    luma = ImageMath.lambda_eval(
        lambda a: _LUMA[0] * a["r"] + _LUMA[1] * a["g"] + _LUMA[2] * a["b"],
        r=floats[0],
        g=floats[1],
        b=floats[2],
    )
    factor = ImageMath.lambda_eval(
        lambda a: a["min"](
            a["max"](
                1.0
                + saturation
                + vibrance * (1.0 - (a["hi"] - a["lo"]) / a["max"](a["hi"], 1.0)),
                0.0,
            ),
            # The per-pixel ceiling: neither the largest channel may pass
            # 255 nor the smallest drop below 0.
            a["min"](
                (255.0 - a["y"]) / a["max"](a["hi"] - a["y"], _TINY),
                a["y"] / a["max"](a["y"] - a["lo"], _TINY),
            ),
        ),
        hi=high.convert("F"),
        lo=low.convert("F"),
        y=luma,
    )
    out = []
    for band in floats:
        # value lies in 0..255 (k never exceeds the ceiling) plus 0.5, so
        # F -> I truncation is the half-up rounding; the outer clamp only
        # absorbs float32 error at the ends.
        value = ImageMath.lambda_eval(
            lambda a: a["min"](
                a["max"](a["y"] + a["k"] * (a["c"] - a["y"]) + 0.5, 0.0), 255.0
            ),
            y=luma,
            k=factor,
            c=band,
        )
        out.append(value.convert("I").convert("L"))
    return Image.merge("RGB", out)
