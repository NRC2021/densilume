"""Film stock profiles (GitHub issue #52).

Eight look profiles for the preview/adjust round, applied as a soft
color-grading stack on top of ``studio/adjust.py``. HONESTY: these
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
"""

import copy

from PIL import Image

from . import adjust

#: The honesty note every profile carries (shown verbatim in the UI).
NOTE = "inspired by stock characteristics — not manufacturer data"

#: The catalog: exactly 8 profiles. ``base_rgb`` is a 0..255 color hint
#: of the stock's base cast, ``contrast`` 0.5..2.0, ``warmth`` -1.0..1.0
#: (positive = warmer). Creative looks — not manufacturer data.
PROFILES = [
    {
        "id": "portra-400",
        "name": "Portra 400",
        "kind": "color",
        "base_rgb": (232, 206, 190),
        "contrast": 0.90,
        "warmth": 0.35,
        "note": NOTE,
    },
    {
        "id": "portra-800",
        "name": "Portra 800",
        "kind": "color",
        "base_rgb": (234, 202, 182),
        "contrast": 0.85,
        "warmth": 0.45,
        "note": NOTE,
    },
    {
        "id": "ektar-100",
        "name": "Ektar 100",
        "kind": "color",
        "base_rgb": (226, 218, 210),
        "contrast": 1.30,
        "warmth": -0.15,
        "note": NOTE,
    },
    {
        "id": "gold-200",
        "name": "Gold 200",
        "kind": "color",
        "base_rgb": (238, 212, 172),
        "contrast": 1.10,
        "warmth": 0.50,
        "note": NOTE,
    },
    {
        "id": "ultramax-400",
        "name": "UltraMax 400",
        "kind": "color",
        "base_rgb": (234, 210, 180),
        "contrast": 1.15,
        "warmth": 0.35,
        "note": NOTE,
    },
    {
        "id": "hp5-plus",
        "name": "HP5 Plus",
        "kind": "bw",
        "base_rgb": (224, 221, 216),
        "contrast": 1.15,
        "warmth": 0.10,
        "note": NOTE,
    },
    {
        "id": "tri-x-400",
        "name": "Tri-X 400",
        "kind": "bw",
        "base_rgb": (228, 220, 208),
        "contrast": 1.30,
        "warmth": 0.15,
        "note": NOTE,
    },
    {
        "id": "delta-400",
        "name": "Delta 400",
        "kind": "bw",
        "base_rgb": (222, 223, 225),
        "contrast": 1.10,
        "warmth": -0.10,
        "note": NOTE,
    },
]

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
    profile = get_profile(profile_id)
    strength_v = adjust._number(strength, "strength", 0.0, 1.0)
    if strength_v == 0.0:
        return adjust._work_copy(image)
    to_luma = image.mode == "L"
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    full = adjust.apply_white_balance(
        rgb, adjust.white_balance_gains(profile["base_rgb"])
    )
    r, g, b = full.split()
    contrast_lut = _contrast_lut(profile["contrast"])
    full = Image.merge("RGB", (r.point(contrast_lut), g.point(contrast_lut), b.point(contrast_lut)))
    r, g, b = full.split()
    red_lut, green_lut, blue_lut = _warmth_luts(profile["warmth"])
    full = Image.merge("RGB", (r.point(red_lut), g.point(green_lut), b.point(blue_lut)))
    out = Image.blend(rgb, full, strength_v)
    return out.convert("L") if to_luma else out
