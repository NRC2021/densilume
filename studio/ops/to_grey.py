"""Edit op ``to_grey``: colour to grey, a selective black-and-white mix (issue #84, PAR-17).

A channel mixer with per-hue weights: every pixel becomes one grey
value, its Rec.601 brightness made lighter or darker according to how
much of each of the six colour ranges the pixel holds. The colour
weighting is selective colour's (issue #83): this module imports its
public :class:`~studio.ops.selective_color.HuePlanes` and the range
centres rather than repeating them.

Parameters (flat, so :mod:`studio.ops._schema` validates them unchanged)
-----------------------------------------------------------------------

For every range ``<r>`` in :data:`RANGES` (``red``, ``yellow``,
``green``, ``cyan``, ``blue``, ``magenta``):

``<r>``
    How much brighter (positive) or darker (negative) that colour
    turns in the grey image, −1..1, default 0. +1 lifts a fully
    saturated pixel of the range to its brightest channel's value, so
    a pure full-strength colour reaches white and a dark one stays
    dark; −1 takes it down to its darkest channel's value, so a pure
    full-strength colour reaches black and a pale one stays light.

``output``
    ``"rgb"`` (default): a neutral RGB image, R = G = B.
    ``"l"``: a single-band ``"L"`` (greyscale) image.

Example op::

    {"op": "to_grey", "v": 1, "red": 0.6, "yellow": 0.3, "green": -0.3,
     "cyan": -0.5, "blue": -0.6, "magenta": 0.2, "output": "rgb"}

(``validate`` fills every missing weight with 0 and ``output`` with
``"rgb"``.) Bad parameters raise ValueError naming ``to_grey.<param>``.

The grey value, stated precisely
--------------------------------

For a pixel with 8-bit channels ``r, g, b``:

1. ``Y = 0.299 r + 0.587 g + 0.114 b`` (Rec.601, the weights Pillow's
   ``convert("L")`` uses);
2. ``A = Σ weight_range × w_range`` over the six ranges, where
   ``w_range`` is selective colour's pixel weight for that range at its
   default 60° width -- the raised-cosine hue weight × the chroma factor
   ``min(1, (max − min) / 64)``. At that width the six hue weights add up
   to 1 around the wheel, so ``A`` stays in −1..1 (it is clamped there
   anyway);
3. ``grey = Y + A × (max(r, g, b) − Y)`` when ``A > 0`` (toward the
   pixel's own brightest channel), or ``Y + A × (Y − min(r, g, b))``
   when ``A < 0`` (toward the pixel's own darkest channel);
4. rounded half up once, clamped to 0..255.

Lightening toward the pixel's brightest channel rather than toward
white keeps the shading inside a coloured area: with the red filter
(red weight 0.6) a dark red (64, 0, 0) becomes 46 and a bright red
(200, 0, 0) 144, where lifting toward white put every red from dark to
bright in one light band (161 to 177). ``max(r, g, b) ≥ Y`` always, so
the lift never passes the brightest channel.

Darkening is the mirror: toward the pixel's darkest channel rather
than toward black. Toward black, the darkening reached full strength
once a colour was only moderately saturated, so a pale sky
(180, 200, 244), brightness 199, dropped to 148 with the yellow filter
and to 84 with the red. Toward its darkest channel (180) it becomes 194
with the yellow filter, 190 with the orange and 188 with the red: a
pale sky stays light, and a deep blue sky still darkens. A fully
saturated colour has ``min(r, g, b) = 0``, so it comes out exactly as
it did toward black. ``min(r, g, b) ≤ Y`` always, so the darkening
never passes the darkest channel: the grey stays between the pixel's
own darkest and brightest channels.

So a neutral pixel (chroma 0, where ``max = min = Y``) is always
exactly its own ``Y``, whatever the weights; raising ``red`` brightens
only pixels whose hue lies within 60° of red (a pure yellow, at 60°, is
outside); and with every weight 0 (the ``neutral`` preset) the result is
``round(Y)``, within one level of Pillow's own ``convert("L")`` (which
rounds in fixed point).

Off and identity
----------------

This op exists to make grey, so unlike most ops it is never identity:
:func:`is_identity` is always False (after validating), and even the
all-zero weights give the neutral grey conversion. "Off" is the op's
absence from the recipe -- the panel's ``Convert to black and white``
switch removes it -- so a recipe that holds ``to_grey`` always renders
grey.

Presets
-------

:data:`PRESETS` gives the six weights each named preset sets (the
``output`` choice is left alone). The coloured-filter presets are
inspired by how a coloured lens filter behaves on black-and-white film
-- it passes its own colour, which then prints lighter, and holds back
the complementary colour, which prints darker -- not by any
manufacturer's filter data:

==============  =====  ======  =====  =====  =====  =======
preset           red   yellow  green  cyan   blue   magenta
==============  =====  ======  =====  =====  =====  =======
neutral          0.0    0.0     0.0    0.0    0.0    0.0
red_filter       0.6    0.3    -0.3   -0.5   -0.6    0.2
yellow_filter    0.2    0.3     0.1   -0.1   -0.3   -0.1
green_filter    -0.3    0.1     0.4    0.1   -0.2   -0.4
orange_filter    0.4    0.3    -0.1   -0.3   -0.5    0.1
==============  =====  ======  =====  =====  =====  =======

Implementation
--------------

Cross-channel by design, so the op declares NO ``lut()``: it breaks a
LUT run in :mod:`studio.render` and runs through ``apply_pil``; a
16/48-bit render of a colour file refuses it by name, while a
one-channel file skips it because it comes back unchanged (it declares
``LEAVES_GREY_UNCHANGED``, issue #359). The arithmetic runs per band
through ``PIL.ImageMath`` in 32-bit float, in-process at 8-bit, over
strips of ``_rows.STRIP_ROWS`` rows (the conversion works pixel by
pixel, so strips give the whole image's bytes with a fraction of the
memory; issue #351); ranges whose weight is 0 are skipped, so the
neutral preset never builds the hue planes. ``"L"`` input is already
grey and comes back as an equal ``"L"`` copy whatever ``output`` says
(the render engine keeps a one-channel file one channel); other
non-RGB modes convert to ``"RGB"`` first, as the other ops do.

Issue: https://github.com/NRC2021/densilume/issues/84
"""

from PIL import Image, ImageMath

from . import selective_color as sc
from ._rows import apply_in_row_strips
from ._schema import Param, check_params

ID = "to_grey"
VERSION = 1
LABEL = "colour to grey"

#: An ``"L"`` input comes back as an equal ``"L"`` copy whatever ``output``
#: says (see :func:`apply_pil`), so a 16/48-bit render of a one-channel file
#: skips this op rather than falling back to 8 bits (issues #290, #359).
LEAVES_GREY_UNCHANGED = True

#: The six ranges, in selective colour's order, with their centre hues.
CENTERS = sc.FIXED_CENTERS

#: The weight names, in display order.
RANGES = tuple(name for name, _ in CENTERS)

#: The ``output`` choices: neutral RGB (R = G = B) or single-band L.
OUTPUTS = ("rgb", "l")

#: Rec.601 brightness weights (Pillow's ``convert("L")`` uses the same).
LUMA = (0.299, 0.587, 0.114)

#: The named presets: each sets the six weights (``output`` untouched).
#: Inspired by coloured filters on black-and-white film, NOT
#: manufacturer data -- see the module docstring's table.
PRESETS = {
    "neutral": {
        "red": 0.0, "yellow": 0.0, "green": 0.0,
        "cyan": 0.0, "blue": 0.0, "magenta": 0.0,
    },
    "red_filter": {
        "red": 0.6, "yellow": 0.3, "green": -0.3,
        "cyan": -0.5, "blue": -0.6, "magenta": 0.2,
    },
    "yellow_filter": {
        "red": 0.2, "yellow": 0.3, "green": 0.1,
        "cyan": -0.1, "blue": -0.3, "magenta": -0.1,
    },
    "green_filter": {
        "red": -0.3, "yellow": 0.1, "green": 0.4,
        "cyan": 0.1, "blue": -0.2, "magenta": -0.4,
    },
    "orange_filter": {
        "red": 0.4, "yellow": 0.3, "green": -0.1,
        "cyan": -0.3, "blue": -0.5, "magenta": 0.1,
    },
}

PARAMS = tuple(Param(name, "number", -1.0, 1.0, 0.0) for name in RANGES) + (
    Param("output", "choice", None, None, "rgb", lambda: OUTPUTS),
)


def validate(params):
    """Normalised params; raises ValueError naming ``to_grey.<param>``."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """Always False: a ``to_grey`` op always makes grey (see "Off and identity").

    Validates first, so bad params still raise ValueError.
    """
    validate(params)
    return False


def preset(name):
    """The six weights of preset ``name`` as a NEW dict; ValueError if unknown."""
    if not isinstance(name, str) or name not in PRESETS:
        raise ValueError(
            f"{ID} has no preset {name!r}; use one of {', '.join(PRESETS)}"
        )
    return dict(PRESETS[name])


def matching_preset(params, tolerance=1e-9):
    """The name of the preset whose weights ``params`` hold, else None.

    ``output`` is ignored. Raises ValueError on bad params.
    """
    p = validate(params)
    for name, weights in PRESETS.items():
        if all(abs(p[key] - value) <= tolerance for key, value in weights.items()):
            return name
    return None


def apply_pil(image, params):
    """The grey conversion on a NEW image; the input is untouched.

    ``"L"`` input comes back as an equal copy; other non-RGB modes
    convert to ``"RGB"`` first. The result is ``"RGB"`` with R = G = B,
    or ``"L"`` when ``output`` is ``"l"``. Raises ValueError on bad
    params, before any pixel work.
    """
    p = validate(params)
    if image.mode == "L":
        return image.copy()
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    # Per pixel, so strips of rows give the same bytes with a fraction
    # of the memory (issue #351).
    grey = apply_in_row_strips(_grey, rgb, p)
    if p["output"] == "l":
        return grey
    return Image.merge("RGB", (grey, grey, grey))


def _grey(rgb, p):
    """The ``"L"`` grey band of an RGB image (see the module docstring)."""
    active = [(name, center) for name, center in CENTERS if p[name] != 0.0]
    if active:
        planes = sc.HuePlanes(rgb)
        r, g, b = planes.r, planes.g, planes.b
    else:
        planes = None
        r, g, b = (band.convert("F") for band in rgb.split())
    luma = ImageMath.lambda_eval(
        lambda a: LUMA[0] * a["r"] + LUMA[1] * a["g"] + LUMA[2] * a["b"],
        r=r,
        g=g,
        b=b,
    )
    if planes is not None:
        amount = None
        for name, center in active:
            plane = planes.weight(center, sc.DEFAULT_WIDTH)
            weight = p[name]
            if amount is None:
                amount = ImageMath.lambda_eval(lambda a: a["w"] * weight, w=plane)
            else:
                amount = ImageMath.lambda_eval(
                    lambda a: a["t"] + a["w"] * weight, t=amount, w=plane
                )
        # Lighten toward the pixel's own max (``planes.high``), not
        # white; darken toward its own min (max - chroma, exact in
        # float), not black.
        luma = ImageMath.lambda_eval(
            lambda a: a["y"]
            + a["max"](a["k"], 0.0) * (a["v"] - a["y"])
            - a["max"](-a["k"], 0.0) * (a["y"] - a["lo"]),
            y=luma,
            v=planes.high,
            lo=ImageMath.lambda_eval(
                lambda a: a["v"] - a["c"], v=planes.high, c=planes.chroma
            ),
            k=ImageMath.lambda_eval(
                lambda a: a["min"](a["max"](a["t"], -1.0), 1.0), t=amount
            ),
        )
    # Rounded half up once: value + 0.5 is >= 0 after the clamp, so the
    # F -> I truncation rounds.
    return (
        ImageMath.lambda_eval(
            lambda a: a["min"](a["max"](a["y"] + 0.5, 0.0), 255.0), y=luma
        )
        .convert("I")
        .convert("L")
    )
