"""Densitometer measurements: point samples and colour readouts (issue #81, PAR-14).

Pure stdlib + PIL (``PIL.ImageStat``, ``PIL.ImageCms``): no GTK, no
numpy. Every function raises ValueError on a bad parameter and never
touches its input image.

Sampling
--------
A point is sampled with an averaging *radius* of 1, 3 or 5 px (the
issue's wording). The radius is the SIDE of a square box centred on the
point's pixel: radius 1 is that one pixel, 3 a 3x3 box, 5 a 5x5 box.
At an image edge the box is clamped (cropped) to the image, so it holds
fewer pixels there; it is never padded. The result is the plain
arithmetic mean of each channel, as unrounded floats in 0..255.

A pixel coordinate is continuous: the pixel with index ``i`` covers
``[i, i + 1)``. A normalised coordinate is a fraction of the image's
width or height (0 = the left/top edge, 1 = the right/bottom edge), so
the same normalised point lands on the same part of the photo at any
resolution. ``pixel_of`` maps it back to a pixel index.

Units
-----
- ``rgb``: R, G, B in 0..255;
- ``percent``: R, G, B as % of 255;
- ``hsl``: hue in degrees (0..360), saturation and lightness in % —
  ``colorsys`` HLS on the 0..1 values;
- ``lab``: CIE L*a*b* for the value read as **sRGB**, relative to the
  **D50** illuminant (:data:`LAB_ILLUMINANT`, the ICC profile
  connection space). The sRGB colorants (already adapted to D50) and
  the LAB white point are read from ``PIL.ImageCms``'s built-in sRGB
  and LAB profiles; the sRGB tone curve is the IEC 61966-2-1 one those
  profiles use. This is the same matrix-shaper transform LittleCMS
  applies, computed in floats: ``ImageCms.applyTransform`` itself only
  delivers 8-bit LAB, whose rounding alone can exceed 0.5 ΔE;
- ``density``: ``−log10(v / 255)`` per channel. An 8-bit value cannot
  measure more density than one level above black, so ``v`` below 1
  (including 0) reports :data:`DENSITY_MAX` = ``log10(255)`` ≈ 2.41 and
  the formatted text marks it ``≥2.41``. Never inf or NaN.

Issue: https://github.com/NRC2021/densilume/issues/81

Run from the repo root:

    python3 -m unittest tests.test_measure -v
"""

import colorsys
import functools
import math

from PIL import Image, ImageCms, ImageStat

#: The averaging radii: the side of the square box, in px.
RADII = (1, 3, 5)

#: The radius new points and the cursor readout use by default.
DEFAULT_RADIUS = 3

#: The largest density an 8-bit value can report: ``−log10(1/255)``.
DENSITY_MAX = math.log10(255.0)

#: The reference white for LAB readings.
LAB_ILLUMINANT = "D50"

#: The units a reading can be shown in, in display order.
UNITS = ("rgb", "percent", "hsl", "lab", "density")

#: How the UI names each unit (quoted verbatim in docs/USER_MANUAL.md).
UNIT_LABELS = {
    "rgb": "RGB 0–255",
    "percent": "RGB %",
    "hsl": "HSL",
    "lab": "LAB (D50)",
    "density": "Density",
}

#: The sRGB tone curve (IEC 61966-2-1), the one ImageCms's built-in
#: sRGB profile carries.
_SRGB_THRESHOLD = 0.04045
_SRGB_LINEAR_SLOPE = 12.92
_SRGB_GAMMA = 2.4

#: CIE LAB's f(t) break point, (6/29)^3.
_LAB_EPSILON = (6.0 / 29.0) ** 3


def _number(value, name):
    """``value`` as a finite float; bools and non-numbers raise."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return number


def check_radius(radius):
    """``radius`` as an int in :data:`RADII`; raises ValueError."""
    if isinstance(radius, bool) or not isinstance(radius, (int, float)):
        raise ValueError(f"radius must be one of {RADII}, got {radius!r}")
    if not math.isfinite(radius) or radius != int(radius) or int(radius) not in RADII:
        raise ValueError(f"radius must be one of {RADII}, got {radius!r}")
    return int(radius)


def _check_size(size):
    if (
        not isinstance(size, (list, tuple))
        or len(size) != 2
        or any(
            isinstance(value, bool) or not isinstance(value, int) or value < 1
            for value in size
        )
    ):
        raise ValueError(f"size must be a pair of positive ints, got {size!r}")
    return int(size[0]), int(size[1])


def _check_image(image):
    if not isinstance(image, Image.Image):
        raise ValueError(f"a PIL image is needed, got {image!r}")
    if image.width < 1 or image.height < 1:
        raise ValueError(f"the image is empty: {image.size!r}")
    return image


def _check_rgb(rgb):
    """``rgb`` as a tuple of three floats in 0..255; raises ValueError."""
    if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
        raise ValueError(f"rgb must be three numbers, got {rgb!r}")
    values = tuple(_number(value, "rgb") for value in rgb)
    for value in values:
        if not 0.0 <= value <= 255.0:
            raise ValueError(f"rgb values must be in 0..255, got {rgb!r}")
    return values


# --- coordinates ----------------------------------------------------------


def normalise_point(x, y, size):
    """Pixel coordinates -> ``(u, v)`` fractions of ``size``, clamped to 0..1.

    ``x``/``y`` are continuous pixel coordinates (the canvas's preview
    px); ``size`` is the image's ``(width, height)``.
    """
    width, height = _check_size(size)
    u = _number(x, "x") / width
    v = _number(y, "y") / height
    return min(1.0, max(0.0, u)), min(1.0, max(0.0, v))


def pixel_of(u, v, size):
    """The ``(column, row)`` pixel a normalised point falls in.

    ``u`` and ``v`` must be in 0..1; 1 maps to the last pixel. A tiny
    epsilon keeps ``k / width`` on pixel ``k`` despite float rounding.
    """
    width, height = _check_size(size)
    u = _number(u, "u")
    v = _number(v, "v")
    if not (0.0 <= u <= 1.0 and 0.0 <= v <= 1.0):
        raise ValueError(f"normalised point must be in 0..1, got ({u!r}, {v!r})")
    column = min(width - 1, int(math.floor(u * width + 1e-9)))
    row = min(height - 1, int(math.floor(v * height + 1e-9)))
    return column, row


# --- sampling -------------------------------------------------------------


def sample(image, x, y, radius=1):
    """Mean ``(r, g, b)`` floats of the ``radius`` box at pixel ``(x, y)``.

    ``x``/``y`` are pixel coordinates (floats are floored: pixel ``i``
    covers ``[i, i + 1)``) and must lie inside the image. The box is
    ``radius`` px square, centred on that pixel and clamped to the image
    edges. A grey ("L") image reads the same value on all three
    channels; an alpha channel is ignored. The input is never modified.
    """
    image = _check_image(image)
    radius = check_radius(radius)
    fx = _number(x, "x")
    fy = _number(y, "y")
    width, height = image.size
    if not (0.0 <= fx < width and 0.0 <= fy < height):
        raise ValueError(
            f"point ({x!r}, {y!r}) is outside the {width}x{height} image"
        )
    column = int(math.floor(fx))
    row = int(math.floor(fy))
    half = radius // 2
    box = (
        max(0, column - half),
        max(0, row - half),
        min(width, column + half + 1),
        min(height, row + half + 1),
    )
    region = image.crop(box)
    if region.mode != "RGB":
        region = region.convert("RGB")
    return tuple(float(value) for value in ImageStat.Stat(region).mean[:3])


def sample_normalised(image, u, v, radius=1):
    """:func:`sample` at the normalised point ``(u, v)`` (see :func:`pixel_of`)."""
    image = _check_image(image)
    column, row = pixel_of(u, v, image.size)
    return sample(image, column, row, radius)


# --- units ----------------------------------------------------------------


def to_percent(rgb):
    """``(r, g, b)`` as percentages of 255."""
    return tuple(value / 255.0 * 100.0 for value in _check_rgb(rgb))


def to_hsl(rgb):
    """``(hue°, saturation %, lightness %)``; hue is 0 for a grey."""
    r, g, b = (value / 255.0 for value in _check_rgb(rgb))
    hue, lightness, saturation = colorsys.rgb_to_hls(r, g, b)
    return hue * 360.0, saturation * 100.0, lightness * 100.0


def density(value):
    """``−log10(value / 255)``, capped at :data:`DENSITY_MAX` below 1."""
    value = _number(value, "value")
    if not 0.0 <= value <= 255.0:
        raise ValueError(f"value must be in 0..255, got {value!r}")
    return -math.log10(max(value, 1.0) / 255.0) + 0.0  # + 0.0: never -0.0


def to_density(rgb):
    """Per-channel density ``(dr, dg, db)`` (see :func:`density`)."""
    return tuple(density(value) for value in _check_rgb(rgb))


@functools.lru_cache(maxsize=1)
def _lab_constants():
    """``(rows of the sRGB->XYZ(D50) matrix, D50 white)`` from ImageCms.

    The colorants of ImageCms's built-in sRGB profile are its primaries
    already chromatically adapted to D50; the white point is the one
    ImageCms's built-in LAB profile declares.
    """
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).profile
    lab = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).profile
    columns = [
        srgb.red_colorant[0],
        srgb.green_colorant[0],
        srgb.blue_colorant[0],
    ]
    rows = tuple(
        tuple(float(column[axis]) for column in columns) for axis in range(3)
    )
    white = tuple(float(value) for value in lab.media_white_point[0])
    return rows, white


def lab_white_point():
    """The XYZ white point LAB readings are relative to (D50)."""
    return _lab_constants()[1]


def _linear(value):
    """One sRGB channel (0..255) to linear light (0..1)."""
    c = value / 255.0
    if c <= _SRGB_THRESHOLD:
        return c / _SRGB_LINEAR_SLOPE
    return ((c + 0.055) / 1.055) ** _SRGB_GAMMA


def _lab_f(t):
    if t > _LAB_EPSILON:
        return t ** (1.0 / 3.0)
    return t / (3.0 * (6.0 / 29.0) ** 2) + 4.0 / 29.0


def to_lab(rgb):
    """``(L*, a*, b*)`` of ``rgb`` read as sRGB, relative to D50."""
    linear = [_linear(value) for value in _check_rgb(rgb)]
    rows, white = _lab_constants()
    xyz = [sum(weight * channel for weight, channel in zip(row, linear)) for row in rows]
    fx, fy, fz = (_lab_f(value / ref) for value, ref in zip(xyz, white))
    # + 0.0 turns a -0.0 (a neutral grey) into 0.0 for display.
    return 116.0 * fy - 16.0, 500.0 * (fx - fy) + 0.0, 200.0 * (fy - fz) + 0.0


def convert(rgb, units):
    """The three values of ``rgb`` in ``units`` (one of :data:`UNITS`)."""
    if units == "rgb":
        return _check_rgb(rgb)
    if units == "percent":
        return to_percent(rgb)
    if units == "hsl":
        return to_hsl(rgb)
    if units == "lab":
        return to_lab(rgb)
    if units == "density":
        return to_density(rgb)
    raise ValueError(f"units must be one of {', '.join(UNITS)}; got {units!r}")


def _fixed(value, digits):
    text = f"{value:.{digits}f}"
    # "-0.0" reads as a sign error; a rounded zero is just zero.
    return text[1:] if text.startswith("-") and float(text) == 0.0 else text


def format_reading(rgb, units):
    """One reading as display text, e.g. ``"R 128 G 64 B 32"``.

    Formats: ``R 128 G 64 B 32`` (rgb), ``R 50.2% G 25.1% B 12.5%``
    (percent), ``H 20° S 60% L 31%`` (hsl), ``L 53.6 a 0.0 b 0.0`` (lab)
    and ``DR 0.30 DG 0.60 DB 0.90`` (density).

    RGB shows whole numbers for a single pixel and one decimal for an
    average; densities below one level show ``≥2.41``.
    """
    values = convert(rgb, units)
    if units == "rgb":
        digits = 0 if all(value == int(value) for value in values) else 1
        return "R {} G {} B {}".format(*(_fixed(value, digits) for value in values))
    if units == "percent":
        return "R {}% G {}% B {}%".format(*(_fixed(value, 1) for value in values))
    if units == "hsl":
        hue, saturation, lightness = values
        return f"H {_fixed(hue, 0)}° S {_fixed(saturation, 0)}% L {_fixed(lightness, 0)}%"
    if units == "lab":
        return "L {} a {} b {}".format(*(_fixed(value, 1) for value in values))
    texts = []
    for raw, value in zip(_check_rgb(rgb), values):
        texts.append(f"≥{value:.2f}" if raw < 1.0 else _fixed(value, 2))
    return "DR {} DG {} DB {}".format(*texts)
