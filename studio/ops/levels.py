"""Edit op ``levels``: black point, mid gamma, white point (issues #71, #77).

v1 is one shared LUT for R, G and B (:func:`studio.adjust.levels`).
Issue #77 adds optional PER-CHANNEL overrides ``r``/``g``/``b``: each is
``None`` (or absent — "use the master values") or ``[black, mid,
white]``, validated with the same rules as the master triple
(``black``/``white`` whole in 0..255, ``black < white``; ``mid`` gamma
in 0.1..10.0).

Decision P4: ``VERSION`` stays **1** and the v2 params are purely
additive with identity defaults — ``validate_op`` rejects any version
≠ ``VERSION``, so a bump would break every existing recipe. Master-only
params therefore render byte-identically to v1 (pinned by
``tests/test_levels_v2.py`` with a 256-input LUT comparison), and
``apply_pil`` still delegates to ``adjust.levels`` with the exact call
shape ``tests/test_ops.py`` pins.

The module also owns :func:`clipping_mask` (issue #77): the pure
red/blue overlay that marks the pixels a render clips.

Issue: https://github.com/NRC2021/densilume/issues/71
Issue: https://github.com/NRC2021/densilume/issues/77
"""

from PIL import Image, ImageChops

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

#: The per-channel override params (issue #77): ``None`` — or an absent
#: key — means "use the master values". They are deliberately NOT
#: declared in :data:`PARAMS`: ``tests/test_ops.py`` generates its
#: invalid cases from ``PARAMS`` and requires every declared param to
#: reject ``None``, while ``None`` is exactly the valid "follow master"
#: default here (and ``validate({})`` must return the declared keys
#: only). They are validated by :func:`validate` instead.
CHANNEL_PARAMS = ("r", "g", "b")

#: Overlay colours for clipped pixels (issue #77): solid red on a
#: shadow-clipped pixel (any channel at 0), solid blue on a
#: highlight-clipped pixel (any channel at 255), transparent elsewhere.
SHADOW_COLOR = (255, 0, 0, 255)
HIGHLIGHT_COLOR = (0, 0, 255, 255)


def _check_channel(key, value):
    """Validate one ``r``/``g``/``b`` override; return it or None.

    ``None`` means "use the master values"; a list or tuple of exactly
    three values is normalised like the master triple. Raises ValueError
    naming ``levels.<key>``.
    """
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(
            f"{ID}.{key} must be None or [black, mid, white], got {value!r}"
        )
    black = adjust._integer(value[0], f"{ID}.{key}.black", 0, 255)
    mid = adjust._number(value[1], f"{ID}.{key}.mid", 0.1, 10.0)
    white = adjust._integer(value[2], f"{ID}.{key}.white", 0, 255)
    if black >= white:
        raise ValueError(
            f"{ID}.{key}.black must be less than {ID}.{key}.white, "
            f"got {black} >= {white}"
        )
    return [black, mid, white]


def validate(params):
    """Normalised params; raises ValueError, also when black >= white.

    The master triple is checked exactly as in v1. Present ``r``/``g``/
    ``b`` overrides are validated per channel (``None`` = follow the
    master values); an absent override stays absent from the result, so
    ``validate({})`` still returns exactly the declared master keys.
    """
    if not isinstance(params, dict):
        raise ValueError(f"{ID} params must be a dict, got {params!r}")
    master = {
        key: value for key, value in params.items() if key not in CHANNEL_PARAMS
    }
    p = check_params(ID, master, PARAMS)
    if p["black"] >= p["white"]:
        raise ValueError(
            f"{ID}.black must be less than {ID}.white, got {p['black']} >= {p['white']}"
        )
    for key in CHANNEL_PARAMS:
        if key in params:
            p[key] = _check_channel(key, params[key])
    return p


def _effective(p, key):
    """One channel's effective ``(black, mid, white)`` — override or master."""
    channel = p.get(key)
    if channel is not None:
        return tuple(channel)
    return (p["black"], p["mid"], p["white"])


def is_identity(params):
    """True when R, G and B all resolve to ``(0, 1.0, 255)``.

    A channel with no override follows the master values, so master
    identity with no overrides is identity — as in v1 — and three
    explicit identity overrides are identity even over a non-identity
    master (every channel then renders unchanged).
    """
    p = validate(params)
    identity = (0, 1.0, 255)
    return all(_effective(p, key) == identity for key in CHANNEL_PARAMS)


def _channel_lut(black, mid, white):
    """The integer 256-entry LUT one channel renders through.

    The exact loop :func:`studio.adjust.levels` builds its LUT with, so
    rounding these entries reproduces that function byte for byte.
    """
    span = white - black
    lut = []
    for v in range(256):
        x = (v - black) / span
        if x <= 0.0:
            out = 0
        elif x >= 1.0:
            out = 255
        else:
            out = int(round(255.0 * (x ** (1.0 / mid))))
        lut.append(min(255, max(0, out)))
    return lut


def apply_pil(image, params):
    """Levels on a NEW image; the input is untouched.

    Master-only params delegate to ``adjust.levels`` exactly as v1 —
    byte-identical output and the same call shape the delegation tests
    pin. With any ``r``/``g``/``b`` override each channel renders
    through its own LUT (an unoverridden channel keeps the master LUT,
    so R-only levels leave G and B byte-identical).

    Mode policy matches the rest of the project: "L" keeps its mode.
    A single-channel image has no separate R, G and B, so overrides
    only render when all three effective triples are the same (one
    shared LUT — exactly what the fused LUT run in ``studio/render.py``
    accepts); differing per-channel values on an "L" image raise
    ValueError instead of silently promoting the mode.
    """
    p = validate(params)
    if all(p.get(key) is None for key in CHANNEL_PARAMS):
        return adjust.levels(image, p["black"], p["mid"], p["white"])
    tables = [_channel_lut(*_effective(p, key)) for key in CHANNEL_PARAMS]
    if image.mode == "L":
        if tables[0] == tables[1] == tables[2]:
            return image.point(tables[0])
        raise ValueError(
            "levels per-channel values need an RGB image — a single-channel "
            "(\"L\") image has no separate R, G and B to adjust"
        )
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    r, g, b = rgb.split()
    return Image.merge(
        "RGB",
        (r.point(tables[0]), g.point(tables[1]), b.point(tables[2])),
    )


def lut(params):
    """Per-channel float LUTs ``[r, g, b]``, 256 entries each, in 0..255.

    Each channel uses its effective triple (its own override when set,
    the master values otherwise), so master-only params give three
    identical tables — byte-for-byte the v1 curve. Unrounded, for later
    LUT fusion (PAR-02). Rounding each entry gives exactly the integer
    LUT :func:`apply_pil` uses.
    """
    p = validate(params)
    tables = []
    for key in CHANNEL_PARAMS:
        black, mid, white = _effective(p, key)
        span = white - black
        curve = []
        for v in range(256):
            x = (v - black) / span
            if x <= 0.0:
                curve.append(0.0)
            elif x >= 1.0:
                curve.append(255.0)
            else:
                curve.append(min(255.0, 255.0 * (x ** (1.0 / mid))))
        tables.append(curve)
    return tables


def clipping_mask(rendered):
    """RGBA overlay marking exactly the pixels ``rendered`` clips.

    A pixel is shadow-clipped when ANY of its channels renders at 0
    (marked red, :data:`SHADOW_COLOR`) and highlight-clipped when ANY
    channel renders at 255 (marked blue, :data:`HIGHLIGHT_COLOR`); a
    pixel that is both is marked red. Every other pixel is fully
    transparent ``(0, 0, 0, 0)``. The input is untouched; non-RGB input
    converts to RGB first (an "L" pixel clips when its single level is
    0 or 255).

    The mask reflects whatever image it is given — the preview window
    applies it to the live PROXY render; the final output is
    unaffected.
    """
    rgb = rendered if rendered.mode == "RGB" else rendered.convert("RGB")
    at_zero = [255 if value == 0 else 0 for value in range(256)]
    at_full = [255 if value == 255 else 0 for value in range(256)]
    r, g, b = rgb.split()
    shadow = ImageChops.lighter(
        ImageChops.lighter(r.point(at_zero), g.point(at_zero)), b.point(at_zero)
    )
    highlight = ImageChops.lighter(
        ImageChops.lighter(r.point(at_full), g.point(at_full)), b.point(at_full)
    )
    # Shadow wins where a pixel clips at both ends (red precedence).
    blue = ImageChops.subtract(highlight, shadow)
    alpha = ImageChops.lighter(shadow, highlight)
    transparent = Image.new("L", rgb.size, 0)
    return Image.merge("RGBA", (shadow, transparent, blue, alpha))


def overlay_clipping(rendered):
    """A NEW RGB image: ``rendered`` with :func:`clipping_mask` painted over it.

    Clipped pixels take the solid overlay colour (red for shadows, blue
    for highlights); every other pixel is ``rendered``'s own, unchanged.
    The input is untouched. Used for display only (the live proxy,
    issue #77): no saved file ever carries the overlay.
    """
    rgb = rendered if rendered.mode == "RGB" else rendered.convert("RGB")
    base = rgb.convert("RGBA")
    return Image.alpha_composite(base, clipping_mask(rgb)).convert("RGB")
