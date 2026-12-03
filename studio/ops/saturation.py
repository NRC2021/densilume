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

The scaling is done in RGB space (``new = base + scale × (channel −
min)`` with ``base = max − span'``, ``span' = clamp(S' × max)``), so
the hue never round-trips through an 8-bit HSV quantisation: pixels
that need no change come back byte-identical, and neutral greys
(``S = 0``) stay exactly neutral under both parameters.

Identity is ``saturation`` 0 and ``vibrance`` 0. An identity request —
and any single-band ``"L"`` input, whose pixels are all neutral —
returns an equal copy on a NEW image. Other non-RGB modes convert to
``"RGB"`` first, as the other ops do. Bad parameters raise ``ValueError``
naming ``saturation.<param>``.

Issue: https://github.com/NRC2021/densilume/issues/82
"""

from PIL import Image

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
    return Image.frombytes(
        "RGB", rgb.size, _saturation_bytes(rgb.tobytes(), p["saturation"], p["vibrance"])
    )


def _saturation_bytes(data, saturation, vibrance):
    """RGB bytes with HSV saturation scaled per pixel (see the module docstring).

    ``S' = S × (1 + saturation + vibrance × (1 − S))``; the rescale
    keeps V (the channel max) and the hue (the channels' spread
    proportion) exactly, in one pass over the raw bytes.
    """
    out = bytearray(len(data))
    index = 0
    stop = len(data)
    while index < stop:
        red = data[index]
        green = data[index + 1]
        blue = data[index + 2]
        if red > green:
            high, low = red, green
        else:
            high, low = green, red
        if blue > high:
            high = blue
        elif blue < low:
            low = blue
        span = high - low
        if span:
            # S = span / high (high > 0 whenever span > 0).
            factor = 1.0 + saturation + vibrance * (1.0 - span / high)
            new_span = factor * span
            if new_span > high:
                new_span = high
            elif new_span < 0.0:
                new_span = 0.0
            base = high - new_span
            scale = new_span / span
            values = (
                base + scale * (red - low),
                base + scale * (green - low),
                base + scale * (blue - low),
            )
            for offset, value in enumerate(values):
                if value <= 0.0:
                    result = 0
                elif value >= 255.0:
                    result = 255
                else:
                    result = int(value + 0.5)
                out[index + offset] = result
        else:
            out[index] = red
            out[index + 1] = green
            out[index + 2] = blue
        index += 3
    return bytes(out)
