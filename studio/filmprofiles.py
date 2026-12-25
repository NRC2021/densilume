"""Film stock profiles (GitHub issues #52 and #91).

Eight look profiles for the preview/adjust round, applied as a soft
color-grading stack on top of ``studio/adjust.py``. Since issue #91 they
are data: one file each in ``studio/profiles/``, in the format
:mod:`studio.profile_schema` describes, read once at import. The
photographer's own looks render through the same :func:`apply_look`.
HONESTY: these
profiles are inspired by stock characteristics — not manufacturer
data. No manufacturer publishes tone curves or base colors to us;
each entry is a hand-tuned creative look named after the stock whose
character it echoes, and every profile dict carries that disclaimer
in its ``note`` field so UI surfaces can show it verbatim.

An applied profile composes three steps toward the stock's look:
base neutralization toward ``base_rgb`` (per-channel gains from
:func:`studio.adjust.white_balance_gains` on the profile's base
hint), a contrast curve around mid-gray, and a warmth shift. The
``strength`` parameter (0.0..1.0) blends the result with the
untouched input: 0.0 is a plain copy, 1.0 is the full effect.

Pure stdlib + PIL + ``studio.adjust`` — no GTK, headless-testable.

Issue: https://github.com/NRC2021/densilume/issues/52
Issue: https://github.com/NRC2021/densilume/issues/91
"""

import copy

from PIL import Image

from . import adjust, profile_schema

#: The honesty note every profile carries (shown verbatim in the UI).
NOTE = "inspired by stock characteristics — not manufacturer data"


def _load_shipped_looks() -> list:
    """The looks in ``studio/profiles/``, in file-name order (issue #91)."""
    looks = []
    for path in sorted(profile_schema.shipped_profiles_dir().glob("*.json")):
        profile = profile_schema.check_document(profile_schema.read_json(path))
        if profile["kind"] != profile_schema.KIND_LOOK:
            continue
        settings = profile_schema.check_look_settings("settings", profile["settings"])
        look = {
            "id": profile["id"],
            "name": profile["name"],
            "kind": settings["film"],
            "base_rgb": tuple(settings["base_rgb"]),
            "contrast": settings["contrast"],
            "warmth": settings["warmth"],
            "note": profile["note"],
        }
        if "strength" in settings:
            look["strength"] = settings["strength"]
        looks.append(look)
    return looks


#: The looks that come with the app. ``base_rgb`` is a 0..255 color hint
#: of the stock's base cast, ``contrast`` 0.5..2.0, ``warmth`` -1.0..1.0
#: (positive = warmer). Creative looks — not manufacturer data.
PROFILES = _load_shipped_looks()

#: Warmth shift magnitudes: red/green gain and blue loss per unit of
#: the profile's ``warmth`` value (0..255 domain).
_WARMTH_RED = 16.0
_WARMTH_GREEN = 4.0
_WARMTH_BLUE = -16.0


def list_profiles() -> list:
    """Deep copies of :data:`PROFILES`, safe for callers to mutate."""
    return copy.deepcopy(PROFILES)


def get_profile(profile_id) -> dict:
    """Deep copy of one profile dict.

    Raises KeyError with a clear message naming the unknown id and
    the known ones.
    """
    for profile in PROFILES:
        if profile["id"] == profile_id:
            return copy.deepcopy(profile)
    known = ", ".join(profile["id"] for profile in PROFILES)
    raise KeyError(f"unknown film profile {profile_id!r} (known: {known})")


def _contrast_lut(contrast):
    """Per-channel S-curve around 127.5; contrast 1.0 is identity."""
    return [
        min(255, max(0, int(round(127.5 + (v - 127.5) * contrast))))
        for v in range(256)
    ]


def _warmth_luts(warmth):
    """Per-channel warmth shift LUTs: red up, blue down, green slight."""
    red = _WARMTH_RED * warmth
    green = _WARMTH_GREEN * warmth
    blue = _WARMTH_BLUE * warmth

    def lut(shift):
        return [min(255, max(0, int(round(v + shift)))) for v in range(256)]

    return lut(red), lut(green), lut(blue)


def apply_profile(image, profile_id, strength=1.0) -> Image:
    """Compose a film stock look onto ``image``; returns a NEW image.

    Steps at full strength: base neutralization toward the profile's
    ``base_rgb``, the contrast curve, then the warmth shift. ``strength``
    blends the result with the untouched input — 0.0 returns an
    untouched copy, 1.0 the full effect. "L" input stays "L" (the
    stack runs in RGB and converts back); other non-RGB modes convert
    to "RGB", at every strength including 0.0 (issue #209). Raises
    ValueError on ``strength`` outside 0.0..1.0 and KeyError on an
    unknown ``profile_id``. The input is never mutated or closed.
    """
    return apply_look(image, get_profile(profile_id), strength)


def apply_look(image, look, strength=1.0) -> Image:
    """:func:`apply_profile` for a look given by its values (issue #91).

    ``look`` holds ``base_rgb``, ``contrast`` and ``warmth``, and
    optionally a ``strength`` of its own (default 1) that ``strength`` is
    multiplied by: a look saved at 0.6 renders at 0.6 when it is used at
    full strength.
    """
    strength_v = adjust._number(strength, "strength", 0.0, 1.0) * look.get("strength", 1.0)
    if strength_v == 0.0:
        return adjust._work_copy(image)
    to_luma = image.mode == "L"
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    full = adjust.apply_white_balance(
        rgb, adjust.white_balance_gains(look["base_rgb"])
    )
    r, g, b = full.split()
    contrast_lut = _contrast_lut(look["contrast"])
    full = Image.merge("RGB", (r.point(contrast_lut), g.point(contrast_lut), b.point(contrast_lut)))
    r, g, b = full.split()
    red_lut, green_lut, blue_lut = _warmth_luts(look["warmth"])
    full = Image.merge("RGB", (r.point(red_lut), g.point(green_lut), b.point(blue_lut)))
    out = Image.blend(rgb, full, strength_v)
    return out.convert("L") if to_luma else out
