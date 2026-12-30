"""Edit op ``film_look``: a creative film stock look (issue #71).

Wraps :func:`studio.filmprofiles.apply_profile` unchanged. Looks are
inspired by stock characteristics, not manufacturer data. The op sits
after ``neutral`` and before ``levels`` (owner decision, 2026-11-30,
ADR-0011). The default strength 0 is the op's "off" setting; exposure
dicts use strength 1.0, as the preview window always has.

Version 1 was corrected in place (issue #209) to match its declared
"0 = off": strength 0 used to return an RGBA input as RGBA while every
other strength returns RGB. Saved recipes at strength 0 now render as
off, in the same mode as any other strength. The registry accepts one
version per op, so a v2 would have made every saved recipe with this
op fail to load.

Issue: https://github.com/NRC2021/densilume/issues/71
"""

from .. import filmprofiles
from ._schema import Param, check_params

ID = "film_look"
VERSION = 1
LABEL = "film profile"


def _profile_ids():
    return tuple(profile["id"] for profile in filmprofiles.PROFILES)


PARAMS = (
    Param("profile", "choice", None, None, filmprofiles.PROFILES[0]["id"], _profile_ids),
    Param("strength", "number", 0.0, 1.0, 0.0),
)


def validate(params):
    """Normalised params; raises ValueError (also on an unknown profile)."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True when the strength is 0 (the look is fully blended out)."""
    return validate(params)["strength"] == 0.0


def apply_pil(image, params):
    """``filmprofiles.apply_profile`` on a NEW image; the input is untouched."""
    p = validate(params)
    return filmprofiles.apply_profile(image, p["profile"], p["strength"])
