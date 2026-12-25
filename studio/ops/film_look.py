"""Edit op ``film_look``: a creative film stock look (issues #71, #91).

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

A photographer's own look (issue #91) travels inside the op: ``profile``
is its ``user-…`` id and the optional ``look`` param holds its name and
values, so the recipe renders the same on a computer that never had the
profile file, or after the file was changed or deleted. A look that comes
with the app is named by its id alone and never has ``look``, so every
recipe from before issue #91 validates, saves, hashes and renders exactly
as it did. ``look`` is deliberately NOT declared in :data:`PARAMS`, and
``VERSION`` stays 1, for ``invert``'s ``kind``'s reasons (issue #92).

Issue: https://github.com/NRC2021/densilume/issues/71
Issue: https://github.com/NRC2021/densilume/issues/91
"""

from .. import filmprofiles, profile_schema
from ._schema import Param, check_params

ID = "film_look"
VERSION = 1
LABEL = "film profile"

#: The optional param holding a photographer's own look (issue #91).
LOOK_PARAM = "look"


def _profile_ids():
    return tuple(profile["id"] for profile in filmprofiles.PROFILES)


PARAMS = (
    Param("profile", "choice", None, None, filmprofiles.PROFILES[0]["id"], _profile_ids),
    Param("strength", "number", 0.0, 1.0, 0.0),
)


def validate(params):
    """Normalised params; raises ValueError (also on an unknown profile).

    An own look needs both its ``user-…`` id and its ``look``; a look that
    comes with the app has neither (issue #91).
    """
    if not isinstance(params, dict) or LOOK_PARAM not in params:
        return check_params(ID, params, PARAMS)
    profile_id = profile_schema.check_id(f"{ID}.profile", params.get("profile"))
    if not profile_schema.is_user_id(profile_id):
        raise ValueError(
            f"{ID}.{LOOK_PARAM} is only for a photographer's own look, whose id "
            f"starts with {profile_schema.USER_ID_PREFIX!r}; got {profile_id!r}"
        )
    rest = {
        key: value for key, value in params.items() if key not in ("profile", LOOK_PARAM)
    }
    p = check_params(ID, rest, PARAMS)
    p["profile"] = profile_id
    p[LOOK_PARAM] = profile_schema.check_embedded_look(
        f"{ID}.{LOOK_PARAM}", params[LOOK_PARAM]
    )
    return p


def is_identity(params):
    """True when the strength is 0 (the look is fully blended out)."""
    return validate(params)["strength"] == 0.0


def apply_pil(image, params):
    """``filmprofiles.apply_profile`` on a NEW image; the input is untouched."""
    p = validate(params)
    if LOOK_PARAM in p:
        return filmprofiles.apply_look(image, p[LOOK_PARAM], p["strength"])
    return filmprofiles.apply_profile(image, p["profile"], p["strength"])
