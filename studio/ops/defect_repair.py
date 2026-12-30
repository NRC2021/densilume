"""Edit op ``defect_repair``: software dust and scratch repair (issue #71).

Wraps :func:`studio.adjust.smart_heal` unchanged. This is SOFTWARE
defect detection and repair only (ADR-0006: the V550 has no infrared
channel). The default sensitivity 0 is the op's "off" setting; exposure
dicts bring their own sensitivity (50 by default) through
``studio.recipe.exposure_to_recipe``.

Version 1 was corrected in place (issue #209) to match its declared
"0 = off": sensitivity 0 used to still repair a pure-white speck on
pure black. Saved recipes at sensitivity 0 now render as off. The
registry accepts one version per op, so a v2 would have made every
saved recipe with this op fail to load.

Issue: https://github.com/NRC2021/densilume/issues/71
"""

from .. import adjust
from ._schema import Param, check_params

ID = "defect_repair"
VERSION = 1
LABEL = "smart heal"
PARAMS = (Param("sensitivity", "number", 0.0, 100.0, 0.0),)


def validate(params):
    """Normalised params; raises ValueError."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True when the op is set to do nothing (sensitivity 0)."""
    return validate(params)["sensitivity"] == 0.0


def apply_pil(image, params):
    """``adjust.smart_heal`` on a NEW image; the input is untouched."""
    p = validate(params)
    return adjust.smart_heal(image, p["sensitivity"])
