"""Edit op ``sharpen``: unsharp mask (issue #71).

Wraps :func:`studio.adjust.unsharp_mask` unchanged. Version 1 exposes
only ``amount``; radius (2.0) and threshold (3) keep the defaults the
preview window has always used. More controls belong to a later op
version (PAR-43).

Issue: https://github.com/NRC2021/densilume/issues/71
"""

from .. import adjust
from ._schema import Param, check_params

ID = "sharpen"
VERSION = 1
LABEL = "sharpen"
PARAMS = (Param("amount", "number", 0.0, 10.0, 0.0),)


def validate(params):
    """Normalised params; raises ValueError."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True at amount 0."""
    return validate(params)["amount"] == 0.0


def apply_pil(image, params):
    """``adjust.unsharp_mask`` on a NEW image; the input is untouched."""
    p = validate(params)
    return adjust.unsharp_mask(image, amount=p["amount"])
