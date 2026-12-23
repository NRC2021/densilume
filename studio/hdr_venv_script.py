#!/usr/bin/env python3
"""Alignment + merge worker for studio/hdr.py (GitHub issue #34).

Standalone script executed BY the filmscan venv interpreter
(``/home/river/.venvs/filmscan/bin/python`` — numpy 2.5, cv2 5.1,
tifffile). It is NEVER imported by studio code: ``studio/hdr.py``
runs it via subprocess. It never imports studio.

Command line (see studio/hdr.py for the parent-side contract):

    hdr_venv_script.py align REFERENCE MOVING OUTPUT
    hdr_venv_script.py merge OUTPUT [--ref INDEX] INPUT INPUT [INPUT ...]
    hdr_venv_script.py average OUTPUT [--ref INDEX] [--mode MODE]
            INPUT INPUT [INPUT ...]
    hdr_venv_script.py average-deep OUTPUT --depth DEPTH [--ref INDEX]
            INPUT INPUT [INPUT ...]

Protocol: the machine-readable JSON report is the LAST non-empty
STDOUT line; human chatter, cv2 errors and warnings go to STDERR so
they can never break the parent's JSON parse. Exit codes: 0 success,
2 usage error, 4 processing failure (message on stderr, no stdout
JSON).

Alignment: ``cv2.findTransformECC`` with MOTION_EUCLIDEAN on
grayscale copies downscaled to ≤ ``ANALYSIS_LONG_EDGE`` px on the
long edge, ≤ ``ECC_MAX_ITERATIONS`` per pyramid level (levels halve
down to ``PYRAMID_MIN_EDGE`` px; each level initializes the next
with the scaled previous estimate). The recovered warp is scaled to
FULL resolution and the full-resolution moving image is warped onto
the reference (``warpAffine`` + ``WARP_INVERSE_MAP``). On ECC
non-convergence the script falls back inside itself: a
translation-only phase-correlation search (sign self-checked) at
the coarsest level, and ``converged: false`` is reported honestly.

Conventions (asserted by tests/test_hdr.py):
- ``dx``/``dy`` are the CONTENT displacement of the moving image
  relative to the reference, in full-resolution pixels:
  ``moving(x, y) ≈ reference(x - dx, y - dy)`` — exactly the ECC
  warp's translation column.
- ``alpha`` is the moving image's rotation relative to the
  reference, in radians, positive matching PIL's counter-clockwise
  ``rotate()``.

Merge: every pass is aligned to the reference pass (ECC as above),
then blended per pixel with weights ``w = 1 - |2*(v/255) - 1|``
(weight 1 at mid-range, 0 at clipped ends — clipped pixels
contribute nothing), each weight map Gaussian-smoothed
(σ = ``BLUR_SIGMA`` px) so the selection has no seams, combined as
``Σ w·v / (Σ w + 1e-6)`` per channel, written as an 8-bit RGB TIFF
whose ImageDescription records the pass count. Where every pass
clips the same pixel (Σw < ``WEIGHT_FLOOR``) the blend would
collapse to 0/ε = black — a value no pass measured — so the
unweighted pass mean is written there instead. ``rms_between_passes``
in the report is the RMS of the grayscale difference between the
RAW first two passes BEFORE alignment.

Average (issue #106, noise reduction by averaging N passes): every
pass is aligned to the reference pass with the SAME
``align_to_reference`` registration as merge (never a new
implementation), then merged per pixel by mean (``np.mean``) or
median (``np.median``) over the pass stack. The JSON report carries
``mode``, ``pass_count``, ``alignments`` (one record per pass:
``index``/``dx``/``dy``/``method``/``converged``; the reference pass
records ``method: "reference"`` and zero shift, aligned passes record
``method: "venv-ecc"``), ``noise_single_pass`` (mean per-channel
stddev of ``pass_i − pass_j`` over the aligned pass pairs, divided by
√2) and ``noise_expected_merged`` (``noise_single_pass / √N``).

Average-deep (issue #336): the same N passes, aligned with the SAME
``align_to_reference`` registration, written as ONE 16-bit file that
keeps the precision the mean measured — the 8-bit ``average`` file
rounds it away. Each 16-bit value is ``round(S × 257 / N)`` (half to
even, exact integer arithmetic), where ``S`` is the per-pixel sum of
the N aligned 8-bit passes: a pixel all N passes agree on lands on
``v × 257``, exactly where ``depth_venv_script.py``'s upconversion
puts it. ``--depth 16-gray`` writes 16-bit grey from the per-pass
grey values (Pillow's ``convert("L")`` weights, rounded per pass, so
identical passes give exactly today's grey file); ``48-rgb`` writes
16-bit RGB and ``64-rgba`` adds an opaque alpha. The passes are
accumulated into ONE running integer sum — never N full arrays — and
the description (``AVERAGED_DEEP_DESCRIPTION``, kept in sync with
``studio.hdr``) says the file was averaged from N 8-bit passes. The
JSON report carries ``depth``, ``pass_count`` and ``alignments``.

Issue: https://github.com/NRC2021/densilume/issues/34
Issue: https://github.com/NRC2021/densilume/issues/336
"""

import json
import math
import os
import sys

import cv2 as cv
import numpy as np
import tifffile

#: Analysis images are capped at this long edge before ECC.
ANALYSIS_LONG_EDGE = 1000

#: Pyramid levels halve down to this long edge (coarser guesses
#: widen ECC's convergence basin cheaply).
PYRAMID_MIN_EDGE = 200

#: ECC termination: ≤ this many iterations per level.
ECC_MAX_ITERATIONS = 100

#: ECC termination: correlation-increment epsilon.
ECC_EPSILON = 1e-5

#: ECC internal Gaussian pre-filter size (OpenCV's default).
ECC_GAUSS_FILTER_SIZE = 5

#: Weight-map smoothing, in px (spec: σ ≈ 5-8).
BLUR_SIGMA = 8.0

#: Σw below this (0..1 units) ⇒ every pass clipped the pixel.
WEIGHT_FLOOR = 0.02

#: Smallest long edge ECC is attempted on; below this the honest
#: answer is identity + converged=False.
MIN_WORKING_EDGE = 64

#: Output depths ``average-deep`` writes (issue #336): the
#: ``studio.depth`` ids, so the caller passes its own id through.
DEEP_DEPTHS = ("16-gray", "48-rgb", "64-rgba")

#: 8-bit v widened to 16-bit: v * 257 maps 0..255 onto 0..65535 (the
#: same factor as ``depth_venv_script.WIDEN_FACTOR``).
WIDEN_FACTOR = 257

#: Alpha of a 64-bit RGBA output: fully opaque.
ALPHA_OPAQUE = 65535

#: Pillow's ``convert("L")`` integer luma weights (sum 65536), so a
#: 16-gray file made here matches the one ``studio.depth`` makes.
LUMA_WEIGHTS = (19595, 38470, 7471)

#: Rows per block when the running sum becomes 16-bit values: bounds
#: the temporary arrays on a large scan.
DEEP_ROW_BLOCK = 256

#: ImageDescription of an ``average-deep`` file (issue #336). Must stay
#: in sync with ``studio.hdr.AVERAGED_DEEP_DESCRIPTION``. Honest
#: labelling (ADR-0006): averaged from N 8-bit passes, never a 16-bit
#: capture.
AVERAGED_DEEP_DESCRIPTION = (
    "Averaged from {count} aligned 8-bit passes (mean, Densilume "
    "Studio). Capture is 8-bit (verified V550/epkowa limit); the extra "
    "precision comes from averaging the passes after the scan."
)

USAGE = (
    "usage: hdr_venv_script.py align REFERENCE MOVING OUTPUT\n"
    "       hdr_venv_script.py merge OUTPUT [--ref INDEX] "
    "INPUT INPUT [INPUT ...]\n"
    "       hdr_venv_script.py average OUTPUT [--ref INDEX] [--mode MODE] "
    "INPUT INPUT [INPUT ...]\n"
    "       hdr_venv_script.py average-deep OUTPUT --depth DEPTH "
    "[--ref INDEX] INPUT INPUT [INPUT ...]"
)


def log(message):
    """Human chatter goes to stderr, never stdout."""
    print(message, file=sys.stderr)


# --- image loading ------------------------------------------------------


def load_rgb(path):
    """Read a TIFF as a (H, W, 3) uint8 RGB array; raises on junk."""
    array = np.asarray(tifffile.imread(str(path)))
    if array.ndim == 2:
        array = np.repeat(array[:, :, None], 3, axis=2)
    elif array.ndim == 3 and array.shape[2] == 1:
        array = np.repeat(array, 3, axis=2)
    elif array.ndim == 3 and array.shape[2] == 4:
        array = array[:, :, :3]
    elif array.ndim == 3 and array.shape[2] == 3:
        pass
    else:
        raise ValueError(f"unsupported image shape {array.shape}")
    if array.dtype != np.uint8:
        if np.issubdtype(array.dtype, np.integer):
            shift = max(0, (np.dtype(array.dtype).itemsize - 1) * 8)
            array = (array >> shift).astype(np.uint8)
        else:
            array = np.clip(np.rint(array), 0, 255).astype(np.uint8)
    return np.ascontiguousarray(array)


def to_gray(rgb):
    """Float32 grayscale in 0..1 for ECC."""
    return cv.cvtColor(rgb, cv.COLOR_RGB2GRAY).astype(np.float32) / 255.0


# --- alignment ----------------------------------------------------------


def _level_sizes(long_edge):
    """Pyramid long edges, fine first (e.g. 1000 → [1000, 500, 250])."""
    sizes = []
    size = min(long_edge, ANALYSIS_LONG_EDGE)
    while True:
        sizes.append(size)
        if size // 2 < PYRAMID_MIN_EDGE:
            break
        size //= 2
    return sizes


def _resize_gray(gray, long_edge):
    """Scale a gray image so its long edge is ``long_edge`` px."""
    height, width = gray.shape
    if max(height, width) == long_edge:
        return gray
    scale = long_edge / max(height, width)
    return cv.resize(
        gray,
        (max(1, round(width * scale)), max(1, round(height * scale))),
        interpolation=cv.INTER_AREA,
    )


def _scale_warp(warp, ratio):
    """Scale a Euclidean warp's translation by ``ratio`` (rotation is
    scale-invariant). Used both level-to-level and analysis→full."""
    scaled = warp.copy()
    scaled[0, 2] *= ratio
    scaled[1, 2] *= ratio
    return scaled


def _phase_translation(reference_gray, moving_gray):
    """Translation-only fallback: phase correlation + sign self-check.

    ``cv2.phaseCorrelate(reference, moving)`` returns the moving
    image's content shift; the sign is verified by scoring both
    candidates with a mean-abs-diff comparison, so a convention
    surprise can never silently invert the alignment.
    """
    identity = np.eye(2, 3, dtype=np.float64)
    try:
        (shift_x, shift_y), _response = cv.phaseCorrelate(
            reference_gray, moving_gray
        )
    except cv.error as exc:
        log(f"phase correlation failed: {exc}")
        return identity
    height, width = reference_gray.shape
    best = None
    for sign in (1.0, -1.0):
        trial = np.array(
            [[1.0, 0.0, sign * float(shift_x)],
             [0.0, 1.0, sign * float(shift_y)]],
            dtype=np.float32,
        )
        shifted = cv.warpAffine(
            moving_gray, trial, (width, height),
            flags=cv.INTER_LINEAR + cv.WARP_INVERSE_MAP,
        )
        score = float(np.mean(np.abs(shifted - reference_gray)))
        if best is None or score < best[0]:
            best = (score, trial)
    return best[1].astype(np.float64)


def align_to_reference(reference_rgb, moving_rgb):
    """Estimate the FULL-RESOLUTION Euclidean warp of moving onto reference.

    Returns ``(warp, converged)`` where ``warp`` is a 2×3 float64
    matrix in the WARP_INVERSE_MAP convention (its translation
    column is the moving image's content displacement in
    full-resolution pixels) and ``converged`` reflects the FINEST
    pyramid level's ECC run.
    """
    reference_gray = to_gray(reference_rgb)
    moving_gray = to_gray(moving_rgb)
    if reference_gray.shape != moving_gray.shape:
        raise ValueError(
            f"pass sizes differ: {reference_gray.shape} vs "
            f"{moving_gray.shape}"
        )
    height, width = reference_gray.shape
    long_edge = max(height, width)
    if long_edge < MIN_WORKING_EDGE:
        return np.eye(2, 3, dtype=np.float64), False

    full_scale = long_edge / min(long_edge, ANALYSIS_LONG_EDGE)
    criteria = (
        cv.TERM_CRITERIA_EPS | cv.TERM_CRITERIA_COUNT,
        ECC_MAX_ITERATIONS,
        ECC_EPSILON,
    )
    levels = list(reversed(_level_sizes(long_edge)))
    warp = np.eye(2, 3, dtype=np.float64)
    converged = False
    previous_size = None
    for size in levels:
        if previous_size is not None:
            warp = _scale_warp(warp, size / previous_size)
        previous_size = size
        reference_level = _resize_gray(reference_gray, size)
        moving_level = _resize_gray(moving_gray, size)
        try:
            _, found = cv.findTransformECC(
                reference_level,
                moving_level,
                warp.astype(np.float32),
                cv.MOTION_EUCLIDEAN,
                criteria,
                None,
                ECC_GAUSS_FILTER_SIZE,
            )
            warp = found.astype(np.float64)
            converged = True
        except cv.error as exc:
            converged = False
            log(f"ECC did not converge at {size}px: {exc}")
            if size == levels[0]:
                # Coarsest level failed from an identity guess: a
                # translation-only phase search is the honest fallback.
                warp = _phase_translation(reference_level, moving_level)
            # Otherwise keep the coarser estimate and let the next
            # level try to improve on it.
    return _scale_warp(warp, full_scale), converged


def apply_warp(moving_rgb, warp, width, height):
    """Warp the moving image onto the reference frame."""
    return cv.warpAffine(
        moving_rgb,
        warp.astype(np.float32),
        (width, height),
        flags=cv.INTER_LINEAR + cv.WARP_INVERSE_MAP,
    )


def warp_report(warp):
    """(dx, dy, alpha) of a Euclidean warp in its own pixel scale."""
    dx = float(warp[0, 2])
    dy = float(warp[1, 2])
    # ECC's EUCLIDEAN layout is [[cos, sin, tx], [-sin, cos, ty]]:
    # m01 = sin(rotation of the moving image, PIL-CCW positive).
    alpha = math.atan2(float(warp[0, 1]), float(warp[0, 0]))
    return dx, dy, alpha


# --- merge --------------------------------------------------------------


def closeness_weights(aligned_rgb):
    """Per-pixel exposure-trust weights in [0, 1], Gaussian-smoothed.

    ``w = 1 - |2*(v/255) - 1|`` per channel, averaged over channels:
    weight 1 at mid-range, 0 at the clipped ends. σ = BLUR_SIGMA
    smoothing avoids hard seams between pass selections.
    """
    values = aligned_rgb.astype(np.float32) / 255.0
    closeness = 1.0 - np.abs(2.0 * values - 1.0)
    weights = closeness.mean(axis=2)
    return cv.GaussianBlur(weights, (0, 0), BLUR_SIGMA)


def blend_passes(aligned_passes):
    """Σ w·v / (Σ w + 1e-6) per channel, with an all-clipped guard.

    Where every pass clips the same pixel (Σw < WEIGHT_FLOOR) the
    blend would collapse to 0/ε = black — a value no pass measured —
    so the unweighted pass mean is used there instead.
    """
    stack = np.stack(aligned_passes).astype(np.float32)
    weight_stack = np.stack(
        [closeness_weights(p) for p in aligned_passes]
    )
    numerator = (stack * weight_stack[..., None]).sum(axis=0)
    denominator = weight_stack.sum(axis=0)
    merged = numerator / (denominator[..., None] + 1e-6)
    low = denominator < WEIGHT_FLOOR
    if low.any():
        merged[low] = stack.mean(axis=0)[low]
    return np.clip(np.rint(merged), 0, 255).astype(np.uint8)


def rms_between_passes(first_rgb, second_rgb):
    """RMS (0-255 units) of the grayscale difference of two RAW passes."""
    first = cv.cvtColor(first_rgb, cv.COLOR_RGB2GRAY).astype(np.float32)
    second = cv.cvtColor(second_rgb, cv.COLOR_RGB2GRAY).astype(np.float32)
    return float(np.sqrt(np.mean((first - second) ** 2)))


def average_passes(aligned_passes, mode):
    """Per-pixel mean or median over the aligned pass stack, 8-bit RGB.

    ``mode`` is ``"mean"`` (``np.mean`` over the stack) or ``"median"``
    (``np.median``); anything else is a usage error (ValueError).
    """
    if mode not in ("mean", "median"):
        raise ValueError(f"unknown average mode {mode!r}")
    stack = np.stack(aligned_passes).astype(np.float32)
    if mode == "median":
        merged = np.median(stack, axis=0)
    else:
        merged = stack.mean(axis=0)
    return np.clip(np.rint(merged), 0, 255).astype(np.uint8)


def noise_single_pass(aligned_passes):
    """Estimated noise σ of one pass from the aligned passes.

    Mean over aligned pass pairs and channels of the stddev of
    ``pass_i − pass_j``, divided by √2 (two independent passes each
    carrying noise σ differ with stddev σ·√2).
    """
    total = 0.0
    samples = 0
    for first in range(len(aligned_passes)):
        for second in range(first + 1, len(aligned_passes)):
            difference = (
                aligned_passes[first].astype(np.float32)
                - aligned_passes[second].astype(np.float32)
            )
            total += float(difference.std(axis=(0, 1)).mean())
            samples += 1
    if not samples:
        return 0.0
    return (total / samples) / math.sqrt(2.0)


# --- commands -----------------------------------------------------------


def _pass_report(index, warp, converged):
    dx, dy, alpha = warp_report(warp)
    return {
        "index": index,
        "dx": round(dx, 4),
        "dy": round(dy, 4),
        "alpha": round(alpha, 6),
        "converged": bool(converged),
    }


def cmd_align(reference_path, moving_path, output_path):
    """Align MOVING onto REFERENCE; write the warped TIFF to OUTPUT."""
    reference = load_rgb(reference_path)
    moving = load_rgb(moving_path)
    if reference.shape != moving.shape:
        raise ValueError(
            f"pass sizes differ: {reference.shape[:2]} vs "
            f"{moving.shape[:2]}"
        )
    height, width = reference.shape[:2]
    warp, converged = align_to_reference(reference, moving)
    aligned = apply_warp(moving, warp, width, height)
    _ensure_parent(output_path)
    tifffile.imwrite(str(output_path), aligned, **_resolution_of(reference_path))
    dx, dy, alpha = warp_report(warp)
    print(json.dumps({
        "dx": round(dx, 4),
        "dy": round(dy, 4),
        "alpha": round(alpha, 6),
        "converged": bool(converged),
    }))


def cmd_merge(output_path, ref_index, input_paths):
    """Align every pass onto the reference pass and blend into OUTPUT."""
    passes = [load_rgb(path) for path in input_paths]
    shape = passes[0].shape
    if any(p.shape != shape for p in passes):
        raise ValueError("passes differ in size; merge needs a common frame")
    if not 0 <= ref_index < len(passes):
        raise ValueError(f"--ref index {ref_index} out of range")
    reference = passes[ref_index]
    height, width = shape[:2]

    aligned = [None] * len(passes)
    aligned[ref_index] = reference
    pass_reports = []
    all_converged = True
    for index in range(len(passes)):
        if index == ref_index:
            pass_reports.append(_pass_report(
                index, np.eye(2, 3, dtype=np.float64), True
            ))
            continue
        warp, converged = align_to_reference(reference, passes[index])
        all_converged = all_converged and converged
        aligned[index] = apply_warp(passes[index], warp, width, height)
        pass_reports.append(_pass_report(index, warp, converged))

    merged = blend_passes(aligned)
    _ensure_parent(output_path)
    # metadata=None keeps tifffile's own JSON out of ImageDescription,
    # so the tag carries the human-readable merge provenance (the
    # default would overwrite the description with {"shape": ...}).
    tifffile.imwrite(
        str(output_path),
        merged,
        description=(
            f"Merged from {len(passes)} aligned passes "
            f"(Densilume Studio)"
        ),
        metadata=None,
        **_resolution_of(input_paths[ref_index]),
    )
    print(json.dumps({
        "passes": pass_reports,
        "rms_between_passes": round(
            rms_between_passes(passes[0], passes[1]), 4
        ),
        "converged": bool(all_converged),
        "reference_index": ref_index,
    }))


def _average_report(index, method, warp, converged):
    """One ``alignments`` record: shift/rotation + method, rounded."""
    if warp is None:
        return {
            "index": index,
            "dx": 0.0,
            "dy": 0.0,
            "method": "reference",
            "converged": True,
        }
    dx, dy, _alpha = warp_report(warp)
    return {
        "index": index,
        "dx": round(dx, 4),
        "dy": round(dy, 4),
        "method": method,
        "converged": bool(converged),
    }


def cmd_average(output_path, ref_index, input_paths, mode):
    """Align every pass onto the reference, average by mean/median.

    Reuses ``align_to_reference`` — the SAME registration cmd_merge
    and cmd_align use (issue #106: alignment reuses the existing code).
    """
    passes = [load_rgb(path) for path in input_paths]
    shape = passes[0].shape
    if any(p.shape != shape for p in passes):
        raise ValueError("passes differ in size; merge needs a common frame")
    if not 0 <= ref_index < len(passes):
        raise ValueError(f"--ref index {ref_index} out of range")
    reference = passes[ref_index]
    height, width = shape[:2]

    aligned = [None] * len(passes)
    aligned[ref_index] = reference
    alignment_reports = []
    for index in range(len(passes)):
        if index == ref_index:
            alignment_reports.append(_average_report(index, None, None, True))
            continue
        warp, converged = align_to_reference(reference, passes[index])
        aligned[index] = apply_warp(passes[index], warp, width, height)
        alignment_reports.append(
            _average_report(index, "venv-ecc", warp, converged)
        )

    merged = average_passes(aligned, mode)
    noise = noise_single_pass(aligned)
    _ensure_parent(output_path)
    # metadata=None keeps tifffile's own JSON out of ImageDescription.
    tifffile.imwrite(
        str(output_path),
        merged,
        description=(
            f"Averaged from {len(passes)} aligned passes "
            f"({mode}, Densilume Studio)"
        ),
        metadata=None,
        **_resolution_of(input_paths[ref_index]),
    )
    print(json.dumps({
        "mode": mode,
        "pass_count": len(passes),
        "alignments": alignment_reports,
        "noise_single_pass": round(noise, 4),
        "noise_expected_merged": round(noise / math.sqrt(len(passes)), 4),
    }))


def luma8(rgb):
    """8-bit grey of an RGB uint8 array, exactly as Pillow's ``convert("L")``.

    ``(R·19595 + G·38470 + B·7471 + 0x8000) >> 16`` per pixel, in
    32-bit integers.
    """
    wide = rgb.astype(np.uint32)
    grey = (
        wide[..., 0] * LUMA_WEIGHTS[0]
        + wide[..., 1] * LUMA_WEIGHTS[1]
        + wide[..., 2] * LUMA_WEIGHTS[2]
        + 0x8000
    ) >> 16
    return grey.astype(np.uint8)


def deep_from_sum(total, count):
    """16-bit values ``round(total × 257 / count)``, half to even.

    Exact integer arithmetic (``total × 257`` stays below 2³² for any
    pass count the sum's dtype allows), worked in blocks of
    ``DEEP_ROW_BLOCK`` rows so the temporaries stay small. A pixel all
    passes agree on (``total == count × v``) becomes exactly
    ``v × 257``.
    """
    deep = np.empty(total.shape, dtype=np.uint16)
    for start in range(0, total.shape[0], DEEP_ROW_BLOCK):
        block = total[start:start + DEEP_ROW_BLOCK].astype(np.uint64)
        block *= WIDEN_FACTOR
        quotient, remainder = np.divmod(block, count)
        twice = remainder * 2
        quotient += (twice > count) | ((twice == count) & (quotient % 2 == 1))
        deep[start:start + DEEP_ROW_BLOCK] = np.minimum(quotient, ALPHA_OPAQUE)
    return deep


def cmd_average_deep(output_path, ref_index, input_paths, depth):
    """Align every pass onto the reference and write the 16-bit mean.

    Issue #336. The SAME ``align_to_reference`` registration as
    ``cmd_average``; each aligned pass is added to ONE running integer
    sum and dropped, so memory holds the reference, one moving pass,
    its aligned copy and the sum — never the N-pass stack.
    """
    if depth not in DEEP_DEPTHS:
        raise ValueError(f"unknown depth {depth!r}; expected one of {DEEP_DEPTHS}")
    if not 0 <= ref_index < len(input_paths):
        raise ValueError(f"--ref index {ref_index} out of range")
    count = len(input_paths)
    reference = load_rgb(input_paths[ref_index])
    shape = reference.shape
    height, width = shape[:2]
    grey = depth == "16-gray"
    sum_dtype = np.uint16 if count * 255 <= 65535 else np.uint32
    total = np.zeros(shape[:2] if grey else shape, dtype=sum_dtype)

    alignment_reports = []
    for index, path in enumerate(input_paths):
        if index == ref_index:
            aligned = reference
            alignment_reports.append(_average_report(index, None, None, True))
        else:
            moving = load_rgb(path)
            if moving.shape != shape:
                raise ValueError(
                    "passes differ in size; merge needs a common frame"
                )
            warp, converged = align_to_reference(reference, moving)
            aligned = apply_warp(moving, warp, width, height)
            del moving
            alignment_reports.append(
                _average_report(index, "venv-ecc", warp, converged)
            )
        total += luma8(aligned) if grey else aligned
        del aligned

    resolution = _resolution_of(input_paths[ref_index])
    del reference
    deep = deep_from_sum(total, count)
    del total
    if depth == "64-rgba":
        deep = np.concatenate(
            [deep, np.full((height, width, 1), ALPHA_OPAQUE, dtype=np.uint16)],
            axis=2,
        )
    _ensure_parent(output_path)
    # metadata=None keeps tifffile's own JSON out of ImageDescription.
    tifffile.imwrite(
        str(output_path),
        deep,
        description=AVERAGED_DEEP_DESCRIPTION.format(count=count),
        metadata=None,
        **resolution,
    )
    print(json.dumps({
        "depth": depth,
        "pass_count": count,
        "alignments": alignment_reports,
    }))


def _resolution_of(input_path):
    """``imwrite`` keywords carrying INPUT's resolution (issue #283).

    The same copy ``depth_venv_script.py`` makes for #208: the X/Y
    resolution rationals and the unit, as they are, so a merged,
    averaged or aligned file keeps the reference pass's dpi. Empty when
    the pass records no resolution (tifffile then writes its default,
    as before).
    """
    with tifffile.TiffFile(str(input_path)) as tif:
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


def _ensure_parent(output_path):
    parent = os.path.dirname(os.path.abspath(str(output_path)))
    if parent:
        os.makedirs(parent, exist_ok=True)


def main(argv):
    if len(argv) < 2:
        log(USAGE)
        return 2
    command = argv[1]
    try:
        if command == "align":
            if len(argv) != 5:
                log(USAGE)
                return 2
            cmd_align(argv[2], argv[3], argv[4])
            return 0
        if command == "merge":
            rest = argv[2:]
            if not rest:
                log(USAGE)
                return 2
            output_path = rest[0]
            ref_index = 0
            inputs = []
            index = 1
            while index < len(rest):
                if rest[index] == "--ref":
                    if index + 1 >= len(rest):
                        log("--ref needs an index value")
                        return 2
                    ref_index = int(rest[index + 1])
                    index += 2
                else:
                    inputs.append(rest[index])
                    index += 1
            if len(inputs) < 2:
                log(USAGE)
                return 2
            cmd_merge(output_path, ref_index, inputs)
            return 0
        if command == "average":
            rest = argv[2:]
            if not rest:
                log(USAGE)
                return 2
            output_path = rest[0]
            ref_index = 0
            mode = "mean"
            inputs = []
            index = 1
            while index < len(rest):
                if rest[index] == "--ref":
                    if index + 1 >= len(rest):
                        log("--ref needs an index value")
                        return 2
                    ref_index = int(rest[index + 1])
                    index += 2
                elif rest[index] == "--mode":
                    if index + 1 >= len(rest):
                        log("--mode needs a mean|median value")
                        return 2
                    mode = rest[index + 1]
                    index += 2
                else:
                    inputs.append(rest[index])
                    index += 1
            if len(inputs) < 2:
                log(USAGE)
                return 2
            cmd_average(output_path, ref_index, inputs, mode)
            return 0
        if command == "average-deep":
            rest = argv[2:]
            if not rest:
                log(USAGE)
                return 2
            output_path = rest[0]
            ref_index = 0
            depth = None
            inputs = []
            index = 1
            while index < len(rest):
                if rest[index] == "--ref":
                    if index + 1 >= len(rest):
                        log("--ref needs an index value")
                        return 2
                    ref_index = int(rest[index + 1])
                    index += 2
                elif rest[index] == "--depth":
                    if index + 1 >= len(rest):
                        log("--depth needs a 16-gray|48-rgb|64-rgba value")
                        return 2
                    depth = rest[index + 1]
                    index += 2
                else:
                    inputs.append(rest[index])
                    index += 1
            if depth is None or len(inputs) < 2:
                log(USAGE)
                return 2
            cmd_average_deep(output_path, ref_index, inputs, depth)
            return 0
        log(f"unknown command {command!r}")
        log(USAGE)
        return 2
    except Exception as exc:
        log(f"hdr_venv_script: {type(exc).__name__}: {exc}")
        return 4


if __name__ == "__main__":
    sys.exit(main(sys.argv))
