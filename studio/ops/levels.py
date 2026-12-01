"""Edit op ``levels``: black point, mid gamma, white point (issue #71).

Wraps :func:`studio.adjust.levels` unchanged: one LUT for R, G and B.

Issue: https://github.com/NRC2021/densilume/issues/71
"""

from .. import adjust
from ._schema import Param, check_params

ID = "levels"
VERSION = 1
LABEL = "levels"
PARAMS = (
    Param("black", "int", 0, 255, 0),
    Param("mid", "number", 0.1, 10.0, 1.0),
    Param("white", "int", 0, 255, 255),
)


def validate(params):
    """Normalised params; raises ValueError, also when black >= white."""
    p = check_params(ID, params, PARAMS)
    if p["black"] >= p["white"]:
        raise ValueError(
            f"{ID}.black must be less than {ID}.white, got {p['black']} >= {p['white']}"
        )
    return p


def is_identity(params):
    """True at ``(0, 1.0, 255)``."""
    p = validate(params)
    return (p["black"], p["mid"], p["white"]) == (0, 1.0, 255)


def apply_pil(image, params):
    """``adjust.levels`` on a NEW image; the input is untouched."""
    p = validate(params)
    return adjust.levels(image, p["black"], p["mid"], p["white"])


def lut(params):
    """Per-channel float LUTs ``[r, g, b]``, 256 entries each, in 0..255.

    Unrounded, for later LUT fusion (PAR-02). Rounding each entry gives
    exactly the integer LUT :func:`apply_pil` uses.
    """
    p = validate(params)
    span = p["white"] - p["black"]
    curve = []
    for v in range(256):
        x = (v - p["black"]) / span
        if x <= 0.0:
            curve.append(0.0)
        elif x >= 1.0:
            curve.append(255.0)
        else:
            curve.append(min(255.0, 255.0 * (x ** (1.0 / p["mid"]))))
    return [list(curve), list(curve), list(curve)]
