"""Edit op ``selective_color``: change one range of colours (issue #83, PAR-16).

Six fixed hue ranges -- red 0°, yellow 60°, green 120°, cyan 180°,
blue 240°, magenta 300° -- plus two custom ranges with a settable
centre hue. Each range has a hue shift, a saturation change and a
lightness change; one shared falloff ``width`` sets how far from its
centre a range reaches.

Parameters (flat, so :mod:`studio.ops._schema` validates them unchanged)
-----------------------------------------------------------------------

For every range ``<r>`` in :data:`RANGES`:

``<r>_hue``
    Hue shift in degrees, −180..180, default 0. Positive turns red
    toward yellow (the HSV hue direction). The shift actually applied
    is capped by ``width`` -- see "The applied hue shift" below.
``<r>_saturation``
    −1..1, default 0. −1 turns the range grey at each pixel's own
    Rec.601 brightness, +1 doubles its colour (capped so that no
    channel clips).
``<r>_lightness``
    −1..1, default 0. +1 blends fully toward white, −1 toward black.

For the custom ranges only, ``custom1_center`` / ``custom2_center``:
the range's centre hue in degrees, 0..360 (360 is the same hue as 0);
defaults 30° (orange, skin tones) and 210° (sky blue).

``width``
    The falloff half-width in degrees, 10..180, default 60. At the
    default each range reaches zero exactly at its neighbour's centre,
    so red never touches blue (120° away), and the six fixed ranges'
    weights add up to 1 around the whole wheel.

A range whose three adjustments are 0 is inactive; when every range is
inactive the op is identity. Example op::

    {"op": "selective_color", "v": 1, "red_hue": 20.0,
     "red_saturation": -0.3, "custom1_center": 25.0,
     "custom1_lightness": 0.1, "width": 60.0, ...}

(``validate`` fills every other key with its identity default.)

The weighting, stated precisely
-------------------------------

For a pixel with 8-bit channels ``r, g, b``: ``max``, ``min``, the
chroma ``C = max − min`` and the HSV hue ``H`` in degrees (0 for a
grey, see :func:`rgb_hue`). For a range with centre ``c``:

- ``d`` = the angular distance between ``H`` and ``c`` (0..180);
- the hue weight (:func:`hue_weight`) is the raised cosine
  ``0.5 × (1 + cos(π d / width))`` while ``d < width``, else exactly 0;
- the chroma factor (:func:`chroma_factor`) is ``min(1, C / 64)``,
  so a neutral grey (``C = 0``) always has weight exactly 0 and
  near-greys, whose hue is unstable, are only lightly touched;
- the pixel's weight for the range (:func:`pixel_weight`) is the
  product of the two.

Every active range's weight ``W`` scales its own adjustments, and the
pixel's totals are the sums: hue shift ``Σ W·hue`` (each range's
*applied* shift, below), saturation factor
``1 + Σ W·saturation`` (at least 0), lightness ``Σ W·lightness``
(clamped to −1..1). The pixel is then changed in three steps, in 32-bit
float with one rounding (half up) at the end:

1. hue: rebuilt from HSV with its hue rotated by the shift (V and C
   kept);
2. saturation: every channel becomes ``Y + k × (c − Y)`` around the
   pixel's Rec.601 brightness ``Y``, with ``k`` the saturation factor
   capped at the largest value that keeps every channel in 0..255;
3. lightness: ``c + L × (255 − c)`` for ``L > 0`` (toward white) or
   ``c × (1 + L)`` for ``L < 0`` (toward black).

A pixel whose total weight over the active ranges is 0 is copied from
the input, byte for byte: shifting "red" leaves a pure-blue patch and
every neutral pixel untouched (the acceptance criteria).

The applied hue shift
---------------------

One range moves a hue ``H`` to ``H + s × w(d)`` (``s`` its shift,
``w`` the raised cosine above, chroma factor 1 at worst). The raised
cosine's steepest slope is ``|w'(d)| = π / (2 × width)`` per degree, at
``d = width / 2``, so that mapping keeps the order of hues -- no two
neighbouring hues cross, and a smooth gradient never bands -- exactly
while ``|s| < 2 × width / π`` (38.2° at the default width 60°). Each
range's shift is therefore applied clamped to 90 % of that limit::

    cap(width) = 0.9 × 2 × width / π = 1.8 × width / π
    applied    = max(−cap, min(cap, <r>_hue))

(:func:`hue_shift_cap`: 5.7° at width 10, 34.4° at 60, 103.1° at
180), which leaves every hue moving forward at least 0.1° per degree.
The schema still accepts −180..180, so pasted and older recipes load
unchanged; a shift beyond the cap renders byte-identical to the cap,
and the panel's ``Hue shift`` row never goes past it. The cap holds
per range: where two ranges overlap, their shifts add, so two ranges
pushed toward each other (or stacked on the same hues) can still make
hues meet -- an effect of combining ranges, not a fault.

Implementation
--------------

Cross-channel by design, so the op declares NO ``lut()``: it breaks a
LUT run in :mod:`studio.render` and runs through ``apply_pil``; a
16/48-bit render refuses it by name. The arithmetic runs per band
through ``PIL.ImageMath`` in 32-bit float (as ``studio/hdr.py`` does),
in-process at 8-bit, over strips of ``_rows.STRIP_ROWS`` rows (the op
and its mask work pixel by pixel, so strips give the whole image's
bytes with a fraction of the memory; issue #297) -- ImageMath has no
trigonometry, so the raised cosine is evaluated with an odd Taylor
polynomial of ``sin`` on ``[−π/2, π/2]`` whose truncation error is
below 1e-7, far under one 8-bit level. ``"L"`` input has no colour to
select and comes back as an equal copy; other non-RGB modes convert to
``"RGB"`` first, as the other ops do. Bad parameters raise ValueError
naming ``selective_color.<param>``.

The weighting is a public API: :func:`hue_weight`, :func:`rgb_hue`,
:func:`chroma_factor`, :func:`pixel_weight` (pure Python) and their
image forms :class:`HuePlanes`, :func:`weight_image` /
:func:`weight_mask`. Colour to grey (issue #84) reuses them.
:func:`hue_shift_cap` is public too (the panel's ``Hue shift`` bounds).

Issue: https://github.com/NRC2021/densilume/issues/83
"""

import math

from PIL import Image, ImageChops, ImageMath

from .. import adjust
from ._rows import apply_in_row_strips
from ._schema import Param, check_params

ID = "selective_color"
VERSION = 1
LABEL = "selective colour"

#: An ``"L"`` input comes back unchanged at every setting (see
#: :func:`apply_pil`), so a 16/48-bit render of a one-channel file skips
#: this op rather than falling back to 8 bits (issues #290, #350).
LEAVES_GREY_UNCHANGED = True

#: The six fixed ranges and their centre hues in degrees.
FIXED_CENTERS = (
    ("red", 0.0),
    ("yellow", 60.0),
    ("green", 120.0),
    ("cyan", 180.0),
    ("blue", 240.0),
    ("magenta", 300.0),
)

#: The custom ranges and their default centre hues (orange skin tones,
#: sky blue).
CUSTOM_DEFAULTS = (("custom1", 30.0), ("custom2", 210.0))

#: Every range, in display order.
RANGES = tuple(name for name, _ in FIXED_CENTERS) + tuple(
    name for name, _ in CUSTOM_DEFAULTS
)

#: The three adjustments each range carries.
ADJUSTMENTS = ("hue", "saturation", "lightness")

#: Default falloff half-width in degrees.
DEFAULT_WIDTH = 60.0

#: Chroma (max − min, 0..255) at which a pixel's colour counts fully.
CHROMA_FULL = 64.0

#: The applied hue shift's cap as a fraction of the exact limit
#: ``2 × width / π`` past which neighbouring hues cross.
HUE_SHIFT_CAP_FRACTION = 0.9


def _build_params():
    params = []
    for name in RANGES:
        params.append(Param(f"{name}_hue", "number", -180.0, 180.0, 0.0))
        params.append(Param(f"{name}_saturation", "number", -1.0, 1.0, 0.0))
        params.append(Param(f"{name}_lightness", "number", -1.0, 1.0, 0.0))
    for name, center in CUSTOM_DEFAULTS:
        params.append(Param(f"{name}_center", "number", 0.0, 360.0, center))
    params.append(Param("width", "number", 10.0, 180.0, DEFAULT_WIDTH))
    return tuple(params)


PARAMS = _build_params()


def validate(params):
    """Normalised params; raises ValueError naming ``selective_color.<param>``."""
    return check_params(ID, params, PARAMS)


def range_center(params, name):
    """The centre hue (degrees) of range ``name`` under normalised ``params``."""
    for fixed, center in FIXED_CENTERS:
        if fixed == name:
            return center
    if name in dict(CUSTOM_DEFAULTS):
        return params[f"{name}_center"]
    raise ValueError(f"{ID} has no range {name!r}; use one of {', '.join(RANGES)}")


def _range_is_active(params, name):
    return any(params[f"{name}_{key}"] != 0.0 for key in ADJUSTMENTS)


def active_ranges(params):
    """The ranges whose hue, saturation or lightness is not 0, in order."""
    p = validate(params)
    return [name for name in RANGES if _range_is_active(p, name)]


def is_identity(params):
    """True when every range's three adjustments are 0."""
    return not active_ranges(params)


# --- the weighting (public; issue #84 reuses it) ---------------------------


def hue_distance(a_deg, b_deg):
    """The angular distance between two hues in degrees, 0..180.

    Raises ValueError unless both hues are finite numbers.
    """
    a = adjust._number(a_deg, "a_deg", -math.inf, math.inf)
    b = adjust._number(b_deg, "b_deg", -math.inf, math.inf)
    diff = abs(a - b) % 360.0
    return min(diff, 360.0 - diff)


def hue_weight(hue_deg, center_deg, width_deg=DEFAULT_WIDTH):
    """Raised-cosine weight of hue ``hue_deg`` for a range centred on ``center_deg``.

    ``0.5 × (1 + cos(π d / width))`` for an angular distance
    ``d < width``, else exactly 0.0; 1.0 at the centre. Hues are in
    degrees (any finite value; taken modulo 360), ``width_deg`` in
    10..180. Raises ValueError on a non-number, a non-finite value or
    a width out of range.
    """
    hue = adjust._number(hue_deg, "hue_deg", -math.inf, math.inf)
    center = adjust._number(center_deg, "center_deg", -math.inf, math.inf)
    width = adjust._number(width_deg, "width_deg", 10.0, 180.0)
    distance = hue_distance(hue, center)
    if distance >= width:
        return 0.0
    return 0.5 * (1.0 + math.cos(math.pi * distance / width))


def hue_shift_cap(width_deg=DEFAULT_WIDTH):
    """The largest hue shift (degrees) the op applies at falloff ``width_deg``.

    ``0.9 × 2 × width / π``: 90 % of the shift at which the raised
    cosine's steepest slope would make neighbouring hues cross (see
    "The applied hue shift" in the module docstring). 34.4° at the
    default width 60°. Raises ValueError unless ``width_deg`` is a
    number in 10..180.
    """
    width = adjust._number(width_deg, "width_deg", 10.0, 180.0)
    return HUE_SHIFT_CAP_FRACTION * 2.0 * width / math.pi


def rgb_hue(r, g, b):
    """The HSV hue of an 8-bit pixel in degrees, 0 <= H < 360 (0 for a grey).

    The hexagonal hue PIL's "HSV" mode quantises; here unquantised.
    Raises ValueError unless every channel is a number in 0..255 (a
    bool is not a channel).
    """
    r, g, b = _channels((r, g, b))
    high = max(r, g, b)
    low = min(r, g, b)
    chroma = high - low
    if chroma == 0:
        return 0.0
    if r == high:
        hue = 60.0 * (g - b) / chroma
    elif g == high:
        hue = 60.0 * (b - r) / chroma + 120.0
    else:
        hue = 60.0 * (r - g) / chroma + 240.0
    return hue + 360.0 if hue < 0.0 else hue


def chroma_factor(chroma):
    """``min(1, chroma / CHROMA_FULL)``: 0 for a grey, 1 for a clear colour."""
    value = adjust._number(chroma, "chroma", 0.0, 255.0)
    return min(1.0, value / CHROMA_FULL)


def pixel_weight(rgb, center_deg, width_deg=DEFAULT_WIDTH):
    """One pixel's weight (0..1) for a range: hue weight × chroma factor.

    ``rgb`` is a list or tuple of three 0..255 numbers. A grey is
    exactly 0.0. Raises ValueError on a bad pixel, centre or width
    (checked for greys too).
    """
    r, g, b = _channels(rgb)
    weight = hue_weight(rgb_hue(r, g, b), center_deg, width_deg)
    chroma = max(r, g, b) - min(r, g, b)
    if chroma == 0:
        return 0.0
    return weight * chroma_factor(chroma)


def _channels(rgb):
    """``rgb`` as three floats in 0..255; ValueError otherwise."""
    if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
        raise ValueError(f"rgb must be a list or tuple of 3 numbers, got {rgb!r}")
    return tuple(
        adjust._number(value, name, 0.0, 255.0) for value, name in zip(rgb, "rgb")
    )


# --- per-image helpers (ImageMath, 32-bit float) ---------------------------

#: The 8-bit "this byte is 0" table: 1 where the input is 0, else 0.
_IS_ZERO = [1] + [0] * 255

#: The 8-bit "this byte is non-zero" table.
_NON_ZERO = [0] + [255] * 255


class HuePlanes:
    """Float planes of one RGB image: channels, max, chroma, hue, chroma factor.

    Public (issue #84): build it once from an ``"RGB"`` image, then
    call :meth:`weight` for each range -- the hue and chroma planes are
    shared, so several ranges cost one hue pass. Attributes are ``"F"``
    images the size of ``rgb``: ``r``, ``g``, ``b`` (the channels),
    ``high`` (max), ``chroma`` (max − min), ``hue`` (degrees, 0 for a
    grey, as :func:`rgb_hue`) and ``chroma_factor`` (as
    :func:`chroma_factor`). The input image is untouched.
    """

    def __init__(self, rgb):
        r8, g8, b8 = rgb.split()
        high8 = ImageChops.lighter(ImageChops.lighter(r8, g8), b8)
        low8 = ImageChops.darker(ImageChops.darker(r8, g8), b8)
        self.size = rgb.size
        self.r, self.g, self.b = (band.convert("F") for band in (r8, g8, b8))
        self.high = high8.convert("F")
        self.chroma = ImageChops.subtract(high8, low8).convert("F")
        # Which channel holds the max, with the rgb_hue tie order
        # (red first, then green, else blue), as exact 0/1 planes.
        red_max = ImageChops.difference(r8, high8).point(_IS_ZERO)
        green_max = ImageChops.subtract(
            ImageChops.difference(g8, high8).point(_IS_ZERO), red_max
        )
        m_r = red_max.convert("F")
        m_g = green_max.convert("F")
        hue = ImageMath.lambda_eval(
            lambda a: (
                a["mr"] * (60.0 * (a["g"] - a["b"]) / a["c"])
                + a["mg"] * (60.0 * (a["b"] - a["r"]) / a["c"] + 120.0)
                + (1.0 - a["mr"] - a["mg"])
                * (60.0 * (a["r"] - a["g"]) / a["c"] + 240.0)
            ),
            mr=m_r,
            mg=m_g,
            r=self.r,
            g=self.g,
            b=self.b,
            # A grey has C = 0 and every numerator 0: divide by 1 there.
            c=ImageMath.lambda_eval(lambda a: a["max"](a["c"], 1.0), c=self.chroma),
        )
        self.hue = ImageMath.lambda_eval(
            lambda a: a["h"] + (a["h"] < 0.0) * 360.0, h=hue
        )
        self.chroma_factor = ImageMath.lambda_eval(
            lambda a: a["min"](a["c"] / CHROMA_FULL, 1.0), c=self.chroma
        )

    def weight(self, center, width):
        """The "F" weight plane of one range (see :func:`pixel_weight`)."""
        def raised_cosine(a):
            diff = abs(a["h"] - center)
            distance = a["min"](diff, abs(360.0 - diff))
            s = a["min"](distance / width, 1.0)
            u = (s - 0.5) * math.pi
            u2 = u * u
            # sin(u) on [-pi/2, pi/2], odd Taylor terms through u^11.
            sin_u = u * (
                1.0
                - u2 / 6.0 * (
                    1.0
                    - u2 / 20.0 * (
                        1.0 - u2 / 42.0 * (1.0 - u2 / 72.0 * (1.0 - u2 / 110.0))
                    )
                )
            )
            # Exactly 0 from d >= width on (the polynomial leaves ~1e-8).
            inside = a["min"](a["max"]((width - distance) * 1.0e6, 0.0), 1.0)
            return a["max"](0.5 * (1.0 - sin_u), 0.0) * inside * a["f"]

        return ImageMath.lambda_eval(raised_cosine, h=self.hue, f=self.chroma_factor)


def _rgb(image):
    return image if image.mode == "RGB" else image.convert("RGB")


def weight_image(image, center_deg, width_deg=DEFAULT_WIDTH):
    """An "F" image: every pixel's :func:`pixel_weight` (0..1) for one range.

    ``"L"`` input is all grey, so every weight is 0. The input is
    untouched. Raises ValueError on a bad centre or width.
    """
    center = adjust._number(center_deg, "center_deg", -math.inf, math.inf) % 360.0
    width = adjust._number(width_deg, "width_deg", 10.0, 180.0)
    if image.mode == "L":
        return Image.new("F", image.size, 0.0)
    return HuePlanes(_rgb(image)).weight(center, width)


def _mask_from(total):
    """An "L" mask from a summed "F" weight plane: round(255 × min(1, w))."""
    scaled = ImageMath.lambda_eval(
        lambda a: a["min"](a["w"], 1.0) * 255.0 + 0.5, w=total
    )
    return scaled.convert("I").convert("L")


def weight_mask(image, params, ranges=None):
    """An "L" image (0..255) of the combined weight of ``ranges``.

    Each pixel is ``round(255 × min(1, Σ weight))`` over the named
    ranges -- by default the op's active ranges (the pixels a render
    with ``params`` may change; a 0 pixel never changes), or e.g. ``("red",)`` for the one
    range a panel is editing. With no ranges, or ``"L"`` input, the
    mask is all 0. The input is untouched; raises ValueError on bad
    params or an unknown range name.
    """
    p = validate(params)
    if ranges is None:
        names = [name for name in RANGES if _range_is_active(p, name)]
    else:
        if isinstance(ranges, str) or not isinstance(ranges, (list, tuple)):
            raise ValueError(f"{ID} ranges must be a list of range names, got {ranges!r}")
        names = list(ranges)
        for name in names:
            range_center(p, name)  # raises on an unknown name
    if image.mode == "L" or not names:
        return Image.new("L", image.size, 0)
    centers = [range_center(p, name) % 360.0 for name in names]
    # Per pixel, so strips of rows give the same bytes (issue #297).
    return apply_in_row_strips(_weight_mask_strip, _rgb(image), centers, p["width"])


def _weight_mask_strip(rgb, centers, width):
    """:func:`weight_mask`'s "L" mask of one RGB strip."""
    planes = HuePlanes(rgb)
    total = None
    for center in centers:
        plane = planes.weight(center, width)
        total = plane if total is None else ImageMath.lambda_eval(
            lambda a: a["t"] + a["w"], t=total, w=plane
        )
    return _mask_from(total)


def mask_preview(image, params, ranges=None):
    """A NEW RGB image showing :func:`weight_mask` as grey levels.

    White where a pixel is fully in the range(s), black where it is
    untouched. Display only (the panel's "Show affected area").
    """
    return weight_mask(image, params, ranges).convert("RGB")


# --- the render -------------------------------------------------------------


def apply_pil(image, params):
    """The selective colour change on a NEW image; the input is untouched.

    ``"L"`` input, and ``"RGB"`` input at identity, come back as an
    equal copy; other modes convert to ``"RGB"`` first, at identity too,
    so the output mode never depends on the settings. Raises ValueError
    on bad params, before any pixel work.
    """
    p = validate(params)
    names = [name for name in RANGES if _range_is_active(p, name)]
    if image.mode == "L":
        return image.copy()
    rgb = _rgb(image)
    if not names:
        # Identity: the same mode as an active render (RGBA comes back RGB).
        return rgb.copy() if rgb is image else rgb
    # Per pixel, so strips of rows give the same bytes with a fraction
    # of the memory (issue #297).
    return apply_in_row_strips(_selective, rgb, p, names)


def _accumulate(total, plane, factor):
    """``total + plane × factor`` as a new "F" plane (``total`` may be None)."""
    if total is None:
        return ImageMath.lambda_eval(lambda a: a["w"] * factor, w=plane)
    return ImageMath.lambda_eval(lambda a: a["t"] + a["w"] * factor, t=total, w=plane)


def _selective(rgb, p, names):
    """See the module docstring; pixels with total weight 0 stay byte-identical."""
    planes = HuePlanes(rgb)
    width = p["width"]
    cap = hue_shift_cap(width)
    total = shift = sat = light = None
    for name in names:
        plane = planes.weight(range_center(p, name) % 360.0, width)
        total = _accumulate(total, plane, 1.0)
        # The applied shift (module docstring): clamped so hues never cross.
        hue = max(-cap, min(cap, p[f"{name}_hue"]))
        if hue:
            shift = _accumulate(shift, plane, hue)
        if p[f"{name}_saturation"]:
            sat = _accumulate(sat, plane, p[f"{name}_saturation"])
        if p[f"{name}_lightness"]:
            light = _accumulate(light, plane, p[f"{name}_lightness"])

    channels = [planes.r, planes.g, planes.b]
    if shift is not None:
        # Hue rotation in HSV: V and C are kept, the hue moves by the
        # weighted shift. Sextants are offset positive for the modulo
        # (|shift| <= 8 x cap(180) degrees, far inside the 300-sextant offset).
        sextant = ImageMath.lambda_eval(
            lambda a: (a["h"] + a["d"]) / 60.0 + 300.0, h=planes.hue, d=shift
        )
        channels = [
            ImageMath.lambda_eval(
                lambda a: _hsv_channel(a, n), x=sextant, v=planes.high, c=planes.chroma
            )
            for n in (5.0, 3.0, 1.0)  # the branch-free HSV -> RGB offsets for R, G, B
        ]
    if sat is not None:
        # Colour scaled around the pixel's own Rec.601 brightness: max
        # and min are still V and V - C after the rotation, so the
        # no-clip ceiling uses them directly.
        luma = ImageMath.lambda_eval(
            lambda a: _LUMA[0] * a["r"] + _LUMA[1] * a["g"] + _LUMA[2] * a["b"],
            r=channels[0],
            g=channels[1],
            b=channels[2],
        )
        factor = ImageMath.lambda_eval(
            lambda a: a["min"](
                a["max"](1.0 + a["s"], 0.0),
                a["min"](
                    (255.0 - a["y"]) / a["max"](a["v"] - a["y"], _TINY),
                    a["y"] / a["max"](a["y"] - (a["v"] - a["c"]), _TINY),
                ),
            ),
            s=sat,
            y=luma,
            v=planes.high,
            c=planes.chroma,
        )
        channels = [
            ImageMath.lambda_eval(
                lambda a: a["y"] + a["k"] * (a["x"] - a["y"]), y=luma, k=factor, x=band
            )
            for band in channels
        ]
    if light is not None:
        lift = ImageMath.lambda_eval(
            lambda a: a["min"](a["max"](a["l"], -1.0), 1.0), l=light
        )
        channels = [
            ImageMath.lambda_eval(
                lambda a: a["x"]
                + a["max"](a["l"], 0.0) * (255.0 - a["x"])
                - a["max"](-a["l"], 0.0) * a["x"],
                x=band,
                l=lift,
            )
            for band in channels
        ]
    out = [
        # Rounded half up: value + 0.5 is >= 0 after the clamp, so the
        # F -> I truncation rounds.
        ImageMath.lambda_eval(
            lambda a: a["min"](a["max"](a["x"] + 0.5, 0.0), 255.0), x=band
        )
        .convert("I")
        .convert("L")
        for band in channels
    ]
    changed = Image.merge("RGB", out)
    # Exactly-zero total weight means "not selected": keep the input bytes.
    selected = _mask_from(
        ImageMath.lambda_eval(lambda a: a["w"] * 1.0e9, w=total)
    ).point(_NON_ZERO)
    return Image.composite(changed, rgb, selected)


#: Rec.601 brightness weights (the saturation change keeps this Y).
_LUMA = (0.299, 0.587, 0.114)

#: Guards the no-clip ceiling's divisions where a pixel is (nearly) grey.
_TINY = 1e-6


def _hsv_channel(a, n):
    """One channel rebuilt from V, C and the hue in sextants (unrounded)."""
    k = (a["x"] + n) % 6.0
    ramp = a["max"](a["min"](a["min"](k, 4.0 - k), 1.0), 0.0)
    return a["v"] - a["c"] * ramp
