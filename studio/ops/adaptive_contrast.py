"""Edit op ``adaptive_contrast``: shadow lift, highlight compression,
local contrast (issue #85, PAR-18).

The tone stage is a spatial op driven by a large-radius blurred
luminance mask (Pillow only): dark pixels in a dark neighbourhood are
lifted, bright pixels in a bright neighbourhood are compressed, and
midtones are left alone (both gates are squared and zero at the
midpoint). The same delta goes to every channel, capped per pixel so
no channel reaches white or black unless it was there already: a
saturated colour never gains a clipped channel. Because it is spatial it declares no
``lut()`` and breaks a fused LUT run.

``local_contrast > 0`` optionally runs CLAHE on the LAB-L channel
through the persistent filmscan-venv worker (``studio/venv_worker.py``);
any failure falls back to an in-process large-radius unsharp on the
luminance, and the panel labels which path runs — the fallback is
never silent (issue #85: "The PIL fallback is labelled"). The fallback
works at full strength but eases its push off smoothly as a pixel nears
black or white, so it hardly clips (see :func:`_pil_local_contrast`).
The two paths
look different, so every render records the one it used
(:data:`ENGINE_CLAHE` or :data:`ENGINE_FALLBACK`, through
``studio.ops.record_engine``): the panel note shows what the live
preview really ran, and a saved file and an archive fingerprint carry it.

``suggest_params`` is the Auto suggestion (decision P3): it measures
percentiles of a preview image and returns explicit numeric params,
including the clip percentage it used as the informational
``auto_clip_pct`` param. Nothing analyses the image at render time.

Version 1, additive params, identity defaults (decision P4): a recipe
without this op renders exactly as before.

**Resolution independence.** ``mask_size`` is a percentage of the
image's long edge, converted to a pixel radius for whatever image the op
receives (:func:`mask_radius_px`). The live preview renders a proxy
(1200 px) and a save renders the full scan, so a radius in pixels would
cover a five times larger share of the picture in the preview than in
the saved file. The same rule as Retouch's normalised strokes (decision
D2): one recipe, the same look at every size.

**Memory (issue #315).** The blurs read a neighbourhood, so they run on
the whole image. The fallback's per-pixel float work after its blur
(about a dozen 32-bit planes, 1.2 GB at 24 MP) runs over strips of
``_rows.STRIP_ROWS`` rows: the whole-image blurred luma travels as an
extra band of the image the strip helper crops (:func:`_with_mask`), so
each strip gets its own rows of it, and the output is byte-identical.
The tone stage stays whole-image: its planes are all 8-bit, and strips
would cost the live preview time. The venv engine works in strips of its
own (``studio/venv_worker_script.py``).

Issue: https://github.com/NRC2021/densilume/issues/85
"""

import math
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageMath

from .. import adjust
from ._engines import record_engine
from ._rows import apply_in_row_strips
from ._schema import Param, check_params

ID = "adaptive_contrast"
VERSION = 1
LABEL = "adaptive contrast"

#: The five recipe params. ``mask_size`` is a percentage of the image's
#: long edge (see the module docstring). ``auto_clip_pct`` is informational: it
#: records the clip percentage the Auto suggestion measured with
#: (decision P3) and never changes a rendered pixel.
PARAMS = (
    Param("shadow_lift", "number", 0.0, 1.0, 0.0),
    Param("highlight_comp", "number", 0.0, 1.0, 0.0),
    Param("mask_size", "number", 0.5, 25.0, 5.0),
    Param("local_contrast", "number", 0.0, 1.0, 0.0),
    Param("auto_clip_pct", "number", 0.0, 10.0, 0.0),
)

#: Maximum levels a full-strength gate can add (shadow) or remove
#: (highlight). Mirrored as ``_STRENGTH_SCALE`` in
#: ``studio/venv_worker_script.py``; the parity test states the
#: tolerance between the two implementations.
_STRENGTH_SCALE = 90.0

#: The engines local contrast can render with (see the module docstring).
ENGINE_CLAHE = "cv2-clahe"
ENGINE_FALLBACK = "pil-usm"

#: What the UI says about each engine (documented verbatim in
#: docs/USER_MANUAL.md). ONE wording per engine, shared by the panel's
#: path note and the save message. Only the WEAKER engine is mapped: a
#: fallback is never silent (issue #85, and River's decision on PR #154
#: that a save writes with the fallback and says so rather than
#: refusing), while a save that got the engine it wanted has nothing to
#: confess.
ENGINE_CLAHE_NOTE = "Local contrast runs as CLAHE in the filmscan venv."
ENGINE_FALLBACK_NOTE = (
    "Local contrast: PIL fallback — CLAHE in the filmscan venv did not run."
)
ENGINE_NOTES = {
    ENGINE_FALLBACK: ENGINE_FALLBACK_NOTE,
}

#: The fallback's unsharp amount at ``local_contrast`` 1 (100 %); it
#: scales linearly below that. It is not capped: the roll-off in
#: :func:`_pil_local_contrast` keeps it from clipping instead (River's
#: decision on PR #154, replacing a 6 % cap that left the slider almost
#: without effect).
_FALLBACK_AMOUNT = 1.0

#: Per-pixel caps on the tone delta, indexed by the pixel's brightest
#: (lift) or darkest (compression) channel: a channel may move up to 254
#: or down to 1, never onto a clip it did not already sit on.
_LIFT_HEADROOM = [max(0, 254 - value) for value in range(256)]
_COMPRESS_ROOM = [max(0, value - 1) for value in range(256)]

#: The mask size (percent of the long edge) ``suggest_params`` writes.
_DEFAULT_MASK_SIZE = 5.0

#: The clip percentage ``suggest_params`` uses when none is given; also
#: stored as the informational ``auto_clip_pct`` param.
_DEFAULT_CLIP_PCT = 0.5


def mask_radius_px(size, mask_size):
    """The blur radius in pixels for an image of ``size`` (w, h).

    ``mask_size`` percent of the long edge, never below 1 pixel.
    """
    return max(1.0, float(mask_size) / 100.0 * max(size))


def validate(params):
    """Normalised params; raises ValueError."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True when lift, compression and local contrast are all 0."""
    p = validate(params)
    return (
        p["shadow_lift"] == 0.0
        and p["highlight_comp"] == 0.0
        and p["local_contrast"] == 0.0
    )


def _shadow_gate(value):
    """0 at the midpoint and above, 1 at black; squared in between."""
    t = value / 255.0
    if t >= 0.5:
        return 0.0
    return (1.0 - 2.0 * t) ** 2


def _highlight_gate(value):
    """0 at the midpoint and below, 1 at white; squared in between."""
    t = value / 255.0
    if t <= 0.5:
        return 0.0
    return (2.0 * t - 1.0) ** 2


def _tone(image, p):
    """Shadow lift + highlight compression on a NEW image.

    ``image`` must be an "L" or "RGB" work-mode image; the caller's
    input is never touched (Pillow ops all return new images).

    The per-pixel delta is

        90 * lift * A(v) * (1 - m/255) - 90 * comp * B(v) * (m/255)

    with ``A``/``B`` the squared gates and ``m`` the blurred mask.
    The two terms can never be non-zero on the same pixel (the gates
    are complementary around the midpoint), so they are applied as one
    add and one subtract pass.

    The gates read luma, but the delta goes to every channel, so on an
    RGB image each term is capped per pixel: the lift at
    ``254 - max(R, G, B)`` and the compression at ``min(R, G, B) - 1``
    (never below 0). Without the cap a dark, saturated pixel such as
    (248, 8, 30) would lift its red channel into clipping (issue #85
    review); with it no channel reaches 255 or 0 that was not there
    already, and none ever clamps, so the hue is never bent by a clip.
    A grey can never reach either cap (the gates stop at the midpoint
    and the delta is at most 90), so greys render exactly as an ``L``
    image does.
    """
    lift = p["shadow_lift"]
    comp = p["highlight_comp"]
    if lift == 0.0 and comp == 0.0:
        return image
    luma = image if image.mode == "L" else image.convert("L")
    radius = mask_radius_px(luma.size, p["mask_size"])
    mask = luma.filter(ImageFilter.GaussianBlur(radius=radius))
    delta_pos = None
    delta_neg = None
    if lift > 0.0:
        table = [int(round(_STRENGTH_SCALE * lift * _shadow_gate(v))) for v in range(256)]
        # pos = 90 * lift * A(v) * (1 - m/255)
        delta_pos = ImageChops.multiply(luma.point(table), ImageChops.invert(mask))
    if comp > 0.0:
        table = [
            int(round(_STRENGTH_SCALE * comp * _highlight_gate(v))) for v in range(256)
        ]
        # neg = 90 * comp * B(v) * (m/255)
        delta_neg = ImageChops.multiply(luma.point(table), mask)
    if image.mode == "L":
        out = image
        if delta_pos is not None:
            out = ImageChops.add(out, delta_pos)
        if delta_neg is not None:
            out = ImageChops.subtract(out, delta_neg)
        return out
    bands = image.split()
    if delta_pos is not None:
        top = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
        delta_pos = ImageChops.darker(delta_pos, top.point(_LIFT_HEADROOM))
    if delta_neg is not None:
        bottom = ImageChops.darker(ImageChops.darker(bands[0], bands[1]), bands[2])
        delta_neg = ImageChops.darker(delta_neg, bottom.point(_COMPRESS_ROOM))
    channels = []
    for channel in bands:
        if delta_pos is not None:
            channel = ImageChops.add(channel, delta_pos)
        if delta_neg is not None:
            channel = ImageChops.subtract(channel, delta_neg)
        channels.append(channel)
    return Image.merge("RGB", channels)


def _with_mask(image, mask):
    """``image`` ("L" or "RGB") with ``mask`` as one more band, as one image.

    The row-strip helper crops one image per strip, so the whole-image
    blurred luma travels as the last band ("LA" or "RGBA") and every
    strip gets its pixels and their blurred rows together (issue #315).
    """
    packed = image.convert("LA" if image.mode == "L" else "RGBA")
    packed.putalpha(mask)
    return packed


def _unpack(packed):
    """A :func:`_with_mask` strip as ``(bands, luma, mask)``.

    ``bands`` are the strip's own channels (one for "L", three for
    "RGB"). Pillow's "RGBA" to "L" conversion uses the same ITU-R 601
    weights as "RGB" to "L" and ignores the alpha band, so ``luma`` is
    exactly the strip's luma.
    """
    bands = packed.split()
    luma = bands[0] if len(bands) == 2 else packed.convert("L")
    return bands[:-1], luma, bands[-1]


def _pil_local_contrast(image, p):
    """Labelled in-process fallback: a large-radius unsharp on luminance,
    easing off near black and white.

    The detail is measured on the luma only (Pillow's ``L``, ITU-R 601),
    in float: ``d = amount * (L - blurred L)``, with ``amount`` =
    :data:`_FALLBACK_AMOUNT` (1.0) times ``local_contrast`` and the blur
    radius following ``mask_size`` (:func:`mask_radius_px`).

    Roll-off (River's decision on PR #154): each pixel's push is eased
    by the room it has before a channel clips. Where ``d > 0`` the room
    is ``h = 255 - max(R, G, B)`` and ``d' = d * h / (h + d)``; where
    ``d < 0`` it is ``h = min(R, G, B)`` and ``d' = d * h / (h - d)``
    (``d' = 0`` when ``h`` is 0). So ``|d'| < h`` wherever ``d`` is not
    0: the push shrinks smoothly as the pixel nears white or black, and
    for one channel ``c + d * (255 - c) / (255 - c + d)`` still rises
    with ``c``, so the limiter never inverts tonal order. The one
    ``d'`` is added to R, G and B, rounded half up once and clamped to
    0..255, so the fallback changes brightness, never hue, and a grey
    pixel (R == G == B) stays grey. An ``"L"`` image is its own max and
    min.

    It approximates the venv's CLAHE on LAB L; it is not the same
    algorithm (it is weaker), and the UI labels it (``FALLBACK_NOTE`` in
    ``studio/ui/tools/adaptive_contrast_panel.py``). Parity between the
    paths is only claimed where both run the same tone math (decision in
    ``tests/test_adaptive_contrast.py``).

    Clipping: River's ceiling is that at ``local_contrast`` 1 (other
    params at their defaults) at most 1 % of the samples of the
    project's ``Test.tiff`` may be **newly clipped**, where a newly
    clipped sample is a channel sample that is 0 or 255 in the output
    but was not that same value in the op's input. A sample already at
    0 or 255 does not count, nor does one that stays put. The roll-off
    keeps ``d'`` short of the clip; only the final rounding can land a
    sample on 0 or 255. Measured there: 0.28 / 0.43 / 0.57 % newly
    clipped at local contrast 0.3 / 0.6 / 1.0, and a mean change of
    3.7 / 6.0 / 8.2 levels per channel (CLAHE: 0.05 / 0.06 / 0.12 %
    newly clipped; the first version's 400 % per-channel unsharp
    clipped 62.5 % at 1.0, and a 6 % cap tried after it changed the
    picture by only 1.1 levels).
    """
    strength = p["local_contrast"]
    radius = mask_radius_px(image.size, p["mask_size"])
    amount = _FALLBACK_AMOUNT * strength
    work = image if image.mode in ("L", "RGB") else image.convert("RGB")
    luma = work if work.mode == "L" else work.convert("L")
    blurred = luma.filter(ImageFilter.GaussianBlur(radius=radius))
    del luma
    # The blur ran on the whole image; the float planes are per pixel, so
    # they are only ever built one strip of rows at a time (issue #315).
    return apply_in_row_strips(
        _local_contrast_strip, _with_mask(work, blurred), amount
    )


def _local_contrast_strip(packed, amount):
    """:func:`_pil_local_contrast`'s per-pixel part on one strip."""
    bands, luma, blurred = _unpack(packed)
    if len(bands) == 1:
        top = bottom = luma
    else:
        top = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
        bottom = ImageChops.darker(ImageChops.darker(bands[0], bands[1]), bands[2])
    detail = ImageMath.lambda_eval(
        lambda a: amount * (a["y"] - a["m"]),
        y=luma.convert("F"),
        m=blurred.convert("F"),
    )
    # The eased push: up by d*h/(h+d) into the room above the brightest
    # channel, down by |d|*h/(h+|d|) into the room below the darkest. At
    # most one of the two terms is non-zero on a pixel; the max(..., 1)
    # guards only the 0/0 case (d = 0 and h = 0), where both are 0.
    eased = ImageMath.lambda_eval(
        lambda a: (
            a["max"](a["d"], 0.0)
            * (255.0 - a["t"])
            / a["max"](255.0 - a["t"] + a["max"](a["d"], 0.0), 1.0)
            - a["max"](-a["d"], 0.0)
            * a["b"]
            / a["max"](a["b"] + a["max"](-a["d"], 0.0), 1.0)
        ),
        d=detail,
        t=top.convert("F"),
        b=bottom.convert("F"),
    )
    # Half-up rounding: clamped to 0..255 first, so +0.5 then F -> I
    # truncates to the nearest level.
    out = [
        ImageMath.lambda_eval(
            lambda a: a["min"](a["max"](a["c"] + a["e"], 0.0), 255.0) + 0.5,
            c=band.convert("F"),
            e=eased,
        )
        .convert("I")
        .convert("L")
        for band in bands
    ]
    if len(out) == 1:
        return out[0]
    return Image.merge("RGB", out)


def _venv_apply(image, p):
    """Run the whole op through the filmscan venv; None on any failure.

    Exchanges one 8-bit TIFF with ``studio/venv_worker.py``'s persistent
    worker. A missing venv, a crashed worker or a bad round-trip all
    come back as None so the caller uses its PIL path instead — the
    same honest-fallback pattern as ``studio/render.render_file``.
    """
    from .. import venv_worker

    try:
        with tempfile.TemporaryDirectory(prefix="lumenosity-adaptive-") as tmp:
            source = Path(tmp) / "in.tiff"
            target = Path(tmp) / "out.tiff"
            image.save(str(source), format="TIFF")
            reply = venv_worker.request(
                "adaptive_contrast",
                input=str(source),
                output=str(target),
                shadow_lift=p["shadow_lift"],
                highlight_comp=p["highlight_comp"],
                mask_radius=mask_radius_px(image.size, p["mask_size"]),
                local_contrast=p["local_contrast"],
            )
            with Image.open(str(target)) as written:
                written.load()
                result = written.copy()
    except (venv_worker.VenvWorkerError, OSError, ValueError):
        return None
    if result.size != image.size or result.mode != image.mode:
        return None
    # Only a reply that says CLAHE ran counts as the CLAHE engine.
    if not isinstance(reply, dict) or reply.get("backend") != "clahe":
        return None
    return result


def apply_pil(image, params):
    """Apply the op to a NEW image; the input is never touched.

    Identity returns a plain copy in the work mode ("L" or "RGB";
    any other mode comes back as RGB, as when active, issue #239). With
    ``local_contrast > 0`` the whole op first tries the filmscan venv
    (CLAHE); any failure falls back to the in-process path, which the
    panel labels. Either way the engine that ran is recorded
    (``studio.ops.record_engine``); tone-only params record nothing,
    because they render the same everywhere.
    """
    p = validate(params)
    if (
        p["shadow_lift"] == 0.0
        and p["highlight_comp"] == 0.0
        and p["local_contrast"] == 0.0
    ):
        return adjust._work_copy(image)
    work = image if image.mode in ("L", "RGB") else image.convert("RGB")
    if p["local_contrast"] > 0.0:
        remote = _venv_apply(work, p)
        if remote is not None:
            record_engine(ID, ENGINE_CLAHE)
            return remote
        record_engine(ID, ENGINE_FALLBACK)
        return _pil_local_contrast(_tone(work, p), p)
    return _tone(work, p)


def _percentile_value(histogram, total, fraction):
    """The luma value where the cumulative count reaches ``fraction``.

    ``fraction`` is 0..1 of the total. Only values that occur count:
    ``fraction`` 0 gives the darkest value present and 1 the brightest
    present. (It once returned 255 for ``fraction`` 1, so ``clip_pct=0``
    on a dark frame suggested full highlight compression.)
    """
    target = fraction * total
    running = 0
    for value, count in enumerate(histogram):
        running += count
        if count and running >= target:
            return value
    return 255


def suggest_params(image, clip_pct=_DEFAULT_CLIP_PCT):
    """Explicit params measured from ``image``'s luma percentiles (P3).

    Returns a dict with exactly the four explicit numbers the panel's
    ``Auto`` button writes:

    - ``shadow_lift`` — rises as the low luma percentile drops below
      mid-grey (0.6 at a fully black low end, 0 at 128 and above);
    - ``highlight_comp`` — rises as the high luma percentile climbs
      above mid-grey (0.5 at a fully white high end, 0 at 128 and
      below);
    - ``mask_size`` — the default large mask, 5 % of the long edge;
    - ``auto_clip_pct`` — the clip percentage this measurement used,
      stored as the informational recipe param (decision P3).

    Nothing here runs at render time. Raises ValueError on a non-image,
    an empty image or a clip percentage outside 0..10.
    """
    if not isinstance(image, Image.Image):
        raise ValueError(f"suggest_params needs a PIL image, got {image!r}")
    if isinstance(clip_pct, bool) or not isinstance(clip_pct, (int, float)):
        raise ValueError(f"clip_pct must be a number, got {clip_pct!r}")
    clip = float(clip_pct)
    if not math.isfinite(clip) or clip < 0.0 or clip > 10.0:
        raise ValueError(f"clip_pct must be between 0 and 10, got {clip_pct!r}")
    luma = image if image.mode == "L" else image.convert("L")
    histogram = luma.histogram()[:256]
    total = sum(histogram)
    if total == 0:
        raise ValueError("suggest_params needs a non-empty image")
    low = _percentile_value(histogram, total, clip / 100.0)
    high = _percentile_value(histogram, total, 1.0 - clip / 100.0)
    shadow_lift = min(1.0, max(0.0, (128.0 - low) / 128.0 * 0.6))
    highlight_comp = min(1.0, max(0.0, (high - 128.0) / 127.0 * 0.5))

    return {
        "shadow_lift": round(shadow_lift, 2),
        "highlight_comp": round(highlight_comp, 2),
        "mask_size": _DEFAULT_MASK_SIZE,
        "auto_clip_pct": round(clip, 2),
    }
