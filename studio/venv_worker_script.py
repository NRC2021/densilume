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
             states the parity tolerance between the two. Only the mask
             blur and CLAHE see the whole image; the per-pixel float64
             work runs over strips of rows (issue #315).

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

``render`` copies the input's X/Y resolution and unit into the output, so a
deep file records the dpi of the file it was made from (issue #353; the app
stages its input with the source's dpi). An input without a resolution gives
tifffile's 1/1 no-unit default, which reads as no dpi, as before.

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

#: Rows per strip for ``adaptive_contrast``'s per-pixel float64 work
#: (issue #315). Each strip holds about a dozen float64 planes, some
#: three channels deep, so it is narrower than the app's 8-bit and
#: 32-bit strips (``studio/ops/_rows.STRIP_ROWS``, 512): at 24 MP, 128
#: rows peak at 0.54 GB where 512 rows peak at 0.85 GB, at the same speed.
_STRIP_ROWS = 128


def _strips(length):
    """Slices of at most ``_STRIP_ROWS`` covering ``range(length)``."""
    return [
        slice(start, min(start + _STRIP_ROWS, length))
        for start in range(0, length, _STRIP_ROWS)
    ]


def _box_blur(pixels, numpy, radius):
    """Separable box blur in float64, edge-clamped; returns a new array.

    Kept deliberately small: it exists to show that a value-generating step
    survives at 16/48 bits, not to reproduce any particular filter.
    """
    if not isinstance(radius, int) or isinstance(radius, bool) or radius < 1:
        raise ValueError(f"worker blur radius must be a positive integer, got {radius!r}")
    work = pixels.astype(numpy.float64)
    for axis in range(work.ndim):
        work = _box_blur_axis(work, numpy, radius, axis)
    return work


def _box_blur_axis(work, numpy, radius, axis):
    """One edge-clamped box pass of :func:`_box_blur` along ``axis``.

    Each output value depends only on the input values on its own line
    along ``axis``, so a block of whole lines blurs to the same values
    on its own as inside the full array (issue #315).
    """
    window = 2 * radius + 1
    n = work.shape[axis]
    pad = [(0, 0)] * work.ndim
    pad[axis] = (radius, radius)
    padded = numpy.pad(work, pad, mode="edge")
    cumulative = numpy.cumsum(padded, axis=axis, dtype=numpy.float64)
    del padded
    zero_shape = list(cumulative.shape)
    zero_shape[axis] = 1
    cumulative = numpy.concatenate(
        [numpy.zeros(zero_shape, dtype=numpy.float64), cumulative], axis=axis
    )
    high_index = [slice(None)] * work.ndim
    high_index[axis] = slice(window, window + n)
    low_index = [slice(None)] * work.ndim
    low_index[axis] = slice(0, n)
    return (cumulative[tuple(high_index)] - cumulative[tuple(low_index)]) / window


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
        **_resolution_of(tifffile, source),
    )
    return {"bits_per_sample": 16 if depth == "16" else [16, 16, 16]}


def _resolution_of(tifffile, input_path):
    """``imwrite`` keywords carrying INPUT's resolution (issue #353).

    The X/Y resolution rationals and the unit are copied as they are, as
    ``depth_venv_script.py`` (#208) and ``hdr_venv_script.py`` (#283) do;
    this file never imports either, so the helper is repeated here. Empty
    when the input records no resolution (tifffile then writes its default).
    """
    with tifffile.TiffFile(input_path) as tif:
        tags = tif.pages[0].tags
        x = tags.get("XResolution")
        y = tags.get("YResolution")
        if x is None or y is None:
            return {}
        unit = tags.get("ResolutionUnit")
        return {
            "resolution": (tuple(x.value), tuple(y.value)),
            "resolutionunit": int(unit.value) if unit is not None else 2,
        }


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

    ``luma`` is a 2-D array. The result is the same as three
    :func:`_box_blur` calls, without its full-size temporaries (issue
    #315): each vertical pass is :func:`_vertical_box_pass`, and each
    horizontal pass runs :func:`_box_blur_axis` over strips of whole
    rows (a row blurs the same on its own), written back in place.
    """
    window = int(round(math.sqrt(4.0 * sigma * sigma + 1.0)))
    if window % 2 == 0:
        window += 1
    radius = (window - 1) // 2
    if radius < 1:
        raise ValueError(f"worker blur radius must be a positive integer, got {radius!r}")
    work = luma.astype(numpy.float64)
    height = work.shape[0]
    for _ in range(3):
        _vertical_box_pass(work, numpy, radius)
        for rows in _strips(height):
            work[rows] = _box_blur_axis(work[rows], numpy, radius, 1)
    return work


def _vertical_box_pass(work, numpy, radius):
    """``work[:] = _box_blur_axis(work, numpy, radius, 0)``, in place.

    The same values with one full-size buffer instead of four: the
    edge-padded columns go straight into a buffer behind one row of
    zeros (what :func:`_box_blur_axis` concatenates), their running sum
    is taken in place (``numpy.cumsum`` with ``out``: the same
    sequential sum, no copy), and the differences are written back over
    ``work`` one strip of rows at a time (issue #315).
    """
    height = work.shape[0]
    window = 2 * radius + 1
    cumulative = numpy.empty((height + 2 * radius + 1,) + work.shape[1:], numpy.float64)
    cumulative[0] = 0.0
    cumulative[1 : radius + 1] = work[0]
    cumulative[radius + 1 : radius + 1 + height] = work
    cumulative[radius + 1 + height :] = work[-1]
    numpy.cumsum(cumulative[1:], axis=0, dtype=numpy.float64, out=cumulative[1:])
    for rows in _strips(height):
        work[rows] = (
            cumulative[rows.start + window : rows.stop + window]
            - cumulative[rows.start : rows.stop]
        ) / window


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
    if not (pixels.ndim == 2 or (pixels.ndim == 3 and pixels.shape[2] == 3)):
        raise ValueError(
            f"worker adaptive_contrast input must be HxW or HxWx3, got {pixels.shape}"
        )
    # Memory (issue #315): only the mask blur and CLAHE need the whole
    # image. Everything else works pixel by pixel, so it runs over strips
    # of ``_STRIP_ROWS`` rows and writes 8-bit results into whole-image
    # arrays: the same bytes as one whole-image pass, without a dozen
    # full-size float64 planes (about 3.5 GB at 24 MP).
    rows_of = _strips(pixels.shape[0])
    if pixels.ndim == 3:
        # The rounded luma is a whole number in 0..255, so uint8 holds it
        # exactly.
        luma = numpy.empty(pixels.shape[:2], dtype=numpy.uint8)
        for rows in rows_of:
            strip = pixels[rows]
            luma[rows] = numpy.rint(
                0.299 * strip[..., 0].astype(numpy.float64)
                + 0.587 * strip[..., 1].astype(numpy.float64)
                + 0.114 * strip[..., 2].astype(numpy.float64)
            )
    else:
        luma = pixels

    mask = _mask_blur(luma, float(mask_radius), numpy)
    out = numpy.empty_like(pixels)
    for rows in rows_of:
        strip = pixels[rows]
        shadow_gate, highlight_gate = _gate_tables(numpy, luma[rows].astype(numpy.float64))
        surround = mask[rows] / 255.0
        lift = shadow_lift * shadow_gate * (1.0 - surround) * _STRENGTH_SCALE
        compress = highlight_comp * highlight_gate * surround * _STRENGTH_SCALE
        # The same delta goes to every channel, so cap it per pixel: the
        # lift at 254 - max(channel), the compression at min(channel) - 1,
        # never below 0. No channel then reaches a clip it was not already
        # on, exactly as in studio/ops/adaptive_contrast.py's _tone.
        if pixels.ndim == 3:
            top = strip.max(axis=2).astype(numpy.float64)
            bottom = strip.min(axis=2).astype(numpy.float64)
        else:
            top = bottom = strip.astype(numpy.float64)
        delta = numpy.minimum(lift, numpy.maximum(254.0 - top, 0.0)) - numpy.minimum(
            compress, numpy.maximum(bottom - 1.0, 0.0)
        )
        if pixels.ndim == 3:
            adjusted = strip.astype(numpy.float64) + delta[..., numpy.newaxis]
        else:
            adjusted = strip.astype(numpy.float64) + delta
        out[rows] = numpy.clip(numpy.rint(adjusted), 0, 255).astype(numpy.uint8)
    del mask, luma

    backend = "mask"
    if local_contrast > 0.0:
        # cv2 is only needed here; a missing cv2 fails this request
        # honestly and the caller uses its labelled PIL fallback.
        import cv2

        clahe = cv2.createCLAHE(clipLimit=1.0 + 4.0 * local_contrast, tileGridSize=(8, 8))
        if out.ndim == 2:
            # CLAHE's tiles span the whole image; the blend is per pixel.
            enhanced = clahe.apply(out)
            for rows in rows_of:
                base = out[rows].astype(numpy.float64)
                blended = base + local_contrast * (enhanced[rows].astype(numpy.float64) - base)
                out[rows] = numpy.clip(numpy.rint(blended), 0, 255).astype(numpy.uint8)
        else:
            lab = cv2.cvtColor(out, cv2.COLOR_RGB2LAB)
            del out
            enhanced = clahe.apply(lab[..., 0])
            for rows in rows_of:
                base = lab[rows, :, 0].astype(numpy.float64)
                blended = base + local_contrast * (enhanced[rows].astype(numpy.float64) - base)
                lab[rows, :, 0] = numpy.clip(numpy.rint(blended), 0, 255).astype(numpy.uint8)
            del enhanced
            out = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
            del lab
            # Neutral in, neutral out. The 8-bit LAB round trip rounds
            # each channel on its own and can leave a grey pixel a level
            # off in one channel (a B&W picture gained faint colour, PR
            # #154 probe). Wherever the input pixel is grey (R == G == B),
            # all three output channels get one value: the rounded mean
            # of that pixel's three output channels.
            for rows in rows_of:
                strip = pixels[rows]
                neutral = (strip[..., 0] == strip[..., 1]) & (strip[..., 1] == strip[..., 2])
                if neutral.any():
                    result = out[rows]
                    mean = numpy.rint(result.astype(numpy.float64).mean(axis=2))
                    result[neutral] = mean.astype(numpy.uint8)[neutral][:, numpy.newaxis]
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
