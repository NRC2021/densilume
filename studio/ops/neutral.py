"""Edit op ``neutral``: per-channel white balance gains (issue #71).

Wraps :func:`studio.adjust.apply_white_balance` unchanged. Gains come
from the preview window's grey pipette (``adjust.white_balance_gains``),
which never exceeds 255.

Issue: https://github.com/NRC2021/densilume/issues/71
"""

from .. import adjust
from ._schema import Param, check_params

ID = "neutral"
VERSION = 1
LABEL = "white balance"
PARAMS = (Param("gains", "number3", 0.0, 255.0, (1.0, 1.0, 1.0)),)


def validate(params):
    """Normalised params; raises ValueError."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True when every gain is exactly 1."""
    return validate(params)["gains"] == [1.0, 1.0, 1.0]


def apply_pil(image, params):
    """``adjust.apply_white_balance`` on a NEW image; the input is untouched."""
    p = validate(params)
    return adjust.apply_white_balance(image, p["gains"])


def lut(params):
    """Per-channel float LUTs ``[r, g, b]``, 256 entries each, in 0..255.

    Unrounded, for later LUT fusion (PAR-02). Rounding each entry gives
    exactly the integer LUT :func:`apply_pil` uses on RGB input.
    """
    p = validate(params)
    return [[min(255.0, max(0.0, v * gain)) for v in range(256)] for gain in p["gains"]]
