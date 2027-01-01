"""Edit op ``invert``: in-house negative and slide conversion (issues #88, #92).

Turns a scanned colour negative into a positive inside Lumenosity (#88);
since issue #92 (PAR-34) it also converts a black-and-white negative and
maps a slide's tones without inverting it (see "Film kinds" below). This is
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

``Auto`` (:func:`suggest_params`) measures the frame inside its dark
border (:func:`picture_box`: the film holder's edge or the scanner lid's
shadow along the frame's edges) and writes those explicit numbers into
the recipe; nothing is analysed at render time (RES-03 §4.3, "no hidden
per-image auto-correction").

The recipe's source kind selects the starting values when no frame has
been measured: :func:`default_params`.

Film kinds (issue #92)
----------------------

``kind``
    Optional, one of :data:`KINDS` — the recipe's source kinds
    (``studio.recipe.SOURCE_KINDS``) other than ``"unknown"``. It is
    deliberately NOT declared in :data:`PARAMS` (``tests/test_ops.py``
    derives invalid cases from ``PARAMS``), as for ``neutral``'s
    ``points``: an absent ``kind`` means ``"negative-color"``, and an
    explicit ``"negative-color"`` normalises away, so a colour recipe
    validates, saves and hashes exactly as before and its output is
    byte-identical. ``VERSION`` therefore stays **1**: ``validate_op``
    rejects any other version, so a bump would stop saved recipes
    loading (issue #98's precedent).

``"negative-color"``
    The conversion above, unchanged.

``"negative-bw"``
    A black-and-white negative (RES-03 §5.1): one neutral density curve
    and no orange-mask handling. The scan is first made grey (Pillow's
    ``convert("L")``, Rec.601 weights), then steps 1–4 run once with the
    mean of each triple (``base_rgb``, ``density_min``,
    ``density_max``; the conversion tool keeps the three equal). An RGB
    input gives a neutral RGB output (R = G = B); an ``"L"`` input stays
    ``"L"``. Mixing the channels makes it a cross-channel op, so
    :func:`has_lut` is False and :func:`lut` raises: the render engine
    runs it on its own, and a 16/48-bit render falls back to 8-bit and
    says so, as for every op without a LUT.

``"positive"``
    A slide (RES-03 §6): nothing is inverted, and the mapping from
    density to output falls monotonically. Per channel, with ``T`` as in
    step 1: ``n = clamp((T − 10^−density_max) / (10^−density_min −
    10^−density_max), 0, 1)`` and output ``255 × n ^ (1 / gamma)``.
    ``density_min`` (the thinnest film) is shown as WHITE and
    ``density_max`` (the densest) as BLACK: a black/white point per
    channel in transmittance. The slide starting values
    (:func:`default_params`) leave the scan exactly as it is; ``Auto``
    measures the same percentiles as for a negative, so it stretches
    each channel between the slide's clearest and densest film.

Bad parameters raise ``ValueError`` naming ``invert.<param>``.

Issue: https://github.com/NRC2021/densilume/issues/88
Issue: https://github.com/NRC2021/densilume/issues/92
"""

import math

from PIL import Image, ImageChops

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

#: The film kinds the conversion handles (issue #92): the recipe's
#: source kinds (``studio.recipe.SOURCE_KINDS``) other than "unknown".
#: Not imported from ``studio.recipe``, which imports this package.
KINDS = ("negative-color", "negative-bw", "positive")

#: The kind an op without a ``kind`` param converts as (issue #88's).
DEFAULT_KIND = "negative-color"

#: The optional param naming the kind; absent means :data:`DEFAULT_KIND`.
KIND_PARAM = "kind"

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

# How ``Auto`` finds the dark border a frame box takes in along its edges:
# the film holder's edge or the scanner lid's shadow (:func:`picture_box`).
# The holder is opaque, so without this it counts as the densest film: on
# River's real V550 negatives it was 5.5–6.7% of each frame, against the
# 0.5% clip, and turned the picture nearly black (PR #155).

#: The picture's own densest film, the reference a border is compared
#: with: this percentile of the least dense channel in the frame's middle.
BORDER_REFERENCE_PCT = 0.5

#: The frame's middle used for that reference: this share of each side.
#: A border wider than about half the rest (a tenth of the side) reaches
#: into it and is not recognised.
BORDER_MIDDLE_FRACTION = 0.8

#: A pixel is border-dark when even its least dense channel is at least
#: this much denser than the reference.
BORDER_EXTRA_DENSITY = 0.3

#: An edge row or column is border when at least this share of its
#: pixels is border-dark.
BORDER_LINE_FRACTION = 0.5

#: Past a border, a further share of the frame's short side, in percent:
#: the holder's edge is soft, and the film's own edge carries dense marks
#: just inside it.
BORDER_MARGIN_PCT = 2.0

#: Frames with a side shorter than this, in pixels, are measured whole.
_BORDER_MIN_SIDE = 16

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
    "negative-bw": {
        "base_rgb": [255.0, 255.0, 255.0],
        "density_min": [0.0, 0.0, 0.0],
        "density_max": [1.5, 1.5, 1.5],
        "gamma": 1.0,
        "kind": "negative-bw",
    },
    # A slide as scanned: white at the base, black at the deepest density
    # the op allows, so every 8-bit value maps to itself (issue #92).
    "positive": {
        "base_rgb": [255.0, 255.0, 255.0],
        "density_min": [0.0, 0.0, 0.0],
        "density_max": [4.0, 4.0, 4.0],
        "gamma": 1.0,
        "kind": "positive",
    },
}


def _check_kind(kind):
    """``kind`` when it is one of :data:`KINDS`; ValueError naming ``invert.kind``."""
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError(
            f"{ID}.{KIND_PARAM} must be one of {', '.join(KINDS)}; got {kind!r}"
        )
    return kind


def kind_of(params):
    """The film kind normalised ``params`` convert as (:data:`DEFAULT_KIND` if absent)."""
    return params.get(KIND_PARAM, DEFAULT_KIND)


def validate(params):
    """Normalised params; raises ValueError naming the bad parameter.

    A present ``kind`` other than :data:`DEFAULT_KIND` is kept; an absent
    or default one is left out, so a colour op normalises exactly as
    before issue #92.
    """
    if not isinstance(params, dict):
        raise ValueError(f"{ID} params must be a dict, got {params!r}")
    rest = {key: value for key, value in params.items() if key != KIND_PARAM}
    p = check_params(ID, rest, PARAMS)
    for channel, (low, high) in enumerate(zip(p["density_min"], p["density_max"])):
        if high - low < MIN_RANGE - _RANGE_TOLERANCE:
            raise ValueError(
                f"{ID}.density_max must exceed {ID}.density_min by at least "
                f"{MIN_RANGE} (channel {'RGB'[channel]}: {low} .. {high})"
            )
    if KIND_PARAM in params:
        kind = _check_kind(params[KIND_PARAM])
        if kind != DEFAULT_KIND:
            p[KIND_PARAM] = kind
    return p


def is_identity(params):
    """Never: a conversion always changes the image."""
    validate(params)
    return False


def default_params(source_kind):
    """The starting params for a film kind (one of :data:`KINDS`).

    ``"unknown"`` and anything else raise ValueError: the caller picks
    the kind (the conversion tool falls back to a colour negative).
    """
    if source_kind not in _DEFAULTS_BY_KIND:
        raise ValueError(f"{ID}: no conversion defaults for source kind {source_kind!r}")
    return validate(_DEFAULTS_BY_KIND[source_kind])


def _channel_table(base, low, high, gamma):
    """One channel's float table, 256 entries in 0..255 (a negative)."""
    span = high - low
    exponent = 1.0 / gamma
    table = []
    for value in range(256):
        transmittance = min(1.0, max(_T_FLOOR, max(value, 0.5) / base))
        density = -math.log10(transmittance)
        normalised = min(1.0, max(0.0, (density - low) / span))
        table.append(255.0 * normalised ** exponent)
    return table


def _positive_table(base, low, high, gamma):
    """One channel's float table for a slide (issue #92): nothing inverted.

    ``density_min`` (``low``) is shown as white and ``density_max``
    (``high``) as black, by transmittance, so the table never falls.
    """
    t_white = 10.0 ** -low
    t_black = 10.0 ** -high
    span = t_white - t_black
    exponent = 1.0 / gamma
    table = []
    for value in range(256):
        transmittance = min(1.0, max(_T_FLOOR, max(value, 0.5) / base))
        normalised = min(1.0, max(0.0, (transmittance - t_black) / span))
        table.append(255.0 * normalised ** exponent)
    return table


def _rounded(table):
    return [min(255, max(0, int(round(value)))) for value in table]


def has_lut(params):
    """True when ``params`` render as per-channel 1-D tables (:func:`lut`).

    False for a black-and-white negative, which mixes the channels to
    grey first (issue #92); the render engine then runs the op on its
    own instead of fusing it into a LUT run.
    """
    return kind_of(validate(params)) != "negative-bw"


def lut(params):
    """Per-channel float LUTs ``[r, g, b]``, 256 entries each, in 0..255.

    Unrounded, for LUT fusion (PAR-02); rounding each entry gives the
    integer table :func:`apply_pil` uses. A black-and-white negative has
    none (:func:`has_lut`): this raises ValueError for it.
    """
    p = validate(params)
    kind = kind_of(p)
    if kind == "negative-bw":
        raise ValueError(
            f"{ID}: a black-and-white negative is made grey before its density "
            "curve, so it has no per-channel table"
        )
    table = _positive_table if kind == "positive" else _channel_table
    return [
        table(p["base_rgb"][c], p["density_min"][c], p["density_max"][c], p["gamma"])
        for c in range(3)
    ]


def _apply_bw(image, p):
    """The black-and-white conversion (issue #92) on a NEW image."""
    base, low, high = (
        sum(p[key]) / 3.0 for key in ("base_rgb", "density_min", "density_max")
    )
    table = _rounded(_channel_table(base, low, high, p["gamma"]))
    if image.mode == "L":
        return image.point(table)
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    grey = rgb.convert("L").point(table)
    return Image.merge("RGB", (grey, grey, grey))


def apply_pil(image, params):
    """The conversion on a NEW image; the input is never touched.

    Non-RGB modes other than ``"L"`` convert to RGB first. A single-band
    ``"L"`` image is converted only when all three channel tables agree
    (the render engine's L-mode rule, as for curves); otherwise this
    raises ValueError rather than silently using one channel. A
    black-and-white negative (issue #92) uses one curve on the grey of
    the scan: an ``"L"`` image stays ``"L"``, any other gives neutral RGB.
    """
    p = validate(params)
    if kind_of(p) == "negative-bw":
        return _apply_bw(image, p)
    tables = [_rounded(channel) for channel in lut(p)]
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


def _least_dense_view(rgb):
    """An ``L`` view of ``rgb``: 255 × each pixel's largest transmittance.

    Each channel is divided by its own clearest film (the
    ``100 − BORDER_REFERENCE_PCT`` percentile), so the orange mask's
    channels compare fairly, and each pixel keeps its least dense
    channel: it is dense in this view only when every channel is, as the
    opaque holder is. Values are clamped at 255.
    """
    bands = [rgb] if rgb.mode == "L" else list(rgb.split())
    view = None
    for band in bands:
        clearest = max(
            1, _percentile(band.histogram(), 1.0 - BORDER_REFERENCE_PCT / 100.0)
        )
        scale = 255.0 / clearest
        scaled = band.point([min(255, int(round(value * scale))) for value in range(256)])
        view = scaled if view is None else ImageChops.lighter(view, scaled)
    return view


def picture_box(image):
    """The part of ``image`` that ``Auto`` measures: ``(left, top, right, bottom)``.

    A frame box usually takes in a dark border along its edges: the film
    holder's edge or the scanner lid's shadow. It is opaque, so it would
    count as the densest film and turn the picture nearly black (River's
    real V550 negatives, PR #155). From each edge inward, rows and columns
    are skipped while at least :data:`BORDER_LINE_FRACTION` of their
    pixels are border-dark: every channel at least
    :data:`BORDER_EXTRA_DENSITY` denser than the picture's own densest
    film (the :data:`BORDER_REFERENCE_PCT` percentile of the frame's
    middle :data:`BORDER_MIDDLE_FRACTION`). Past a border, a further
    :data:`BORDER_MARGIN_PCT` of the short side is skipped.

    A frame without such a border comes back whole, so ``Auto`` measures
    it exactly as before. Content along an edge counts as border only when
    it is far denser than anything in the picture's middle, so highlights
    the middle also has are kept. ``image`` (any mode) is not modified.
    """
    rgb = image if image.mode in ("L", "RGB") else image.convert("RGB")
    width, height = rgb.size
    whole = (0, 0, width, height)
    if min(width, height) < _BORDER_MIN_SIDE:
        return whole
    view = _least_dense_view(rgb)
    inset_x = int(width * (1.0 - BORDER_MIDDLE_FRACTION) / 2.0)
    inset_y = int(height * (1.0 - BORDER_MIDDLE_FRACTION) / 2.0)
    middle = view.crop((inset_x, inset_y, width - inset_x, height - inset_y))
    reference = _percentile(middle.histogram(), BORDER_REFERENCE_PCT / 100.0)
    dark_level = reference * 10.0 ** (-BORDER_EXTRA_DENSITY)
    if dark_level < 1.0:
        return whole  # an 8-bit frame holds nothing that much denser
    mask = view.point([255 if value <= dark_level else 0 for value in range(256)])
    # Each row's and each column's share of border-dark pixels, 0..255.
    rows = list(mask.resize((1, height), Image.BOX).tobytes())
    columns = list(mask.resize((width, 1), Image.BOX).tobytes())
    needed = BORDER_LINE_FRACTION * 255.0
    margin = int(round(min(width, height) * BORDER_MARGIN_PCT / 100.0))

    def skipped(shares):
        count = 0
        for share in shares:
            if share < needed:
                break
            count += 1
        return count + margin if count else 0

    left, right = skipped(columns), skipped(columns[::-1])
    top, bottom = skipped(rows), skipped(rows[::-1])
    if left + right >= width or top + bottom >= height:
        return whole
    return (left, top, width - right, height - bottom)


def suggest_params(image, clip_pct=DEFAULT_CLIP_PCT, gamma=1.0, kind=DEFAULT_KIND):
    """Explicit params measured from ``image`` (the ``Auto`` button, P3).

    The frame is measured inside its dark border (:func:`picture_box`).
    Per channel: the film base is the ``100 − clip_pct`` percentile (the
    clearest film in the picture); ``density_min`` is 0, so the clearest
    film shows as black; ``density_max`` is the density of the
    ``clip_pct`` percentile (the densest film), so it shows as white.
    Measuring each channel separately removes the orange mask's cast.
    Densities are rounded to 2 places, the precision the panel's spin
    boxes show, so a spin box's own update (focus-out, Enter) never
    rewrites a measured value (PR #155 review).

    ``kind`` (issue #92, one of :data:`KINDS`) is written into the
    result when it is not the default. A black-and-white negative is
    measured on the grey of the scan, so its three values agree. A slide
    is measured exactly like a colour negative: its clearest film is
    shown as white and its densest as black (``"positive"`` maps the
    same numbers the other way round).

    Returns ``base_rgb``, ``density_min``, ``density_max``, ``gamma``,
    the informational ``auto_clip_pct`` and, for a non-default kind,
    ``kind``. Raises ValueError on a non-image, an empty image, a clip
    percentage outside 0..10, or a kind not in :data:`KINDS`.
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
    _check_kind(kind)
    rgb = image if image.mode in ("L", "RGB") else image.convert("RGB")
    if kind == "negative-bw" and rgb.mode != "L":
        rgb = rgb.convert("L")
    box = picture_box(rgb)
    if box != (0, 0, rgb.width, rgb.height):
        rgb = rgb.crop(box)
    # One histogram() call for the picture: 768 bins for RGB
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
            KIND_PARAM: kind,
        }
    )
