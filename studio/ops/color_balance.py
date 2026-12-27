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
    ``bool``, default ``True``. When set, the brightness part of each
    pixel's shift is taken out along the grey axis: with luma weights
    ``w = (0.299, 0.587, 0.114)`` (they sum to 1) and the raw shift
    ``d``,

    ``d' = d − (w·d) · (1, 1, 1)``  so  ``w·d' = 0``

    — the colour moves, the brightness does not. What is removed is a
    grey, so the shift keeps its own hue: a Cyan–Red push stays a pure
    red/cyan move (the other two channels move together), and an equal
    push on all three axes, which is pure brightness, changes nothing.
    (The first draft removed it along ``w`` itself, which is not grey
    and tinted the result; PR #153 probe.) Where the 0..255
    clamp then cuts a channel's share of the shift off (the shadows
    window is strongest at black, the highlights window at white), the
    brightness the clamp lost is handed back to the channels that
    still have room, in up to three passes::

        new = clamp(c + d')
        repeat ≤ 3: err = Y − w·new
                    free = channels that can still move in err's direction
                    every free channel += err / Σ w[free]   (clamped)

    so pure black and pure white stay put with the flag on, and every
    pixel keeps its brightness to within rounding (PR #153 review).
    Unclipped pixels need no pass and are unchanged by it. This path
    depends on the pixel's RGB, not on its luma alone, so it runs per
    band through ``PIL.ImageMath`` in 32-bit float, in strips of rows
    (:mod:`._rows`, byte-identical, bounded memory), and rounds half up
    once at the end. When clear, the raw channel shifts are added as
    they are (which also brightens or darkens the range), through
    per-luma lookup tables.

Identity is every offset at 0 (whatever ``preserve_luminosity`` says).
Any single-band ``"L"`` input, which has no chroma to rebalance,
returns an equal copy on a NEW image. An identity request returns a
NEW copy in the work mode every op uses (``adjust._work_copy``): ``"L"``
and ``"RGB"`` keep their mode, any other mode (RGBA, say) converts to
``"RGB"``, exactly as at a non-zero setting. Bad
parameters raise ``ValueError`` naming ``color_balance.<param>``.

Issue: https://github.com/NRC2021/densilume/issues/82
"""

from PIL import Image, ImageChops, ImageMath

from .. import adjust
from ._rows import apply_in_row_strips
from ._schema import Param, check_params

ID = "color_balance"
VERSION = 1
LABEL = "colour balance"

#: An ``"L"`` input comes back unchanged at every setting (see
#: :func:`apply_pil`), so a 16/48-bit render of a one-channel file skips
#: this op rather than falling back to 8 bits (issue #290).
LEAVES_GREY_UNCHANGED = True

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
    """Per-channel ``(pos, neg)`` int LUT pairs carrying the raw signed shift.

    Used only with ``preserve_luminosity`` off (that path is
    :func:`_preserved`). Each pixel's shift is a function of its luma alone, so it is one
    256-entry table per channel: ``pos`` holds the clamped positive
    part, ``neg`` the clamped negative part, both in 0..255. A band
    then moves as ``band + pos − neg`` through ImageChops, which
    saturates at 0..255 — and because a pixel's shift has a single
    sign, the staged add/subtract equals the exact clamped result.
    """
    ranges = tuple(p[name] for name in _RANGES)
    pos = [[], [], []]
    neg = [[], [], []]
    for luma in range(256):
        windows = _windows(luma)
        delta = [
            _OFFSET_UNIT
            * sum(ranges[k][channel] * windows[k] for k in range(3))
            for channel in range(3)
        ]
        for channel in range(3):
            value = int(round(delta[channel]))
            value = min(255, max(-255, value))
            pos[channel].append(value if value > 0 else 0)
            neg[channel].append(-value if value < 0 else 0)
    return [(pos[c], neg[c]) for c in range(3)]


def apply_pil(image, params):
    """The colour balance on a NEW image; the input is never touched.

    ``"L"`` input comes back as an equal copy, identity (all offsets 0)
    as a work-mode copy (``"L"``/``"RGB"`` kept, anything else converted
    to ``"RGB"``); other non-RGB modes convert to ``"RGB"`` first. Raises
    ValueError on bad params, before any pixel work.
    """
    p = validate(params)
    if not _shifted(p) or image.mode == "L":
        return adjust._work_copy(image)
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if p["preserve_luminosity"]:
        return apply_in_row_strips(_preserved, rgb, p)
    luma = rgb.convert("L")
    red, green, blue = rgb.split()
    bands = []
    for channel, (pos, neg) in zip((red, green, blue), _delta_tables(p)):
        shifted = ImageChops.add(channel, luma.point(pos))
        bands.append(ImageChops.subtract(shifted, luma.point(neg)))
    return Image.merge("RGB", bands)


#: Passes that hand clipped brightness back (see the module docstring).
_REDISTRIBUTE_PASSES = 3


def _preserved(rgb, p):
    """The ``preserve_luminosity`` path: grey-axis shift, clamp, give back.

    Per band in 32-bit float through ``PIL.ImageMath``. See the module
    docstring for the method; every pixel is rounded half up once, at
    the end.
    """
    ranges = tuple(p[name] for name in _RANGES)
    bands = [band.convert("F") for band in rgb.split()]
    luma = ImageMath.lambda_eval(
        lambda a: _LUMA[0] * a["r"] + _LUMA[1] * a["g"] + _LUMA[2] * a["b"],
        r=bands[0],
        g=bands[1],
        b=bands[2],
    )
    # The three window weights, then each channel's raw shift.
    t = ImageMath.lambda_eval(lambda a: a["y"] / 255.0, y=luma)
    windows = (
        ImageMath.lambda_eval(lambda a: (1.0 - a["t"]) * (1.0 - a["t"]), t=t),
        ImageMath.lambda_eval(lambda a: 4.0 * a["t"] * (1.0 - a["t"]), t=t),
        ImageMath.lambda_eval(lambda a: a["t"] * a["t"], t=t),
    )
    raw = []
    for channel in range(3):
        s_, m_, h_ = (_OFFSET_UNIT * ranges[k][channel] for k in range(3))
        raw.append(
            ImageMath.lambda_eval(
                lambda a, s_=s_, m_=m_, h_=h_: s_ * a["ws"] + m_ * a["wm"] + h_ * a["wh"],
                ws=windows[0],
                wm=windows[1],
                wh=windows[2],
            )
        )
    # Take the shift's brightness w·d out along the grey axis (1, 1, 1):
    # w·d' = 0 because the weights sum to 1, and no hue is added.
    along = ImageMath.lambda_eval(
        lambda a: _LUMA[0] * a["d0"] + _LUMA[1] * a["d1"] + _LUMA[2] * a["d2"],
        d0=raw[0],
        d1=raw[1],
        d2=raw[2],
    )
    new = [
        ImageMath.lambda_eval(
            lambda a: _clamp(a, a["c"] + a["d"] - a["k"]),
            c=bands[c],
            d=raw[c],
            k=along,
        )
        for c in range(3)
    ]
    for _ in range(_REDISTRIBUTE_PASSES):
        err = ImageMath.lambda_eval(
            lambda a: a["y"]
            - (_LUMA[0] * a["n0"] + _LUMA[1] * a["n1"] + _LUMA[2] * a["n2"]),
            y=luma,
            n0=new[0],
            n1=new[1],
            n2=new[2],
        )
        # A channel is free when it can still move in err's direction.
        free = [
            ImageMath.lambda_eval(
                lambda a: (a["e"] > 0) * (a["n"] < 255.0)
                + (a["e"] < 0) * (a["n"] > 0.0),
                e=err,
                n=new[c],
            )
            for c in range(3)
        ]
        weight = ImageMath.lambda_eval(
            lambda a: _LUMA[0] * a["f0"] + _LUMA[1] * a["f1"] + _LUMA[2] * a["f2"],
            f0=free[0],
            f1=free[1],
            f2=free[2],
        )
        step = ImageMath.lambda_eval(
            lambda a: a["e"] / a["max"](a["w"], 1e-6) * (a["w"] > 0),
            e=err,
            w=weight,
        )
        new = [
            ImageMath.lambda_eval(
                lambda a: _clamp(a, a["n"] + a["f"] * a["s"]),
                n=new[c],
                f=free[c],
                s=step,
            )
            for c in range(3)
        ]
    # Half-up rounding: values lie in 0..255, so +0.5 then F -> I truncates.
    out = [
        ImageMath.lambda_eval(lambda a: a["n"] + 0.5, n=band).convert("I").convert("L")
        for band in new
    ]
    return Image.merge("RGB", out)


def _clamp(a, value):
    """``value`` clamped to 0..255 inside an ImageMath expression."""
    return a["min"](a["max"](value, 0.0), 255.0)
