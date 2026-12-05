"""Edit op ``color_balance``: tonal-range colour balance (issue #82, PAR-15).

Cross-channel by design — each pixel's shift depends on its luminance —
so this op declares NO ``lut()``: it breaks a LUT run in
:mod:`studio.render` and runs through ``apply_pil``, in-process at
8-bit (the issue's scope for proxies and 8-bit output).

Parameters
----------

``shadows``, ``midtones``, ``highlights``
    Each is a ``number3`` offset triple in −100..100, one value per
    colour axis in this order:

    1. cyan–red      (negative = cyan,      positive = red);
    2. magenta–green (negative = magenta,   positive = green);
    3. yellow–blue   (negative = yellow,    positive = blue).

    Every range is a smooth luminance window over ``t = Rec.601
    luminance / 255`` (the same luma Pillow's ``convert("L")`` uses):

    - ``shadows``    weight ``(1 − t)²``  — 1 at black, 0 at white;
    - ``midtones``   weight ``4t(1 − t)`` — 1 at mid, 0 at both ends;
    - ``highlights`` weight ``t²``        — 1 at white, 0 at black.

    A range's offset moves only its own axis channel, by ``offset ×
    1.27 × weight`` levels: an offset of 100 at weight 1 moves that
    channel 127 levels (half the 0..255 range). Because the windows are
    zero at the opposite end, a full-strength shadow shift leaves
    highlights untouched and vice versa (pinned by the acceptance test
    in ``tests/test_color_ops.py``).

``preserve_luminosity``
    ``bool``, default ``True``. When set, each pixel's shift is
    projected onto the plane that leaves its Rec.601 luminance
    unchanged: with luma weights ``w = (0.299, 0.587, 0.114)`` and the
    raw shift ``d``,

    ``d' = d − w · (w·d) / ‖w‖²``  so  ``w·d' = 0``

    before the 0..255 clamp — the colour moves, the brightness does
    not. When clear, the raw channel shifts are added as they are
    (which also brightens or darkens the range).

Identity is every offset at 0 (whatever ``preserve_luminosity`` says).
An identity request — and any single-band ``"L"`` input, which has no
chroma to rebalance — returns an equal copy on a NEW image. Other
non-RGB modes convert to ``"RGB"`` first, as the other ops do. Bad
parameters raise ``ValueError`` naming ``color_balance.<param>``.

Issue: https://github.com/NRC2021/densilume/issues/82
"""

from PIL import Image, ImageChops

from ._schema import Param, check_params

ID = "color_balance"
VERSION = 1
LABEL = "colour balance"

PARAMS = (
    Param("shadows", "number3", -100.0, 100.0, [0.0, 0.0, 0.0]),
    Param("midtones", "number3", -100.0, 100.0, [0.0, 0.0, 0.0]),
    Param("highlights", "number3", -100.0, 100.0, [0.0, 0.0, 0.0]),
    Param("preserve_luminosity", "bool", None, None, True),
)

#: A full-scale offset (±100) at window weight 1.0 moves its channel by
#: ±127 levels — half the 0..255 range.
_OFFSET_UNIT = 1.27

#: Rec.601 luminance weights, the float form of Pillow's "L" band.
_LUMA = (0.299, 0.587, 0.114)
_LUMA_NORM = sum(weight * weight for weight in _LUMA)

#: The three tonal ranges, in ``PARAMS`` order.
_RANGES = ("shadows", "midtones", "highlights")


def validate(params):
    """Normalised params; raises ValueError naming the bad parameter."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True when every offset is 0 (``preserve_luminosity`` then does nothing)."""
    p = validate(params)
    return not _shifted(p)


def _shifted(p):
    """True when at least one offset is non-zero."""
    return any(
        value
        for name in _RANGES
        for value in p[name]
    )


def _windows(luma):
    """The (shadows, midtones, highlights) window weights for ``luma`` 0..255."""
    t = luma / 255.0
    return ((1.0 - t) ** 2, 4.0 * t * (1.0 - t), t * t)


def _delta_tables(p):
    """Per-channel ``(pos, neg)`` int LUT pairs carrying the signed shift.

    Each pixel's shift is a function of its luma alone, so it is one
    256-entry table per channel: ``pos`` holds the clamped positive
    part, ``neg`` the clamped negative part, both in 0..255. A band
    then moves as ``band + pos − neg`` through ImageChops, which
    saturates at 0..255 — and because a pixel's shift has a single
    sign, the staged add/subtract equals the exact clamped result.
    """
    ranges = tuple(p[name] for name in _RANGES)
    preserve = p["preserve_luminosity"]
    pos = [[], [], []]
    neg = [[], [], []]
    for luma in range(256):
        windows = _windows(luma)
        delta = [
            _OFFSET_UNIT
            * sum(ranges[k][channel] * windows[k] for k in range(3))
            for channel in range(3)
        ]
        if preserve:
            shift = sum(_LUMA[c] * delta[c] for c in range(3)) / _LUMA_NORM
            delta = [delta[c] - _LUMA[c] * shift for c in range(3)]
        for channel in range(3):
            value = int(round(delta[channel]))
            value = min(255, max(-255, value))
            pos[channel].append(value if value > 0 else 0)
            neg[channel].append(-value if value < 0 else 0)
    return [(pos[c], neg[c]) for c in range(3)]


def apply_pil(image, params):
    """The colour balance on a NEW image; the input is never touched.

    Identity (all offsets 0) and ``"L"`` input come back as an equal
    copy; other non-RGB modes convert to ``"RGB"`` first. Raises
    ValueError on bad params, before any pixel work.
    """
    p = validate(params)
    if not _shifted(p) or image.mode == "L":
        return image.copy()
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    luma = rgb.convert("L")
    red, green, blue = rgb.split()
    bands = []
    for channel, (pos, neg) in zip((red, green, blue), _delta_tables(p)):
        shifted = ImageChops.add(channel, luma.point(pos))
        bands.append(ImageChops.subtract(shifted, luma.point(neg)))
    return Image.merge("RGB", bands)
