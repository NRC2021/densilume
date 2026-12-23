"""Persistent filmscan-venv worker for high-bit recipe renders (issue #76).

Run BY ``/home/river/.venvs/filmscan/bin/python`` as a subprocess. The app
side is ``studio/venv_worker.py``. This file is standalone and NEVER imports
``studio``: numpy and tifffile stay outside the application process.

Protocol: one compact JSON object per stdin line, one JSON response per
stdout line. Images cross the process boundary as TIFF paths. Every request
has an integer ``id`` and an ``op``; responses echo the id and contain either
``{"ok": true, "result": ...}`` or ``{"ok": false, "error": ...}``.

Operations:
  ping    -> {"protocol": 1}
  render  -> apply one/three 256-entry float LUTs to an 8-bit TIFF and write
             16-bit grayscale (depth="16") or RGB (depth="48").
  adaptive_contrast -> shadow lift / highlight compression from a blurred
             luminance mask, with optional CLAHE on the LAB-L channel; writes
             an 8-bit TIFF with the input's channel count (a grey input
             pixel stays grey) and reports which
             stages ran ({"backend": "clahe"|"mask"}). The tone math mirrors
             ``studio/ops/adaptive_contrast.py``; ``tests/test_adaptive_contrast.py``
             states the parity tolerance between the two.

``render`` at depth "16" takes an optional ``grey_output`` flag. With it the
input is RGB and three tables are sent: each channel gets its own table and
the result is converted to grey only at the end, with the ITU-R 601 weights
Pillow's ``convert("L")`` uses. That is what "16-gray" means in
``studio/depth.py`` (an RGB render, then grey), so a per-channel recipe such
as white balance is not reduced to one channel's table (issue #156).

``render`` takes an optional ``spatial`` object. When present it runs before
the LUT lookup and is the only way this worker can produce more distinct
levels than its source: a pure per-channel lookup maps N distinct input
values to at most N distinct output values at any bit depth. A spatial step
computes weighted sums across pixels and lands between the source's own
steps, which a 16-bit write preserves and an 8-bit write rounds away. This
is a demonstration of the float path, not a port of ``studio.adjust``.

The output description must state that capture is 8-bit and deeper files are
upconverted. No request exception terminates the loop; startup import failures
exit 3, bad usage is reported per request, and only a real crash kills it.
"""

import json
import math
import sys

PROTOCOL = 1

#: ITU-R 601 luma weights, as Pillow's ``convert("L")`` applies them.
_GREY_WEIGHTS = (0.299, 0.587, 0.114)

#: Maximum levels a full-strength gate can add (shadow) or remove
#: (highlight). Mirrors ``_STRENGTH_SCALE`` in
#: ``studio/ops/adaptive_contrast.py``; this file never imports
#: ``studio``, so the constant is duplicated on purpose and the parity
#: test pins the two implementations together.
_STRENGTH_SCALE = 90.0


def _box_blur(pixels, numpy, radius):
    """Separable box blur in float64, edge-clamped; returns a new array.

    Kept deliberately small: it exists to show that a value-generating step
    survives at 16/48 bits, not to reproduce any particular filter.
    """
    if not isinstance(radius, int) or isinstance(radius, bool) or radius < 1:
        raise ValueError(f"worker blur radius must be a positive integer, got {radius!r}")
    window = 2 * radius + 1
    work = pixels.astype(numpy.float64)

    for axis in range(work.ndim):
        n = work.shape[axis]
        pad = [(0, 0)] * work.ndim
        pad[axis] = (radius, radius)
        padded = numpy.pad(work, pad, mode="edge")
        cumulative = numpy.cumsum(padded, axis=axis, dtype=numpy.float64)
        zero_shape = list(cumulative.shape)
        zero_shape[axis] = 1
        cumulative = numpy.concatenate(
            [numpy.zeros(zero_shape, dtype=numpy.float64), cumulative], axis=axis
        )
        high_index = [slice(None)] * work.ndim
        high_index[axis] = slice(window, window + n)
        low_index = [slice(None)] * work.ndim
        low_index[axis] = slice(0, n)
        work = (cumulative[tuple(high_index)] - cumulative[tuple(low_index)]) / window

    return work


def _render(request, numpy, tifffile):
    """Apply the app's fused float LUTs and write a 16-bit TIFF."""
    source = request["input"]
    target = request["output"]
    depth = request["depth"]
    description = request["description"]
    luts = request["luts"]
    if depth not in ("16", "48"):
        raise ValueError(f"worker depth must be '16' or '48', got {depth!r}")
    if not isinstance(description, str) or "Capture is 8-bit" not in description:
        raise ValueError("worker output description must state that capture is 8-bit")

    grey_output = request.get("grey_output", False)
    if not isinstance(grey_output, bool):
        raise ValueError(f"worker grey_output must be true or false, got {grey_output!r}")
    if grey_output and depth != "16":
        raise ValueError("worker grey_output is only valid at depth '16'")

    # ``channels`` is what the input and the tables carry; with grey_output a
    # three-channel render is reduced to one channel after the lookup.
    channels = 1 if depth == "16" and not grey_output else 3
    tables = numpy.asarray(luts, dtype=numpy.float64)
    if tables.shape != (channels, 256):
        raise ValueError(
            f"worker LUTs must have shape ({channels}, 256), got {tables.shape}"
        )
    if not numpy.isfinite(tables).all():
        raise ValueError("worker LUTs must contain only finite values")

    pixels = tifffile.imread(source)
    if pixels.dtype != numpy.uint8:
        raise ValueError(f"worker render input must be 8-bit, got {pixels.dtype}")
    expected_shape = "height x width" if channels == 1 else "height x width x 3"
    if (channels == 1 and pixels.ndim != 2) or (
        channels == 3 and (pixels.ndim != 3 or pixels.shape[2] != 3)
    ):
        raise ValueError(f"worker input shape must be {expected_shape}, got {pixels.shape}")

    # Optional value-generating step. See the module docstring: without it the
    # LUT lookup cannot exceed the source's distinct-value count.
    spatial = request.get("spatial")
    sample = pixels.astype(numpy.float64)
    if spatial is not None:
        if not isinstance(spatial, dict):
            raise ValueError("worker spatial must be an object with a blur radius")
        unknown = set(spatial) - {"blur_radius"}
        if unknown:
            raise ValueError(f"worker spatial has unknown keys: {sorted(unknown)}")
        if "blur_radius" in spatial:
            sample = _box_blur(sample, numpy, spatial["blur_radius"])

    # The tables are sampled by linear interpolation at the *float* sample, not
    # rounded to an integer index first: rounding here would discard exactly the
    # intermediate values the spatial step produced and the deeper output is
    # meant to preserve. Identity tables are special-cased so a pure LUT run
    # stays a precise passthrough of the source values.
    def _sample(table, values):
        clipped = numpy.clip(values, 0.0, 255.0)
        lower = numpy.clip(numpy.floor(clipped), 0, 255).astype(numpy.int64)
        upper = numpy.minimum(lower + 1, 255)
        fraction = clipped - lower
        return table[lower] * (1.0 - fraction) + table[upper] * fraction

    if channels == 1:
        mapped = _sample(tables[0], sample)
    else:
        mapped = numpy.stack(
            [_sample(tables[channel], sample[..., channel]) for channel in range(3)],
            axis=-1,
        )
    if grey_output:
        # Grey last, as depth.py's "16-gray" does after an 8-bit render. The
        # channels are clipped first, exactly as an 8-bit RGB write would.
        clipped = numpy.clip(mapped, 0.0, 255.0)
        mapped = sum(
            weight * clipped[..., channel]
            for channel, weight in enumerate(_GREY_WEIGHTS)
        )
    widened = numpy.rint(numpy.clip(mapped, 0.0, 255.0) * 257.0).astype(
        numpy.uint16
    )
    # ``shaped=False`` keeps tifffile from appending its own JSON shape block as
    # a second tag 270: with two ImageDescription entries a reader sees whichever
    # it happens to pick, which can hide the honest capture note. The shape is
    # already carried by the standard tags, so nothing is lost. ``photometric``
    # is spelled out like heal_venv_script.py's write, so the tag never depends
    # on tifffile guessing it from the array (PR #154 probe).
    tifffile.imwrite(
        target,
        widened,
        description=description,
        shaped=False,
        photometric="rgb" if widened.ndim == 3 else "minisblack",
    )
    return {"bits_per_sample": 16 if depth == "16" else [16, 16, 16]}


def _unit_param(request, name):
    """A finite 0..1 request number; raises ValueError otherwise."""
    value = request.get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"worker {name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 1.0:
        raise ValueError(f"worker {name} must be between 0 and 1, got {value!r}")
    return number


def _gate_tables(numpy, luma):
    """The squared tone gates, float64, matching studio/ops/adaptive_contrast.py."""
    t = luma / 255.0
    shadow = numpy.where(t < 0.5, (1.0 - 2.0 * t) ** 2, 0.0)
    highlight = numpy.where(t > 0.5, (2.0 * t - 1.0) ** 2, 0.0)
    return shadow, highlight


def _mask_blur(luma, sigma, numpy):
    """Three edge-clamped box passes approximating a Gaussian of sigma ``sigma``.

    The box width is the standard n=3 match ``b = sqrt(4*sigma^2 + 1)``.
    Pillow's own GaussianBlur is also a box approximation but not the
    same one, so the two paths agree only within the tolerance the
    parity test states.
    """
    window = int(round(math.sqrt(4.0 * sigma * sigma + 1.0)))
    if window % 2 == 0:
        window += 1
    radius = (window - 1) // 2
    work = luma
    for _ in range(3):
        work = _box_blur(work, numpy, radius)
    return work


def _adaptive_contrast(request, numpy, tifffile):
    """Shadow lift / highlight compression (+ optional CLAHE); 8-bit in, 8-bit out."""
    allowed = {
        "id",
        "op",
        "input",
        "output",
        "shadow_lift",
        "highlight_comp",
        "mask_radius",
        "local_contrast",
    }
    unknown = set(request) - allowed
    if unknown:
        raise ValueError(f"worker adaptive_contrast has unknown keys: {sorted(unknown)}")
    source = request["input"]
    target = request["output"]
    shadow_lift = _unit_param(request, "shadow_lift")
    highlight_comp = _unit_param(request, "highlight_comp")
    local_contrast = _unit_param(request, "local_contrast")
    # The blur radius in PIXELS for this image: the caller converts the
    # recipe's mask_size (percent of the long edge) for the image it sends.
    mask_radius = request.get("mask_radius")
    if (
        isinstance(mask_radius, bool)
        or not isinstance(mask_radius, (int, float))
        or not math.isfinite(float(mask_radius))
        or mask_radius < 1
        or mask_radius > 100000
    ):
        raise ValueError(
            f"worker mask_radius must be a pixel radius in 1..100000, got {mask_radius!r}"
        )

    pixels = tifffile.imread(source)
    if pixels.dtype != numpy.uint8:
        raise ValueError(f"worker adaptive_contrast input must be 8-bit, got {pixels.dtype}")
    if pixels.ndim == 3 and pixels.shape[2] == 3:
        luma = numpy.rint(
            0.299 * pixels[..., 0].astype(numpy.float64)
            + 0.587 * pixels[..., 1].astype(numpy.float64)
            + 0.114 * pixels[..., 2].astype(numpy.float64)
        )
    elif pixels.ndim == 2:
        luma = pixels.astype(numpy.float64)
    else:
        raise ValueError(
            f"worker adaptive_contrast input must be HxW or HxWx3, got {pixels.shape}"
        )

    mask = _mask_blur(luma, float(mask_radius), numpy)
    shadow_gate, highlight_gate = _gate_tables(numpy, luma)
    surround = mask / 255.0
    lift = shadow_lift * shadow_gate * (1.0 - surround) * _STRENGTH_SCALE
    compress = highlight_comp * highlight_gate * surround * _STRENGTH_SCALE
    # The same delta goes to every channel, so cap it per pixel: the lift
    # at 254 - max(channel), the compression at min(channel) - 1, never
    # below 0. No channel then reaches a clip it was not already on,
    # exactly as in studio/ops/adaptive_contrast.py's _tone.
    if pixels.ndim == 3:
        top = pixels.max(axis=2).astype(numpy.float64)
        bottom = pixels.min(axis=2).astype(numpy.float64)
    else:
        top = bottom = pixels.astype(numpy.float64)
    delta = numpy.minimum(lift, numpy.maximum(254.0 - top, 0.0)) - numpy.minimum(
        compress, numpy.maximum(bottom - 1.0, 0.0)
    )
    if pixels.ndim == 3:
        adjusted = pixels.astype(numpy.float64) + delta[..., numpy.newaxis]
    else:
        adjusted = pixels.astype(numpy.float64) + delta
    out = numpy.clip(numpy.rint(adjusted), 0, 255).astype(numpy.uint8)

    backend = "mask"
    if local_contrast > 0.0:
        # cv2 is only needed here; a missing cv2 fails this request
        # honestly and the caller uses its labelled PIL fallback.
        import cv2

        if out.ndim == 2:
            base = out.astype(numpy.float64)
            enhanced = cv2.createCLAHE(
                clipLimit=1.0 + 4.0 * local_contrast, tileGridSize=(8, 8)
            ).apply(out).astype(numpy.float64)
            blended = base + local_contrast * (enhanced - base)
            out = numpy.clip(numpy.rint(blended), 0, 255).astype(numpy.uint8)
        else:
            lab = cv2.cvtColor(out, cv2.COLOR_RGB2LAB)
            base = lab[..., 0].astype(numpy.float64)
            enhanced = cv2.createCLAHE(
                clipLimit=1.0 + 4.0 * local_contrast, tileGridSize=(8, 8)
            ).apply(lab[..., 0]).astype(numpy.float64)
            blended = base + local_contrast * (enhanced - base)
            lab[..., 0] = numpy.clip(numpy.rint(blended), 0, 255).astype(numpy.uint8)
            out = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
            # Neutral in, neutral out. The 8-bit LAB round trip rounds
            # each channel on its own and can leave a grey pixel a level
            # off in one channel (a B&W picture gained faint colour, PR
            # #154 probe). Wherever the input pixel is grey (R == G == B),
            # all three output channels get one value: the rounded mean
            # of that pixel's three output channels.
            neutral = (pixels[..., 0] == pixels[..., 1]) & (
                pixels[..., 1] == pixels[..., 2]
            )
            if neutral.any():
                mean = numpy.rint(out.astype(numpy.float64).mean(axis=2))
                out[neutral] = mean.astype(numpy.uint8)[neutral][:, numpy.newaxis]
        backend = "clahe"

    # ``photometric`` spelled out, as heal_venv_script.py writes: the tag
    # must not depend on tifffile guessing it from the array (PR #154 probe).
    tifffile.imwrite(
        target,
        out,
        shaped=False,
        photometric="rgb" if out.ndim == 3 else "minisblack",
    )
    return {"backend": backend}


def _handle(request, numpy, tifffile):
    if not isinstance(request, dict):
        raise ValueError("worker request must be a JSON object")
    operation = request.get("op")
    if operation == "ping":
        return {"protocol": PROTOCOL}
    if operation == "render":
        return _render(request, numpy, tifffile)
    if operation == "adaptive_contrast":
        return _adaptive_contrast(request, numpy, tifffile)
    raise ValueError(f"unknown worker operation {operation!r}")


def main() -> int:
    try:
        import numpy
        import tifffile
    except ImportError as exc:
        print(f"filmscan venv is missing a required module: {exc}", file=sys.stderr)
        return 3

    for line in sys.stdin:
        if not line.strip():
            continue
        request_id = None
        try:
            request = json.loads(line)
            if isinstance(request, dict):
                request_id = request.get("id")
            result = _handle(request, numpy, tifffile)
            response = {"id": request_id, "ok": True, "result": result}
        except Exception as exc:
            response = {
                "id": request_id,
                "ok": False,
                "error": str(exc) or repr(exc),
            }
        try:
            text = json.dumps(response, separators=(",", ":"), allow_nan=False)
            sys.stdout.write(text + "\n")
            sys.stdout.flush()
        except (BrokenPipeError, ValueError):
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
