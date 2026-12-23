"""Automatic estimators: Auto tone (issue #79) and faded-colour restoration (#86).

Auto measures an image and returns ORDINARY op params — a ``levels``
dict and a ``curves`` dict, exactly the shapes ``studio/ops/levels.py``
and ``studio/ops/curves.py`` validate. Nothing here is a hidden op:
the AdjustmentPanel writes the result into its Levels and Curves
tools, where every value stays visible and editable (plan
``docs/plans/silverfast-parity.md`` §4, "Auto tone").

The estimate, per channel R, G and B:

1. **Black and white points** (:func:`clip_points`): percentiles of the
   channel histogram. ``clip`` is the percentage of pixels allowed to
   clip at EACH end (default 0.1 %). Levels maps every value at or
   below the black point to 0 and every value at or above the white
   point to 255, so the black point is the level whose cumulative
   count is nearest ``clip`` % (ties: the higher level) and the white
   point the level whose upper-tail count is nearest ``clip`` % (ties:
   the lower level). A channel holding a single level is left alone at
   ``(0, 255)``, with gamma 1.0: a flat crop must never grade the
   full-resolution scan.
2. **Midtone gamma** (:func:`solve_gamma`): the levels ``mid`` gamma
   that moves the mean output of the stretched channels toward the
   mid-grey target :data:`MID_GREY` (128) — but by at most
   :data:`MAX_SHIFT` (28) levels from where the black and white points
   alone leave it (:func:`midtone_target`), and inside
   :data:`GAMMA_LIMITS`. A normal frame reaches mid-grey; a dusk or
   night scene is lifted but stays dark, and a bright scene stays
   bright, instead of being flattened to grey (River's decision on
   PR #306, 2026-12-23).
3. **Cast removal** (:data:`CAST_METHODS`):

   - ``grey_world`` — assume the picture averages to a neutral grey:
     each channel gets its OWN gamma, solved so its mean output equals
     the common target from step 2. Removes casts in the midtones as
     well as at the ends;
   - ``white_patch`` — assume the brightest (and darkest) parts are
     neutral: the per-channel black and white points of step 1 do the
     correction, and one shared gamma (step 2) shapes the midtones.

Then a **preset** (:data:`PRESETS`) adds a master curve: ``neutral``
is levels only (identity curves), ``punchy`` a gentle S curve and
``soft`` a gentle contrast-reducing curve.

**Measure what levels sees.** ``levels`` runs after the ops before it
in ``studio.ops.CANONICAL_ORDER`` (white balance, film look, …), so
Auto must measure the source rendered through THOSE ops, never the raw
capture: :func:`measurement_image` does that, and
:func:`auto_tone_for_recipe` is the one-call path the UI uses.

**Faded-colour restoration** (issue #86, :func:`restore_faded`)
is the second estimator, built from the same primitives —
:func:`measurement_image` with ``before="curves"``,
:func:`channel_histograms`, :func:`clip_points`, :func:`solve_gamma`.
It returns ordinary ``curves`` (a per-channel robust stretch of the
faded dye layers, with a midpoint that removes the fade's cast),
``color_balance`` (midtone offsets, only for a cast the curves leave)
and ``saturation`` (a lift sized by how muted the stretched picture
is) params: a preset over the curves and global-colour tools, so its
effect stays inspectable (plan §4). Its steps and every
constant are documented on :func:`restore_faded`. :func:`to_ops` and
:func:`apply_to_recipe` serve both estimators.

Later automatic estimators belong in this module too, reusing the same
primitives and returning ordinary op params the same way.

Pure module: stdlib + PIL only, no GTK, headless-testable. Bad
parameters raise ``ValueError``; images are never modified.

Issue: https://github.com/NRC2021/densilume/issues/79
Issue: https://github.com/NRC2021/densilume/issues/86

Run its tests from the repo root:

    python3 -m unittest tests.test_auto -v
    python3 -m unittest tests.test_restore_faded -v
"""

import math

from PIL import Image

from . import adjust
from . import ops as oplib
from .ops import color_balance as color_balance_op
from .ops import curves as curves_op
from .ops import levels as levels_op
from .ops import saturation as saturation_op
from .recipe import Recipe
from .render import render

#: Default percentage of pixels clipped at EACH end, per channel.
DEFAULT_CLIP = 0.1

#: Accepted ``clip`` range, in percent.
CLIP_LIMITS = (0.0, 5.0)

#: The mean output level the midtone gamma aims for (mid-grey).
MID_GREY = 128.0

#: The most the shared midtone estimate may move the picture's average,
#: in levels out of 255, toward :data:`MID_GREY` (see
#: :func:`midtone_target`), so a low-key or high-key picture keeps its
#: mood: the dusk test frame goes 87 -> 115, not 128. Normal frames,
#: whose average is within this of mid-grey, still reach it.
MAX_SHIFT = 28.0

#: Outer clamp for the shared midtone gamma estimate (levels ``mid``),
#: for frames where even a :data:`MAX_SHIFT` move would need a steeper
#: gamma (a picture that is mostly pure black or pure white).
GAMMA_LIMITS = (0.5, 2.0)

#: The levels op's own gamma range (``ops/levels.py``); per-channel
#: grey-world gammas stay inside it.
_OP_GAMMA_LIMITS = (0.1, 10.0)

#: Decimal places of every computed gamma: the Levels rows show two,
#: so what the user sees is exactly what renders.
GAMMA_DIGITS = 2

#: Cast-removal methods, in UI order, with their labels.
CAST_METHODS = {
    "grey_world": "Grey world",
    "white_patch": "White patch",
}
DEFAULT_CAST = "grey_world"

#: The presets, in UI order: label and the MASTER curve each writes
#: (``r``/``g``/``b`` curves are always reset to the identity).
PRESETS = {
    "neutral": {"label": "Neutral", "master": [[0, 0], [255, 255]]},
    "punchy": {"label": "Punchy", "master": [[0, 0], [64, 56], [192, 200], [255, 255]]},
    "soft": {"label": "Soft", "master": [[0, 0], [64, 70], [192, 186], [255, 255]]},
}
DEFAULT_PRESET = "neutral"

#: The ``levels`` per-channel keys, in R, G, B order.
_CHANNEL_KEYS = levels_op.CHANNEL_PARAMS


# --- parameter checks -------------------------------------------------------


def check_clip(clip):
    """``clip`` as a float percentage in :data:`CLIP_LIMITS`; ValueError otherwise."""
    return adjust._number(clip, "clip", CLIP_LIMITS[0], CLIP_LIMITS[1])


def _check_choice(name, value, options):
    if not isinstance(value, str) or value not in options:
        raise ValueError(f"{name} must be one of {', '.join(options)}; got {value!r}")
    return value


def _check_image(image, who):
    if not isinstance(image, Image.Image):
        raise ValueError(f"{who} needs a PIL image, got {image!r}")
    if image.width < 1 or image.height < 1:
        raise ValueError(f"{who} needs a non-empty image, got size {image.size}")
    return image


# --- measurement primitives -------------------------------------------------


def measurement_image(source, recipe, before="levels", max_edge=None):
    """``source`` rendered through ``recipe``'s ops that run BEFORE ``before``.

    This is the image the ``before`` op actually receives, so an
    automatic estimate for that op must measure it — not the raw
    source. ``before`` is an op id from ``studio.ops.CANONICAL_ORDER``
    (``"levels"`` for Auto tone). ``max_edge`` (optional) first reduces
    a copy of the source to that long edge, as the live preview does.
    Returns a NEW image or ``source`` itself when no op runs first; the
    source is never modified. Raises ValueError on bad arguments or a
    recipe op that cannot render.
    """
    _check_image(source, "measurement_image")
    if not isinstance(recipe, Recipe):
        raise ValueError(f"measurement_image needs a Recipe, got {recipe!r}")
    if not isinstance(before, str) or before not in oplib.CANONICAL_ORDER:
        raise ValueError(f"before must be an op id in the canonical order, got {before!r}")
    if max_edge is not None and (
        isinstance(max_edge, bool) or not isinstance(max_edge, int) or max_edge < 1
    ):
        raise ValueError(f"max_edge must be a positive integer or None, got {max_edge!r}")
    limit = oplib.CANONICAL_ORDER.index(before)
    # A Recipe's ops are validated into canonical order, so the ops that
    # run before ``before`` are exactly its first ``count`` ops.
    count = sum(1 for op in recipe.ops if oplib.CANONICAL_ORDER.index(op["op"]) < limit)
    image = source
    if max_edge is not None and max(source.size) > max_edge:
        image = source.copy()
        image.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
    return render(image, recipe, upto=count)[0]


def channel_histograms(image):
    """Three 256-bin histograms ``[r, g, b]`` of ``image``.

    An ``L`` image gives the same grey histogram three times (so Auto
    returns master-only levels for it); any other mode is read as RGB.
    Raises ValueError on a non-image or an empty image.
    """
    _check_image(image, "channel_histograms")
    if image.mode == "L":
        grey = image.histogram()
        return [list(grey), list(grey), list(grey)]
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    counts = rgb.histogram()
    return [counts[0:256], counts[256:512], counts[512:768]]


def _occupied_levels(histogram):
    """How many of the 256 levels hold at least one pixel."""
    return sum(1 for count in histogram if count)


def clip_points(histogram, clip=DEFAULT_CLIP):
    """Percentile ``(black, white)`` for one 256-bin channel histogram.

    ``clip`` is the percentage of pixels to clip at EACH end. The black
    point is the level ``b`` whose count of pixels ``<= b`` is nearest
    ``clip`` % (ties go to the higher level, so empty bins are
    stretched over); the white point is the level ``w`` whose count of
    pixels ``>= w`` is nearest ``clip`` % (ties go to the lower level).
    Those are exactly the pixels ``levels`` maps to 0 and 255. When no
    stretch is possible — a channel holding a single level, or
    ``black >= white`` — the channel is left alone: ``(0, 255)``.
    Raises ValueError on a bad histogram or clip.
    """
    clip = check_clip(clip)
    if not isinstance(histogram, (list, tuple)) or len(histogram) != 256:
        raise ValueError("histogram must be a list of 256 counts")
    total = sum(histogram)
    if total <= 0:
        raise ValueError("histogram is empty")
    if _occupied_levels(histogram) < 2:
        # A single-level channel has no stretch in it. Giving it a
        # two-level window (the flat 90 -> 89..91 of the issue #79
        # probe) would posterise the full-resolution scan the same
        # settings later grade: the channel is left alone as promised.
        return 0, 255
    target = clip / 100.0 * total

    black, best = 0, None
    below = 0
    for level in range(255):
        below += histogram[level]
        distance = abs(below - target)
        if best is None or distance <= best:
            black, best = level, distance

    white, best = 255, None
    above = 0
    for level in range(255, 0, -1):
        above += histogram[level]
        distance = abs(above - target)
        if best is None or distance <= best:
            white, best = level, distance

    if black >= white:
        return 0, 255
    return black, white


def _mean_output(histogram, black, white, gamma):
    """Mean output level of one channel through levels ``(black, gamma, white)``."""
    span = float(white - black)
    total = 0.0
    count = 0
    exponent = 1.0 / gamma
    for level, n in enumerate(histogram):
        if not n:
            continue
        count += n
        x = (level - black) / span
        if x <= 0.0:
            continue
        total += n * (255.0 if x >= 1.0 else 255.0 * x ** exponent)
    return total / count


def solve_gamma(histograms, points, target=MID_GREY, limits=_OP_GAMMA_LIMITS):
    """The ONE levels gamma bringing the mean output of ``histograms`` to ``target``.

    ``histograms`` is a list of 256-bin channel histograms and
    ``points`` their ``(black, white)`` pairs; the mean is taken over
    all of them together. The result is clamped to ``limits`` and
    rounded to :data:`GAMMA_DIGITS`. When no pixel lies strictly
    between a channel's black and white points (nothing a gamma can
    move) the answer is ``1.0``. Raises ValueError on bad arguments.
    """
    if len(histograms) != len(points) or not histograms:
        raise ValueError("solve_gamma needs one (black, white) pair per histogram")
    target = adjust._number(target, "target", 0.0, 255.0)
    low, high = (adjust._number(v, "gamma limit", 0.1, 10.0) for v in limits)
    if low > high:
        raise ValueError(f"gamma limits must be ordered, got {limits!r}")
    movable = any(
        sum(hist[black + 1:white]) > 0
        for hist, (black, white) in zip(histograms, points)
    )
    if not movable:
        return 1.0

    def mean(gamma):
        return sum(
            _mean_output(hist, black, white, gamma)
            for hist, (black, white) in zip(histograms, points)
        ) / len(histograms)

    # The mean output rises monotonically with the gamma: bisect on log(gamma).
    lo, hi = math.log(low), math.log(high)
    if mean(low) >= target:
        return round(low, GAMMA_DIGITS)
    if mean(high) <= target:
        return round(high, GAMMA_DIGITS)
    for _ in range(48):
        middle = (lo + hi) / 2.0
        if mean(math.exp(middle)) < target:
            lo = middle
        else:
            hi = middle
    return round(math.exp((lo + hi) / 2.0), GAMMA_DIGITS)


def midtone_target(histograms, points):
    """The mean output level the shared midtone gamma aims for.

    ``key`` is the mean output of ``histograms`` (with their ``(black,
    white)`` ``points``) after the black/white stretch alone, at gamma
    1. The target is :data:`MID_GREY`, moved no further than
    :data:`MAX_SHIFT` levels from ``key``: a frame within 28 levels of
    mid-grey reaches it, a darker or lighter one moves 28 levels toward
    it and keeps its key. Raises ValueError on bad arguments.
    """
    if len(histograms) != len(points) or not histograms:
        raise ValueError("midtone_target needs one (black, white) pair per histogram")
    key = sum(
        _mean_output(hist, black, white, 1.0)
        for hist, (black, white) in zip(histograms, points)
    ) / len(histograms)
    return key + max(-MAX_SHIFT, min(MAX_SHIFT, MID_GREY - key))


# --- params builders ----------------------------------------------------------


def _levels_params(triples):
    """``levels`` params from three ``(black, mid, white)`` triples.

    All three equal: master values only. Otherwise the master holds the
    component-wise median triple and each channel that differs from it
    gets its own ``r``/``g``/``b`` override (a channel equal to the
    master keeps "Use master levels").
    """
    if triples[0] == triples[1] == triples[2]:
        black, mid, white = triples[0]
        return levels_op.validate({"black": black, "mid": mid, "white": white})
    master = tuple(sorted(component)[1] for component in zip(*triples))
    params = {"black": master[0], "mid": master[1], "white": master[2]}
    for key, triple in zip(_CHANNEL_KEYS, triples):
        if triple != master:
            params[key] = list(triple)
    return levels_op.validate(params)


def preset_curves(preset=DEFAULT_PRESET):
    """The ``curves`` params a preset writes: its master curve, identity R/G/B."""
    _check_choice("preset", preset, PRESETS)
    params = {"master": [list(point) for point in PRESETS[preset]["master"]]}
    for key in ("r", "g", "b"):
        params[key] = [list(point) for point in curves_op.DEFAULT_POINTS]
    return curves_op.validate(params)


# --- the estimator --------------------------------------------------------------


def auto_tone(image, clip=DEFAULT_CLIP, cast=DEFAULT_CAST, preset=DEFAULT_PRESET):
    """Auto tone for ``image``: ``{"levels": params, "curves": params}``.

    ``image`` must already be the image ``levels`` will see (use
    :func:`auto_tone_for_recipe` to measure through a recipe). ``clip``
    is the per-end clip percentage, ``cast`` one of
    :data:`CAST_METHODS`, ``preset`` one of :data:`PRESETS`. Both
    values are normalised op params (no ``"op"``/``"v"`` keys). Raises
    ValueError on bad parameters; the image is never modified.

    A channel holding a single level is left alone entirely — ``(0,
    255)`` with gamma 1.0 — so a flat crop never grades the
    full-resolution scan its settings later apply to (issue #79's
    probe). When every channel is flat (a single-colour image, or a
    1 × 1 pixel) the result is identity: there is nothing to measure,
    and :func:`to_ops` then returns no op at all.
    """
    clip = check_clip(clip)
    _check_choice("cast", cast, CAST_METHODS)
    _check_choice("preset", preset, PRESETS)
    histograms = channel_histograms(image)
    points = [clip_points(hist, clip) for hist in histograms]
    # A single-level channel has no tone range to work with: clip_points
    # leaves it at (0, 255), and a gamma would only move its one level,
    # so it keeps gamma 1.0 and stays out of every solve below.
    movable = [
        index for index, hist in enumerate(histograms) if _occupied_levels(hist) > 1
    ]

    gammas = [1.0, 1.0, 1.0]
    if movable:
        # The shared midtone estimate: one gamma over the movable
        # channels, moving their average toward mid-grey by at most
        # MAX_SHIFT levels, so the picture's own key survives.
        moving = [histograms[i] for i in movable]
        moving_points = [points[i] for i in movable]
        shared = solve_gamma(
            moving,
            moving_points,
            midtone_target(moving, moving_points),
            GAMMA_LIMITS,
        )
        if cast == "white_patch":
            for i in movable:
                gammas[i] = shared
        else:
            # Grey world: every movable channel's mean meets the level
            # the shared gamma reaches, so the average colour comes out
            # neutral.
            target = sum(
                _mean_output(histograms[i], *points[i], shared) for i in movable
            ) / len(movable)
            for i in movable:
                gammas[i] = solve_gamma([histograms[i]], [points[i]], target)
    triples = [
        (black, gamma, white) for (black, white), gamma in zip(points, gammas)
    ]
    return {"levels": _levels_params(triples), "curves": preset_curves(preset)}


def auto_tone_for_recipe(
    source,
    recipe,
    clip=DEFAULT_CLIP,
    cast=DEFAULT_CAST,
    preset=DEFAULT_PRESET,
    max_edge=None,
    single_band=False,
):
    """:func:`auto_tone` measured on what ``levels`` sees under ``recipe``.

    ``source`` is the UNADJUSTED image; it is rendered through the
    recipe's ops before ``levels`` (:func:`measurement_image`) and the
    result measured. ``single_band=True`` (a one-channel grey file)
    measures the luma, so only master levels come back. Raises
    ValueError on bad arguments.
    """
    measured = measurement_image(source, recipe, "levels", max_edge)
    if single_band and measured.mode != "L":
        measured = measured.convert("L")
    return auto_tone(measured, clip=clip, cast=cast, preset=preset)


#: The op modules an estimator result may hold, in the order
#: :func:`to_ops` emits them (canonical order).
_RESULT_OPS = (levels_op, curves_op, color_balance_op, saturation_op)


def _result_modules(result):
    """The op modules ``result`` sets; ValueError on anything else."""
    if not isinstance(result, dict) or not result:
        raise ValueError(f"an estimator result must be a non-empty dict, got {result!r}")
    known = {module.ID for module in _RESULT_OPS}
    unknown = sorted(str(key) for key in result if key not in known)
    if unknown:
        raise ValueError(f"an estimator result cannot set op(s): {', '.join(unknown)}")
    return [module for module in _RESULT_OPS if module.ID in result]


def to_ops(result):
    """The recipe ops for an estimator result; identity ops are left out.

    ``result`` is an :func:`auto_tone` or a :func:`restore_faded` result
    (op id -> params). Raises ValueError on a result that is neither.
    """
    built = []
    for module in _result_modules(result):
        params = module.validate(result[module.ID])
        if not module.is_identity(params):
            built.append({"op": module.ID, "v": module.VERSION, **params})
    return built


def apply_to_recipe(recipe, result):
    """A NEW Recipe: ``recipe`` with the ops ``result`` sets replaced by it.

    For :func:`auto_tone` those are levels and curves; for
    :func:`restore_faded` curves, colour balance and saturation. An op
    the result sets to identity is removed. Every other op, the source
    and the output block are kept. Raises ValueError on a bad recipe or
    result.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"apply_to_recipe needs a Recipe, got {recipe!r}")
    replaced = {module.ID for module in _result_modules(result)}
    kept = [op for op in recipe.ops if op["op"] not in replaced]
    merged = kept + to_ops(result)
    merged.sort(key=lambda op: oplib.CANONICAL_ORDER.index(op["op"]))
    return Recipe(ops=merged, source=recipe.source, output=recipe.output, app=recipe.app)


# --- faded-colour restoration (issue #86) ----------------------------------------

#: Percentage of pixels clipped at EACH end of each channel by the
#: restoration's stretch. Larger than Auto tone's 0.1 %: the stretch
#: often multiplies a faded channel's contrast by 1.5-2x, so the few
#: pixels the fading never touched — dust, scratches, specular glints,
#: a sliver of border — would otherwise hold the end points and leave
#: the picture flat. 0.5 % lets them clip instead.
RESTORE_CLIP = 0.5

#: Where each restoration curve's interior anchors sit, as fractions of
#: the channel's black-to-white span: a toe anchor, the midpoint and a
#: shoulder anchor. The curves op's monotone cubic has zero slope at a
#: point that follows a flat run (the clipped part below the black
#: point), so with the midpoint alone the whole lower half would bend
#: into a soft toe (up to 19 levels off a straight stretch). Anchors at
#: 1/16 and 15/16 confine that toe and shoulder to the outer
#: sixteenths: the drawn curve then follows the straight stretch within
#: about 2 levels at gamma 1.
RESTORE_ANCHORS = (1.0 / 16.0, 0.5, 15.0 / 16.0)

#: Below this midtone-weighted residual (levels, in every channel)
#: after the curves, the colour balance stays at zero: half of the
#: 2-level residual Auto tone's own acceptance treats as cast-free.
RESIDUAL_CAST_LEVELS = 1.0

#: Clamp for each midtone colour-balance offset (op units; one unit is
#: 1.27 levels at mid-grey). The curves remove the cast; colour balance
#: only trims what is left, so it stays modest.
CAST_OFFSET_LIMIT = 25.0

#: The saturation lift is measured on the picture's most saturated
#: tenth: the HSV saturation ``S = (max − min) / max`` that 90 % of its
#: visible pixels stay under (its 90th percentile). A high percentile,
#: so a picture that is mostly neutral with some colour in it is not
#: judged muted; HSV saturation, so a dark or a light picture is not
#: either.
SATURATION_PERCENTILE = 90.0

#: The HSV saturation that percentile reaches in a normally saturated
#: photograph. The five photographs among the desktop backgrounds
#: Ubuntu ships (a forest, a leaf, an aurora, a night sky, lightning)
#: measured 0.68 to 0.96, median 0.76; 0.75 is the round value just
#: under that median. A choice, not a standard.
TARGET_SATURATION = 0.75

#: Pixels whose brightest channel is under this level are not counted:
#: there one level of noise moves ``S`` by 2 % or more, and they show
#: little colour anyway.
SATURATION_FLOOR = 48

#: A pixel whose chroma ``max − min`` is under this many levels counts
#: as neutral — grain, stain or a grey — and can never reach the
#: target: when 90 % of the counted pixels are like that (a
#: black-and-white print, a grey ramp) nothing is added.
MIN_CHROMA = 4

#: The saturation lift's range: never a reduction, at most +0.5 (every
#: colour's chroma × 1.5), so the lift is modest by construction.
SATURATION_LIMITS = (0.0, 0.5)

#: The long edge of the reduced copy the colour-balance and saturation
#: statistics are measured on (the stretch end points are measured at
#: full resolution). They are a weighted average and a high percentile
#: of smooth quantities, which a box-reduced copy keeps to a fraction
#: of a level, and the reduction keeps a full-resolution measurement
#: off the colour-balance op's per-pixel float work.
STATS_EDGE = 512

#: Rec.601 luma weights: the brightness the colour-balance and
#: saturation ops both keep (``ops/color_balance.py``,
#: ``ops/saturation.py``).
_LUMA = (0.299, 0.587, 0.114)

#: One colour-balance offset unit, in levels at window weight 1
#: (``ops/color_balance.py``).
_OFFSET_UNIT = 1.27


def stretch_curve_points(black, white, gamma=1.0):
    """One channel's restoration curve: ``[[in, out], ...]`` in 0..255.

    The curve maps ``black`` to 0 and ``white`` to 255 and, in between,
    follows ``255 · u^(1/gamma)`` with ``u = (in − black) / (white −
    black)`` — the levels transfer ``(black, gamma, white)`` drawn as
    curve points at :data:`RESTORE_ANCHORS`. Every value is a whole
    number (what the Curves card's In/Out boxes show is what renders);
    an anchor that rounds onto a neighbour is dropped, so in-values stay
    strictly increasing. ``(0, 255)`` with gamma 1 gives the default
    straight line. Raises ValueError on bad arguments.
    """
    black = adjust._integer(black, "black", 0, 254)
    white = adjust._integer(white, "white", 1, 255)
    gamma = adjust._number(gamma, "gamma", *_OP_GAMMA_LIMITS)
    if black >= white:
        raise ValueError(f"black must be below white, got {black} and {white}")
    if black == 0 and white == 255 and gamma == 1.0:
        return [list(point) for point in curves_op.DEFAULT_POINTS]
    span = white - black
    points = [[0, 0]]
    if black > 0:
        points.append([black, 0])
    for fraction in RESTORE_ANCHORS:
        x = int(round(black + fraction * span))
        if x <= points[-1][0] or x >= white:
            continue
        y = int(round(255.0 * ((x - black) / span) ** (1.0 / gamma)))
        points.append([x, y])
    if white < 255:
        points.append([white, 255])
    points.append([255, 255])
    return points


def _cast_sums(image):
    """``([Σ w(c − Y) per channel], Σ w, Σ w²)`` over every pixel of ``image``."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    data = rgb.tobytes()
    wr, wg, wb = _LUMA
    sum_r = sum_g = sum_b = 0.0
    total = squares = 0.0
    for r, g, b in zip(data[0::3], data[1::3], data[2::3]):
        y = wr * r + wg * g + wb * b
        t = y / 255.0
        w = 4.0 * t * (1.0 - t)
        if w <= 0.0:
            continue
        sum_r += w * (r - y)
        sum_g += w * (g - y)
        sum_b += w * (b - y)
        total += w
        squares += w * w
    return [sum_r, sum_g, sum_b], total, squares


def midtone_cast(image):
    """The midtone-weighted colour cast of ``image``: ``[e_r, e_g, e_b]`` in levels.

    Each pixel's deviation from its own Rec.601 luma, ``c − Y``, is
    averaged with the colour-balance op's midtones window ``w = 4t(1 −
    t)`` (``t = Y / 255``) as the weight: ``e_c = Σ w (c − Y) / Σ w``.
    The luma weights sum to 1, so ``0.299 e_r + 0.587 e_g + 0.114 e_b
    = 0``: the cast is a pure colour with no brightness in it. An image
    with no midtones at all (pure black and white only) has no cast,
    ``[0, 0, 0]``. Raises ValueError on a non-image.
    """
    sums, total, _squares = _cast_sums(_check_image(image, "midtone_cast"))
    if total <= 0.0:
        return [0.0, 0.0, 0.0]
    return [value / total for value in sums]


def _saturation_values(image):
    """``(S, chroma, Y, max)`` for every counted pixel of ``image`` (RGB)."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    data = rgb.tobytes()
    wr, wg, wb = _LUMA
    values = []
    for r, g, b in zip(data[0::3], data[1::3], data[2::3]):
        high = max(r, g, b)
        if high < SATURATION_FLOOR:
            continue
        chroma = high - min(r, g, b)
        values.append((chroma / high, chroma, wr * r + wg * g + wb * b, high))
    return values


def saturation_percentile(image, percentile=SATURATION_PERCENTILE):
    """The ``percentile`` (0..100) of HSV saturation over ``image``'s counted pixels.

    ``S = (max − min) / max`` per pixel, counting only pixels whose
    brightest channel reaches :data:`SATURATION_FLOOR`; the value is
    the lowest ``S`` that at least ``percentile`` % of them do not
    exceed. ``0.0`` when no pixel is counted (a very dark image). An
    ``L`` image is neutral: ``0.0``. Raises ValueError on bad
    arguments.
    """
    _check_image(image, "saturation_percentile")
    percentile = adjust._number(percentile, "percentile", 0.0, 100.0)
    if image.mode == "L":
        return 0.0
    ordered = sorted(value[0] for value in _saturation_values(image))
    if not ordered:
        return 0.0
    index = max(0, math.ceil(percentile / 100.0 * len(ordered)) - 1)
    return ordered[index]


def _needed_factor(saturation, chroma, luma, high, target):
    """The saturation factor ``k`` that brings one pixel's ``S`` to ``target``.

    The saturation op keeps the pixel's luma ``Y`` and scales ``c − Y``
    by ``k``, so the chroma becomes ``k · C`` and the brightest channel
    ``Y + k (max − Y)``: solving ``k C / (Y + k (max − Y)) = target``
    gives ``k = target · Y / (C − target (max − Y))``. A pixel already
    at the target needs ``k <= 1``; a neutral one (chroma under
    :data:`MIN_CHROMA`) never gets there: ``inf``.
    """
    if chroma < MIN_CHROMA:
        return math.inf
    if saturation >= target:
        return 1.0
    return target * luma / (chroma - target * (high - luma))


def _saturation_lift(image):
    """Step 3 of :func:`restore_faded`: the ``saturation`` value for ``image``.

    The smallest uniform factor ``k`` at which
    :func:`saturation_percentile` reaches :data:`TARGET_SATURATION`.
    That percentile is the ``ceil(p · n)``-th smallest ``S`` of the
    ``n`` counted pixels (``p`` = :data:`SATURATION_PERCENTILE` / 100),
    so it reaches the target once the top ``m = n − ceil(p · n) + 1``
    pixels do: ``k`` is the ``m``-th smallest of the per-pixel factors
    :func:`_needed_factor`. The lift is ``k − 1``, clamped to
    :data:`SATURATION_LIMITS` and rounded to two decimals (what the
    slider shows). No counted pixels, or too few with any colour, give 0.
    """
    values = _saturation_values(image)
    if not values:
        return 0.0
    factors = sorted(
        _needed_factor(*value, TARGET_SATURATION) for value in values
    )
    count = len(factors)
    needed = count - math.ceil(SATURATION_PERCENTILE / 100.0 * count) + 1
    factor = factors[min(count, max(1, needed)) - 1]
    if math.isinf(factor):
        return 0.0
    low, high = SATURATION_LIMITS
    return round(min(high, max(low, factor - 1.0)), 2)


def _stats_copy(image):
    """``image`` box-reduced to :data:`STATS_EDGE` on its long edge (RGB)."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    if max(rgb.size) <= STATS_EDGE:
        return rgb
    scale = STATS_EDGE / float(max(rgb.size))
    size = (max(1, round(rgb.width * scale)), max(1, round(rgb.height * scale)))
    return rgb.resize(size, Image.Resampling.BOX)


def _check_master(master):
    """A master curve's points, validated by the curves op; default when None."""
    if master is None:
        return [list(point) for point in curves_op.DEFAULT_POINTS]
    return curves_op.validate({"master": master})["master"]


def _residual_balance(image):
    """Step 2 of :func:`restore_faded`: the ``color_balance`` params."""
    sums, total, squares = _cast_sums(image)
    if total <= 0.0 or max(abs(value) / total for value in sums) < RESIDUAL_CAST_LEVELS:
        return _no_balance()
    offsets = []
    for value in sums:
        offset = -value / (_OFFSET_UNIT * squares)
        offset = max(-CAST_OFFSET_LIMIT, min(CAST_OFFSET_LIMIT, offset))
        offsets.append(float(int(round(offset))))
    return color_balance_op.validate({"midtones": offsets, "preserve_luminosity": True})


def restore_faded(image, clip=RESTORE_CLIP, master=None, between=None):
    """Faded-colour restoration for ``image``, as ordinary op params.

    Returns ``{"curves": …, "color_balance": …, "saturation": …}``,
    each the normalised params of that op — nothing hidden: every value
    lands in its own tool, where it stays editable. ``image`` must
    already be the image ``curves`` sees (use
    :func:`restore_faded_for_recipe` to measure through a recipe);
    ``master`` is the master curve to keep (the user's own; default the
    straight line). ``between`` (optional) is the list of recipe ops
    that run after ``color_balance`` and before ``saturation`` in
    ``studio.ops.CANONICAL_ORDER`` (selective colour, convert to black
    and white); they are applied before step 3 measures. Three steps,
    each measured on the image its op receives:

    1. **Curves — stretch each faded dye layer.** Per channel R, G, B:
       robust black and white points (:func:`clip_points`, ``clip`` %
       of the pixels at each end, default :data:`RESTORE_CLIP`), and a
       midtone gamma bringing the channel's mean output to a common
       target — the average of the three channels' means after a
       straight stretch, so the brightness the stretch sets is kept
       and only the cast between the channels goes (:func:`solve_gamma`,
       clamped to :data:`GAMMA_LIMITS` so a picture that really is
       mostly one colour is nudged, not neutralised). Each channel's
       ``(black, gamma, white)`` becomes curve points through
       :func:`stretch_curve_points`. A channel holding a single level
       stays straight; when every channel does (a single colour) the
       whole result is identity — nothing to measure. The master curve
       is ``master``, unchanged.
    2. **Colour balance — trim what is left.** The image after those
       curves, reduced to :data:`STATS_EDGE`, is measured by
       :func:`midtone_cast`. When every channel's residual is under
       :data:`RESIDUAL_CAST_LEVELS` the op stays at zero. Otherwise
       the ``midtones`` offsets are ``o_c = −Σ w (c − Y) / (1.27 Σ
       w²)`` — the shift ``1.27 · o_c · w`` the op applies then makes
       the weighted residual exactly zero — rounded to whole numbers
       (what the sliders show) and clamped to ±:data:`CAST_OFFSET_LIMIT`.
       ``shadows`` and ``highlights`` stay 0 and ``preserve_luminosity``
       stays on: the cast holds no brightness, so neither does its
       correction.
    3. **Saturation — lift what the fading muted.** On the image after
       the colour balance and the ``between`` ops (still the reduced
       copy), the smallest
       uniform factor ``k`` that brings the picture's
       :data:`SATURATION_PERCENTILE` HSV saturation
       (:func:`saturation_percentile`) up to :data:`TARGET_SATURATION`:
       each counted pixel's own factor is solved exactly from the op's
       formula (it keeps ``Y`` and scales ``c − Y`` by ``k``), and ``k``
       is the one 10 % of them need no more than. ``saturation = k −
       1``, clamped to :data:`SATURATION_LIMITS` and rounded to two
       decimals (what the slider shows). A picture already that
       saturated gets 0, and so does a neutral one (too few pixels with
       :data:`MIN_CHROMA` levels of colour: nothing to lift).
       ``vibrance`` stays 0, so the lift is one uniform factor.

    Deterministic: the same image and arguments give identical params.
    Raises ValueError on bad parameters; the image is never modified.
    """
    clip = check_clip(clip)
    master = _check_master(master)
    between = _check_between(between)
    _check_image(image, "restore_faded")
    histograms = channel_histograms(image)
    points = [clip_points(hist, clip) for hist in histograms]
    movable = [
        index for index, hist in enumerate(histograms) if _occupied_levels(hist) > 1
    ]
    if not movable:
        # A single colour (or a 1 x 1 pixel): no tone range to stretch
        # and no picture to judge a cast or a fade by. Like Auto tone's
        # flat crop, it must never grade the scan it stands in for.
        return _restore_result(_identity_curves(master), _no_balance(), 0.0)
    target = sum(
        _mean_output(histograms[i], *points[i], 1.0) for i in movable
    ) / len(movable)
    gammas = [1.0, 1.0, 1.0]
    for i in movable:
        gammas[i] = solve_gamma([histograms[i]], [points[i]], target, GAMMA_LIMITS)
    curves = {"master": master}
    for key, (black, white), gamma in zip(("r", "g", "b"), points, gammas):
        curves[key] = stretch_curve_points(black, white, gamma)
    curves = curves_op.validate(curves)

    stats = _stats_copy(curves_op.apply_pil(image, curves))
    balance = _residual_balance(stats)
    if not color_balance_op.is_identity(balance):
        stats = color_balance_op.apply_pil(stats, balance)
    if between:
        stats = render(stats, Recipe(ops=between))[0]
        if stats.mode != "RGB":
            stats = stats.convert("RGB")
    return _restore_result(curves, balance, _saturation_lift(stats))


def _between_ids():
    """The op ids that run after ``color_balance`` and before ``saturation``."""
    order = oplib.CANONICAL_ORDER
    start = order.index(color_balance_op.ID) + 1
    return order[start:order.index(saturation_op.ID)]


def _check_between(between):
    """``between`` as validated op dicts; ValueError on any other op."""
    if between is None:
        return []
    if not isinstance(between, (list, tuple)):
        raise ValueError(f"between must be a list of ops, got {between!r}")
    allowed = _between_ids()
    checked = []
    for op in between:
        if not isinstance(op, dict) or op.get("op") not in allowed:
            raise ValueError(
                f"between may only hold {', '.join(allowed)} ops, got {op!r}"
            )
        checked.append(oplib.validate_op(op))
    return checked


def _identity_curves(master):
    """``curves`` params with ``master`` and straight R, G and B curves."""
    params = {"master": master}
    for key in ("r", "g", "b"):
        params[key] = [list(point) for point in curves_op.DEFAULT_POINTS]
    return curves_op.validate(params)


def _no_balance():
    """Identity ``color_balance`` params (every offset 0, luminosity kept)."""
    return color_balance_op.validate({"preserve_luminosity": True})


def _restore_result(curves, balance, lift):
    """The :func:`restore_faded` result dict (normalised op params)."""
    return {
        "curves": curves,
        "color_balance": balance,
        "saturation": saturation_op.validate({"saturation": lift, "vibrance": 0.0}),
    }


def restore_faded_for_recipe(source, recipe, clip=RESTORE_CLIP, max_edge=None):
    """:func:`restore_faded` measured on what ``curves`` sees under ``recipe``.

    ``source`` is the UNADJUSTED image; it is rendered through the
    recipe's ops before ``curves`` — levels, a film look, white balance
    (:func:`measurement_image`) — and the result measured. The recipe's
    own master curve is kept; its R/G/B curves, colour balance and
    saturation are what the restoration replaces. The recipe's ops
    between colour balance and saturation (selective colour, convert
    to black and white) are passed on as ``between``, so the saturation
    lift is measured on the picture the Saturation tool receives.
    Raises ValueError on bad arguments.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"restore_faded_for_recipe needs a Recipe, got {recipe!r}")
    master = None
    for op in recipe.ops:
        if op["op"] == curves_op.ID:
            master = op["master"]
    allowed = _between_ids()
    between = [op for op in recipe.ops if op["op"] in allowed]
    measured = measurement_image(source, recipe, curves_op.ID, max_edge)
    return restore_faded(measured, clip=clip, master=master, between=between)


def restore_is_identity(result):
    """True when a :func:`restore_faded` result would change nothing.

    That is: straight R, G and B curves, every colour-balance offset 0
    and no saturation lift. The master curve, which the restoration
    only carries over, does not count. Raises ValueError on anything
    that is not a restore_faded result.
    """
    expected = {curves_op.ID, color_balance_op.ID, saturation_op.ID}
    if not isinstance(result, dict) or set(result) != expected:
        raise ValueError(f"not a restore_faded result: {result!r}")
    curves = curves_op.validate(result[curves_op.ID])
    curves["master"] = [list(point) for point in curves_op.DEFAULT_POINTS]
    return (
        curves_op.is_identity(curves)
        and color_balance_op.is_identity(result[color_balance_op.ID])
        and saturation_op.is_identity(result[saturation_op.ID])
    )
