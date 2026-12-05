"""Edit op ``adaptive_contrast``: shadow lift, highlight compression,
local contrast (issue #85, PAR-18).

The tone stage is a spatial op driven by a large-radius blurred
luminance mask (Pillow only): dark pixels in a dark neighbourhood are
lifted, bright pixels in a bright neighbourhood are compressed, and
midtones are left alone (both gates are squared and zero at the
midpoint). Because it is spatial it declares no ``lut()`` and breaks a
fused LUT run.

``local_contrast > 0`` optionally runs CLAHE on the LAB-L channel
through the persistent filmscan-venv worker (``studio/venv_worker.py``);
any failure falls back to an in-process large-radius unsharp on the
luminance, and the panel labels which path runs — the fallback is
never silent (issue #85: "The PIL fallback is labelled").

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

Issue: https://github.com/NRC2021/densilume/issues/85
"""

import math
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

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
    add and one subtract pass; each intermediate clamp is therefore
    exactly the clamp the final value would get anyway.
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
    channels = []
    for channel in image.split():
        if delta_pos is not None:
            channel = ImageChops.add(channel, delta_pos)
        if delta_neg is not None:
            channel = ImageChops.subtract(channel, delta_neg)
        channels.append(channel)
    return Image.merge("RGB", channels)


def _pil_local_contrast(image, p):
    """Labelled in-process fallback: large-radius unsharp on luminance.

    This is an approximation of the venv's CLAHE, not the same
    algorithm; the UI labels it (``FALLBACK_NOTE`` in
    ``studio/ui/tools/adaptive_contrast_panel.py``). Parity between the
    paths is only claimed where both run the same tone math (decision
    in ``tests/test_adaptive_contrast.py``).
    """
    strength = p["local_contrast"]
    radius = mask_radius_px(image.size, p["mask_size"])
    amount = min(10.0, 4.0 * strength)
    work = image if image.mode in ("L", "RGB") else image.convert("RGB")
    return work.filter(
        ImageFilter.UnsharpMask(
            radius=radius,
            percent=int(round(amount * 100.0)),
            threshold=0,
        )
    )


def _venv_apply(image, p):
    """Run the whole op through the filmscan venv; None on any failure.

    Exchanges one 8-bit TIFF with ``studio/venv_worker.py``'s persistent
    worker. A missing venv, a crashed worker or a bad round-trip all
    come back as None so the caller uses its PIL path instead — the
    same honest-fallback pattern as ``studio/render.render_file``.
    """
    from .. import venv_worker

    try:
        with tempfile.TemporaryDirectory(prefix="densilume-adaptive-") as tmp:
            source = Path(tmp) / "in.tiff"
            target = Path(tmp) / "out.tiff"
            image.save(str(source), format="TIFF")
            venv_worker.request(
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
    return result


def apply_pil(image, params):
    """Apply the op to a NEW image; the input is never touched.

    Identity returns a plain copy (same mode, same bytes). With
    ``local_contrast > 0`` the whole op first tries the filmscan venv
    (CLAHE); any failure falls back to the in-process path, which the
    panel labels.
    """
    p = validate(params)
    if (
        p["shadow_lift"] == 0.0
        and p["highlight_comp"] == 0.0
        and p["local_contrast"] == 0.0
    ):
        return image.copy()
    work = image if image.mode in ("L", "RGB") else image.convert("RGB")
    if p["local_contrast"] > 0.0:
        remote = _venv_apply(work, p)
        if remote is not None:
            return remote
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
