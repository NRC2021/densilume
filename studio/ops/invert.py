"""Edit op ``invert``: in-house colour-negative conversion (issue #88, PAR-30).

Turns a scanned colour negative into a positive inside Densilume. This is
an **in-house conversion**: a per-channel density-domain inversion built
from the photographic definition of density. It uses no film
manufacturer's data and makes no claim to match any film stock or any
external converter.

Method
------

The method is the density pipeline of RES-03
(``research/negative_inversion_architecture.md``) §2.1 and §4.2, stages
S2–S3 plus a per-channel range normalisation. Photographic density is
``D = log10(opacity) = −log10(transmittance)`` (Kodak, *Basic
Photographic Sensitometry Workbook*, H-740, cited in RES-03 §2.1). For
each channel ``c`` and 8-bit scanner value ``I``:

1. transmittance relative to the film base (the orange mask):
   ``T = clamp(max(I, 0.5) / base_c, 1e-6, 1)``;
2. density above the base: ``d = −log10(T)`` (0 at the base, larger for
   denser film);
3. range normalisation: ``n = clamp((d − density_min_c) /
   (density_max_c − density_min_c), 0, 1)``. ``density_min`` is the
   density shown as black (the thinnest film: the scene's shadows) and
   ``density_max`` the density shown as white (the densest film: the
   scene's highlights). Normalising each channel separately removes the
   orange mask's colour cast;
4. output: ``255 × n ^ (1 / gamma)``.

Every step depends on one channel's own value, so the op is per-channel
1-D: :func:`lut` returns three 256-entry float tables and the op fuses
into a LUT run with levels and curves (PAR-02). It does not model the
characteristic curve or the dye cross-talk of RES-03 §2.3/§4.2 S4–S5;
those are later issues, and RES-03 §2.4 explains why this simple
per-channel inversion is a starting point rather than a calibrated
profile.

Parameters
----------

``base_rgb``
    ``number3``, 1..255 — the film base's scanner value per channel
    (an unexposed area such as the rebate). Default 255 each.
``density_min``, ``density_max``
    ``number3``, density above the base shown as black and as white.
    ``density_max_c`` must exceed ``density_min_c`` by at least
    :data:`MIN_RANGE`.
``gamma``
    ``number``, 0.2..5, the output gamma (1 = linear in density).
``auto_clip_pct``
    ``number``, 0..10, informational: the clip percentage the ``Auto``
    measurement used (decision P3). It never changes a pixel.

``Auto`` (:func:`suggest_params`) measures the frame and writes those
explicit numbers into the recipe; nothing is analysed at render time
(RES-03 §4.3, "no hidden per-image auto-correction").

The recipe's source kind selects the starting values when no frame has
been measured: :func:`default_params` (``negative-color`` only).

Bad parameters raise ``ValueError`` naming ``invert.<param>``.

Issue: https://github.com/NRC2021/densilume/issues/88
"""

import math

from PIL import Image

from ._schema import Param, check_params

ID = "invert"
VERSION = 1
LABEL = "negative conversion"

PARAMS = (
    Param("base_rgb", "number3", 1.0, 255.0, [255.0, 255.0, 255.0]),
    Param("density_min", "number3", 0.0, 3.0, [0.0, 0.0, 0.0]),
    Param("density_max", "number3", 0.05, 4.0, [1.5, 1.5, 1.5]),
    Param("gamma", "number", 0.2, 5.0, 1.0),
    Param("auto_clip_pct", "number", 0.0, 10.0, 0.0),
)

#: The smallest allowed ``density_max − density_min`` per channel.
MIN_RANGE = 0.05

#: Float slack for the :data:`MIN_RANGE` check: ``0.06 − 0.01`` is
#: ``0.0499…`` in binary floating point, so white set exactly
#: ``MIN_RANGE`` above black (the panel's clamp, or a sidecar) must
#: still pass (PR #155 review).
_RANGE_TOLERANCE = 1e-9

#: Transmittance floor, so ``log10`` never sees 0.
_T_FLOOR = 1e-6

#: The clip percentage :func:`suggest_params` uses when none is given.
DEFAULT_CLIP_PCT = 0.5

#: Starting values by recipe source kind, used before a frame has been
#: measured. A generic starting point, NOT film data: ``Auto`` measures
#: the actual frame.
_DEFAULTS_BY_KIND = {
    "negative-color": {
        "base_rgb": [255.0, 255.0, 255.0],
        "density_min": [0.0, 0.0, 0.0],
        "density_max": [1.5, 1.5, 1.5],
        "gamma": 1.0,
    },
}


def validate(params):
    """Normalised params; raises ValueError naming the bad parameter."""
    p = check_params(ID, params, PARAMS)
    for channel, (low, high) in enumerate(zip(p["density_min"], p["density_max"])):
        if high - low < MIN_RANGE - _RANGE_TOLERANCE:
            raise ValueError(
                f"{ID}.density_max must exceed {ID}.density_min by at least "
                f"{MIN_RANGE} (channel {'RGB'[channel]}: {low} .. {high})"
            )
    return p


def is_identity(params):
    """Never: a conversion always changes the image."""
    validate(params)
    return False


def default_params(source_kind):
    """The starting params for a recipe source kind.

    Only ``"negative-color"`` has defaults; any other kind raises
    ValueError (the op is not a sensible default for it).
    """
    if source_kind not in _DEFAULTS_BY_KIND:
        raise ValueError(f"{ID}: no conversion defaults for source kind {source_kind!r}")
    return validate(_DEFAULTS_BY_KIND[source_kind])


def _channel_table(base, low, high, gamma):
    """One channel's float table, 256 entries in 0..255."""
    span = high - low
    exponent = 1.0 / gamma
    table = []
    for value in range(256):
        transmittance = min(1.0, max(_T_FLOOR, max(value, 0.5) / base))
        density = -math.log10(transmittance)
        normalised = min(1.0, max(0.0, (density - low) / span))
        table.append(255.0 * normalised ** exponent)
    return table


def lut(params):
    """Per-channel float LUTs ``[r, g, b]``, 256 entries each, in 0..255.

    Unrounded, for LUT fusion (PAR-02); rounding each entry gives the
    integer table :func:`apply_pil` uses.
    """
    p = validate(params)
    return [
        _channel_table(
            p["base_rgb"][c], p["density_min"][c], p["density_max"][c], p["gamma"]
        )
        for c in range(3)
    ]


def apply_pil(image, params):
    """The conversion on a NEW image; the input is never touched.

    Non-RGB modes other than ``"L"`` convert to RGB first. A single-band
    ``"L"`` image is converted only when all three channel tables agree
    (the render engine's L-mode rule, as for curves); otherwise this
    raises ValueError rather than silently using one channel.
    """
    tables = [
        [min(255, max(0, int(round(value)))) for value in channel]
        for channel in lut(params)
    ]
    if image.mode == "L":
        if not (tables[0] == tables[1] == tables[2]):
            raise ValueError(
                f"{ID}: per-channel conversion needs an RGB image; "
                "a single-band image needs the same values on every channel"
            )
        return image.point(tables[0])
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    return rgb.point(tables[0] + tables[1] + tables[2])


def _percentile(histogram, fraction):
    """The 8-bit value where the cumulative count reaches ``fraction``.

    Only values that occur count: ``fraction`` 0 gives the darkest value
    present and 1 the brightest present (never a value with no pixels).
    """
    total = sum(histogram)
    target = fraction * total
    running = 0
    for value, count in enumerate(histogram):
        running += count
        if count and running >= target:
            return value
    return 255


def suggest_params(image, clip_pct=DEFAULT_CLIP_PCT, gamma=1.0):
    """Explicit params measured from ``image`` (the ``Auto`` button, P3).

    Per channel: the film base is the ``100 − clip_pct`` percentile (the
    clearest film in the frame); ``density_min`` is 0, so the clearest
    film shows as black; ``density_max`` is the density of the
    ``clip_pct`` percentile (the densest film), so it shows as white.
    Measuring each channel separately removes the orange mask's cast.
    Densities are rounded to 2 places, the precision the panel's spin
    boxes show, so a spin box's own update (focus-out, Enter) never
    rewrites a measured value (PR #155 review).

    Returns ``base_rgb``, ``density_min``, ``density_max``, ``gamma`` and
    the informational ``auto_clip_pct``. Raises ValueError on a non-image,
    an empty image, or a clip percentage outside 0..10.
    """
    if not isinstance(image, Image.Image):
        raise ValueError(f"suggest_params needs a PIL image, got {image!r}")
    if isinstance(clip_pct, bool) or not isinstance(clip_pct, (int, float)):
        raise ValueError(f"clip_pct must be a number, got {clip_pct!r}")
    clip = float(clip_pct)
    if not math.isfinite(clip) or clip < 0.0 or clip > 10.0:
        raise ValueError(f"clip_pct must be between 0 and 10, got {clip_pct!r}")
    if image.width == 0 or image.height == 0:
        raise ValueError("suggest_params needs a non-empty image")
    rgb = image if image.mode in ("L", "RGB") else image.convert("RGB")
    # One histogram() call for the whole image: 768 bins for RGB
    # (R, G, B concatenated), 256 for L; sliced per channel below
    # (PR #155 review) instead of one call per band.
    counts = rgb.histogram()
    bands = [counts[:256]] * 3 if rgb.mode == "L" else [
        counts[channel * 256:(channel + 1) * 256] for channel in range(3)
    ]
    base, low, high = [], [], []
    for histogram in bands:
        clearest = max(1, _percentile(histogram, 1.0 - clip / 100.0))
        densest = max(0.5, _percentile(histogram, clip / 100.0))
        density = -math.log10(min(1.0, densest / clearest))
        base.append(float(clearest))
        low.append(0.0)
        high.append(round(max(MIN_RANGE, density), 2))
    return validate(
        {
            "base_rgb": base,
            "density_min": low,
            "density_max": high,
            "gamma": gamma,
            "auto_clip_pct": round(clip, 2),
        }
    )
