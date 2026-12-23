"""Automatic tone and colour-cast removal (issue #79).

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

Extension point: later automatic estimators (faded-colour restoration,
issue #86) belong in this module too. They reuse the public
measurement primitives — :func:`measurement_image` (with their own
``before`` op), :func:`channel_histograms`, :func:`clip_points`,
:func:`solve_gamma` — and return ordinary op params the same way.

Pure module: stdlib + PIL only, no GTK, headless-testable. Bad
parameters raise ``ValueError``; images are never modified.

Issue: https://github.com/NRC2021/densilume/issues/79

Run its tests from the repo root:

    python3 -m unittest tests.test_auto -v
"""

import math

from PIL import Image

from . import adjust
from . import ops as oplib
from .ops import curves as curves_op
from .ops import levels as levels_op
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


def to_ops(result):
    """The recipe ops for an :func:`auto_tone` result; identity ops are left out."""
    built = []
    for module in (levels_op, curves_op):
        params = result[module.ID]
        if not module.is_identity(params):
            built.append({"op": module.ID, "v": module.VERSION, **params})
    return built


def apply_to_recipe(recipe, result):
    """A NEW Recipe: ``recipe`` with its levels and curves replaced by ``result``.

    Every other op, the source and the output block are kept. Raises
    ValueError on a bad recipe or result.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"apply_to_recipe needs a Recipe, got {recipe!r}")
    kept = [op for op in recipe.ops if op["op"] not in (levels_op.ID, curves_op.ID)]
    merged = kept + to_ops(result)
    merged.sort(key=lambda op: oplib.CANONICAL_ORDER.index(op["op"]))
    return Recipe(ops=merged, source=recipe.source, output=recipe.output, app=recipe.app)
