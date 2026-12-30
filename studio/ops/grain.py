"""Edit op ``grain``: median-filter grain reduction (issue #71).

Wraps :func:`studio.adjust.reduce_grain` unchanged. Strength 0 is
the op's "off" setting.

Version 1 was corrected in place (issue #209) to match its declared
"0 = off": strength 0 used to return an RGBA input as RGBA while every
other strength returns RGB. Saved recipes at strength 0 now render as
off, in the same mode as any other strength. The registry accepts one
version per op, so a v2 would have made every saved recipe with this
op fail to load.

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
