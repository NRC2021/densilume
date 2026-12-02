"""Edit op ``grain``: median-filter grain reduction (issue #71).

Wraps :func:`studio.adjust.reduce_grain` unchanged.

Issue: https://github.com/NRC2021/densilume/issues/71
"""

from .. import adjust
from ._schema import Param, check_params

ID = "grain"
VERSION = 1
LABEL = "grain reduction"
PARAMS = (Param("strength", "int", 0, 7, 0),)


def validate(params):
    """Normalised params; raises ValueError."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True at strength 0."""
    return validate(params)["strength"] == 0


def apply_pil(image, params):
    """``adjust.reduce_grain`` on a NEW image; the input is untouched."""
    p = validate(params)
    return adjust.reduce_grain(image, p["strength"])
