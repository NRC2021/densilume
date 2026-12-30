"""Multi-pass alignment and merging (GitHub issue #34).

SilverFast's multi-exposure TIFF layers "don't line up most the time",
which forced per-image manual fixing. This module auto-registers
multi-pass scans of the same frame (captured at shifted brightness)
and fuses them into ONE aligned file per frame. Capture is 8-bit
(verified V550/epkowa limit, ADR-0006), so merged output stays 8-bit —
deeper output files are ``studio/depth.py``'s job, not this one's.

Issue #106 adds MULTI-SAMPLING: ``average_passes`` aligns N passes
captured at IDENTICAL settings to pass 0 with the SAME registration
(``align_passes``, or its venv-script equivalent ``align_to_reference``)
and merges them per pixel by MEAN or MEDIAN — noise reduction by
averaging N passes, the noise falling by about √N. Its report records
per-pass alignment (``dx``/``dy``/``method``/``converged``) and a noise
estimate: ``noise_single_pass`` is the mean per-channel stddev of
``(pass_i − pass_j)`` over the aligned pass pairs divided by √2, and
``noise_expected_merged`` is that divided by √N.

Two backends behind one never-raise contract (error dicts, exactly
like ``studio/framedetect.py``):

- ``venv-ecc`` — when the filmscan venv
  (``~/.venvs/filmscan/bin/python``) can import cv2+numpy+tifffile,
  ``studio/hdr_venv_script.py`` is subprocess-run with the input
  paths. It aligns with ``cv2.findTransformECC`` (MOTION_EUCLIDEAN,
  analysis downscaled to ≤1000 px on the long edge, ≤100 iterations
  per pyramid level) and warps the moving pass at FULL resolution.
  Recovers translation AND rotation.
- ``pil-translation`` — pure stdlib+PIL fallback (CI has no venv):
  exhaustive integer search dx, dy ∈ [-32, 32] on ≤256-px-wide
  grayscale thumbnails (``ImageChops.difference`` +
  ``ImageStat.Stat(...).rms``), a small full-resolution integer
  refinement around the scaled estimate (removes the thumbnail's
  quantization), then ``Image.transform`` at full resolution.
  Rotation is not recoverable on this path — ``rotated`` is always
  False.

Merge weights follow the exposure-fusion rule
``w = 1 - |2*(v/255) - 1|``: a mid-range pixel is fully trusted,
clipped pixels (0 or 255) contribute nothing. Each weight map is
Gaussian-smoothed (σ = 8 px) so the selection between passes has no
seams, and the blend is ``Σ w·v / (Σ w + 1e-6)`` per channel. Where
every pass clips the same pixel (Σw ≈ 0 — dense black film margins,
specular whites) that formula would collapse to 0/ε = black, a value
no pass ever measured; there the honest output is the unweighted
mean of the passes instead.

Conventions shared with ``hdr_venv_script.py`` and asserted by
``tests/test_hdr.py``:

- Every entry point is never-raise (error dicts) EXCEPT the pure
  parameter contract: ``average_passes(..., mode=...)`` raises
  ``ValueError`` for an unknown mode before anything else happens.

- ``dx``/``dy`` are the CONTENT displacement of the moving image
  relative to the reference, in full-resolution pixels:
  ``moving(x, y) ≈ reference(x - dx, y - dy)``. NOTE: the plan
  sketched the full-resolution shift as
  ``transform(..., (1, 0, -dx, 0, 1, -dy))`` — that sign is
  inconsistent with the plan's own acceptance test ("recovers dx≈7,
  dy≈-4" for content shifted by (+7, -4)) and would double the
  shift instead of removing it. The consistent convention is applied
  here: aligning samples the moving image at (x + dx, y + dy), i.e.
  ``transform(..., (1, 0, +dx, 0, 1, +dy))``, and cv2's ECC warp
  translation column reports the same quantity directly.
- ``rotated`` is ``abs(alpha) > 0.0005`` radians (~0.03°).

Issue #336 adds :func:`average_passes_deep`: the same aligned passes
averaged straight into a 16-, 48- or 64-bit output, so the precision
the mean measured survives (venv only; without the venv the caller
keeps today's 8-bit average and upconversion).

Inputs are only ever read and results go to NEW files — the
project's originals-are-sacred rule holds by construction and is
enforced: an output path equal to an input is rejected.

This module never imports GTK (headless-testable) and never imports
the venv's numpy/cv2 — the venv is only ever a subprocess. Its
script's stdout is machine-parsed JSON (the last non-empty line);
human chatter and errors stay on stderr.

Issue: https://github.com/NRC2021/densilume/issues/34

Run from the repo root:

    python3 -m unittest tests.test_hdr -v
"""

import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageMath, ImageStat

from .depth import recorded_dpi

#: The sanctioned filmscan venv interpreter (hard constraint #4).
VENV_PYTHON = Path.home() / ".venvs" / "filmscan" / "bin" / "python"

#: Standalone worker script executed BY the venv python (never imported).
SCRIPT_PATH = Path(__file__).with_name("hdr_venv_script.py")

#: What "the venv is usable" means for this module.
VENV_IMPORT_CHECK = "import cv2, numpy, tifffile"

#: Generous ceiling for one venv align/merge subprocess (large scans).
VENV_TIMEOUT_S = 600

#: PIL fallback: thumbnail width and exhaustive search half-range.
PIL_SEARCH_WIDTH = 256
PIL_SEARCH_RANGE = 32

#: Full-resolution refinement window: at least this many px around the
#: scaled thumbnail estimate, grown to cover one thumbnail pixel's
#: worth of full-resolution px (the thumbnail's quantization step).
PIL_REFINE_MIN_RANGE = 4

#: Central refinement crop edge — bounds the cost on huge scans.
PIL_REFINE_WINDOW_MAX = 800

#: |alpha| above this (radians) counts as a rotated pass.
ROTATION_THRESHOLD_RAD = 0.0005

#: Gaussian smoothing of the merge weight maps, in px.
BLUR_SIGMA = 8

#: Σw below this means every pass clipped the pixel: fall back to the
#: unweighted pass mean (0.02 in 0..1 weight units, ~5 in 0..255).
WEIGHT_FLOOR = 0.02

#: TIFF ImageDescription stamped onto merged output (spec wording).
MERGE_DESCRIPTION = "Merged from {count} aligned passes (Densilume Studio)"

#: TIFF ImageDescription stamped onto averaged output (issue #106).
AVERAGED_DESCRIPTION = (
    "Averaged from {count} aligned passes ({mode}, Densilume Studio)"
)

#: Averaging modes ``average_passes`` accepts (issue #106).
AVERAGE_MODES = ("mean", "median")

#: Output depths :func:`average_passes_deep` writes (issue #336) — the
#: ``studio.depth`` ids of the deeper outputs.
DEEP_DEPTHS = ("16-gray", "48-rgb", "64-rgba")

#: TIFF ImageDescription stamped onto an :func:`average_passes_deep`
#: output (issue #336). Honest labelling (ADR-0006): it was averaged
#: from N 8-bit passes and never claims a 16-bit capture. Must stay in
#: sync with ``hdr_venv_script.AVERAGED_DEEP_DESCRIPTION``.
AVERAGED_DEEP_DESCRIPTION = (
    "Averaged from {count} aligned 8-bit passes (mean, Densilume "
    "Studio). Capture is 8-bit (verified V550/epkowa limit); the extra "
    "precision comes from averaging the passes after the scan."
)

#: Module-level cache for :func:`venv_available`.
_VENV_CACHE = None


def venv_available():
    """True when the filmscan venv python exists and imports cv2+numpy+tifffile.

    The probe result is cached at module level (the venv does not
    appear or vanish mid-run). Never raises.
    """
    global _VENV_CACHE
    if _VENV_CACHE is None:
        _VENV_CACHE = _probe_venv()
    return _VENV_CACHE


def align_passes(reference_path, moving_path, output_path):
    """Register the moving pass onto the reference; write the aligned TIFF.

    Never raises. Returns ``{"success": bool, "error": None|str,
    "dx": float, "dy": float, "rotated": bool, "method":
    "venv-ecc"|"pil-translation", "output_path": str|None,
    "converged": bool|None}`` — ``dx``/``dy`` are the CONTENT
    displacement of the moving image relative to the reference, in
    full-resolution pixels. ``converged`` reports whether the ECC
    optimizer converged (True on the exhaustive PIL search).
    Inputs are only ever read; the aligned image goes to
    ``output_path`` (which must be a new file).
    """
    try:
        _require_readable(reference_path, "reference")
        _require_readable(moving_path, "moving")
        _require_new_output(output_path, (reference_path, moving_path))
        _ensure_parent(output_path)
        if venv_available():
            return _align_venv(reference_path, moving_path, output_path)
        return _align_pil(reference_path, moving_path, output_path)
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "dx": 0.0,
            "dy": 0.0,
            "rotated": False,
            "method": "venv-ecc" if venv_available() else "pil-translation",
            "output_path": None,
            "converged": None,
        }


def merge_passes(input_paths, output_path):
    """Align every pass to pass 0 and blend them into one 8-bit RGB TIFF.

    Never raises. Requires ≥2 existing input paths. Returns
    ``{"success": bool, "error": None|str, "method": "venv"|"pil",
    "report": dict}`` where ``report`` carries per-pass ``dx``/``dy``
    and ``rms_between_passes`` — the RMS of the grayscale difference
    between the RAW first two passes, before alignment, which tells
    the caller whether brightness-shifted passes actually carried
    different data. The PIL fallback handles exactly two passes; more
    requires the venv. Inputs are only ever read; the merged image is
    a NEW file at ``output_path``.
    """
    try:
        paths = [str(p) for p in input_paths]
        if len(paths) < 2:
            raise ValueError(
                "merge_passes needs at least two input passes, got "
                f"{len(paths)}"
            )
        for index, path in enumerate(paths):
            _require_readable(path, f"input pass {index}")
        _require_new_output(output_path, paths)
        _ensure_parent(output_path)
        if venv_available():
            return _merge_venv(paths, output_path)
        if len(paths) > 2:
            raise ValueError(
                "merging more than two passes requires the filmscan venv "
                "(cv2/numpy backend); the PIL fallback handles two passes only"
            )
        return _merge_pil(paths[0], paths[1], output_path)
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "method": "venv" if venv_available() else "pil",
            "report": {},
        }


def average_passes(input_paths, output_path, mode="mean"):
    """Align every pass to pass 0 and average them into one 8-bit RGB TIFF.

    Noise reduction by averaging N passes (issue #106): the passes are
    captured at IDENTICAL settings, aligned to pass 0 with the EXISTING
    registration (:func:`align_passes` on the PIL path, the venv
    script's shared ``align_to_reference`` on the venv path — never a
    new registration implementation), then merged per pixel by ``mean``
    or ``median`` per ``mode``.

    Returns ``{"success": bool, "error": None|str, "method":
    "venv"|"pil", "report": dict}`` — the same shape as
    :func:`merge_passes`. ``report`` records ``mode``, ``pass_count``,
    ``alignments`` (one record per pass: ``index``/``dx``/``dy``/
    ``method``/``converged`` from the alignment; pass 0 is the
    reference and records ``method: "reference"`` with zero shift),
    ``noise_single_pass`` (mean per-channel stddev of ``pass_i −
    pass_j`` over the aligned pass pairs, divided by √2 — the estimated
    noise σ of one pass) and ``noise_expected_merged``
    (``noise_single_pass / sqrt(pass_count)``).

    Backend contract: the venv path handles mean and median for any N;
    the pure-PIL fallback handles mean for ANY N (summed at full
    precision and rounded once, matching the venv) and median for
    exactly two passes (median of two == mean);
    median of more than two passes without the venv is an honest
    failure result whose ``error`` says so. Apart from the pure
    parameter contract — an unknown ``mode`` raises ``ValueError``
    before anything else — this function never raises: too few inputs
    and mismatched sizes are failure results, mirroring
    :func:`merge_passes`'s conventions. Inputs are only ever read; the
    averaged image is a NEW file at ``output_path`` and no sidecar
    files are left behind.
    """
    if mode not in AVERAGE_MODES:
        raise ValueError(
            f"average_passes mode must be one of {AVERAGE_MODES}, got {mode!r}"
        )
    try:
        paths = [str(p) for p in input_paths]
        if len(paths) < 2:
            raise ValueError(
                "average_passes needs at least two input passes, got "
                f"{len(paths)}"
            )
        for index, path in enumerate(paths):
            _require_readable(path, f"input pass {index}")
        _require_new_output(output_path, paths)
        _ensure_parent(output_path)
        _require_matching_sizes(paths)
        if venv_available():
            return _average_venv(paths, output_path, mode)
        if mode == "median" and len(paths) > 2:
            raise ValueError(
                "median of more than two passes requires the filmscan venv "
                "(numpy backend); the PIL fallback averages any number of "
                "passes and covers the median of exactly two (median of two "
                "== mean)"
            )
        return _average_pil(paths, output_path, mode)
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "method": "venv" if venv_available() else "pil",
            "report": {},
        }


def average_passes_deep(input_paths, output_path, depth):
    """Average N passes straight into a 16-bit output (issue #336).

    Noise reduction by averaging measures finer tones than 8 bits hold,
    but :func:`average_passes` writes an 8-bit file and
    ``studio.depth`` only widens that (every value a multiple of 257).
    This writes the 16-, 48- or 64-bit output from the passes
    themselves: the same alignment as :func:`average_passes`'s venv
    path, then each value ``round(mean × 257)`` (half to even, clamped
    to 0..65535), so a pixel every pass agrees on lands exactly where
    the upconversion puts it and the rest keep the mean's precision.
    ``depth`` is a :data:`DEEP_DEPTHS` id: ``"16-gray"`` averages each
    pass's grey value (Pillow's ``convert("L")``), ``"48-rgb"`` keeps
    RGB and ``"64-rgba"`` adds an opaque alpha. The file records the
    reference pass's dpi (issue #283) and the description
    :data:`AVERAGED_DEEP_DESCRIPTION`.

    Venv only: with no filmscan venv this writes nothing and returns a
    failure whose ``error`` says so, so the caller makes the output the
    way it always has. Returns ``{"success": bool, "error": None|str,
    "method": "venv"|None, "depth": depth, "output_path": str|None,
    "report": dict}``. An unknown ``depth`` raises ``ValueError`` (the
    pure parameter contract, like ``mode`` in :func:`average_passes`);
    nothing else raises. Inputs are only ever read; the output must be a
    new file, and a failed run leaves no partial file behind.
    """
    if depth not in DEEP_DEPTHS:
        raise ValueError(
            f"average_passes_deep depth must be one of {DEEP_DEPTHS}, "
            f"got {depth!r}"
        )
    result = {
        "success": False,
        "error": None,
        "method": None,
        "depth": depth,
        "output_path": None,
        "report": {},
    }
    existed = None
    try:
        paths = [str(p) for p in input_paths]
        if len(paths) < 2:
            raise ValueError(
                "average_passes_deep needs at least two input passes, got "
                f"{len(paths)}"
            )
        for index, path in enumerate(paths):
            _require_readable(path, f"input pass {index}")
        _require_new_output(output_path, paths)
        if not venv_available():
            result["error"] = (
                "averaging into a 16-bit output needs the filmscan venv "
                f"({VENV_PYTHON}), which is not available"
            )
            return result
        _require_matching_sizes(paths)
        _ensure_parent(output_path)
        existed = os.path.exists(str(output_path))
        result["method"] = "venv"
        outcome = _run_venv(
            ["average-deep", str(output_path), "--depth", depth, "--ref", "0"]
            + paths
        )
        if outcome["error"] is not None:
            result["error"] = outcome["error"]
        elif not os.path.isfile(str(output_path)):
            result["error"] = "venv backend reported success but wrote no output"
        else:
            result.update(
                success=True,
                output_path=str(output_path),
                report=outcome["report"],
            )
    except Exception as e:
        result["error"] = str(e)
    finally:
        if not result["success"] and existed is False:
            # A failed run leaves no partial file for the caller's
            # fallback to trip over.
            try:
                os.remove(str(output_path))
            except OSError:
                pass
    return result


# --- venv backend -------------------------------------------------------


def _probe_venv():
    """One-time existence + import probe for the filmscan venv."""
    try:
        if not VENV_PYTHON.is_file():
            return False
        probe = subprocess.run(
            [str(VENV_PYTHON), "-c", VENV_IMPORT_CHECK],
            capture_output=True,
            timeout=60,
        )
        return probe.returncode == 0
    except Exception:
        return False


def _run_venv(script_args):
    """Run hdr_venv_script.py; parse its last stdout line as JSON.

    Returns ``{"error": None|str, "report": dict}``. Only stdout is
    machine-parsed; script chatter and cv2 noise stay on stderr and
    never break the JSON parse. Never raises.
    """
    if not SCRIPT_PATH.is_file():
        return {"error": f"venv helper script missing: {SCRIPT_PATH}",
                "report": {}}
    command = [str(VENV_PYTHON), str(SCRIPT_PATH)] + [str(a) for a in script_args]
    try:
        proc = subprocess.run(
            command, capture_output=True, text=True, timeout=VENV_TIMEOUT_S
        )
    except subprocess.TimeoutExpired:
        return {"error": f"venv backend timed out after {VENV_TIMEOUT_S}s",
                "report": {}}
    except Exception as e:
        return {"error": f"venv backend failed to start: {e}", "report": {}}
    if proc.returncode != 0:
        return {
            "error": f"venv backend exited {proc.returncode}: "
                     f"{_stderr_tail(proc.stderr)}",
            "report": {},
        }
    line = _last_line(proc.stdout)
    if not line:
        return {
            "error": "venv backend printed no JSON report: "
                      f"{_stderr_tail(proc.stderr)}",
            "report": {},
        }
    try:
        report = json.loads(line)
    except ValueError as e:
        return {"error": f"venv backend report unparsable: {e}", "report": {}}
    return {"error": None, "report": report}


def _align_venv(reference_path, moving_path, output_path):
    """Align via the venv ECC worker; map its JSON onto the contract."""
    outcome = _run_venv(["align", reference_path, moving_path, output_path])
    if outcome["error"] is not None:
        return _align_failure(outcome["error"])
    if not os.path.isfile(str(output_path)):
        return _align_failure("venv backend reported success but wrote no output")
    report = outcome["report"]
    alpha = float(report.get("alpha", 0.0))
    return {
        "success": True,
        "error": None,
        "dx": float(report.get("dx", 0.0)),
        "dy": float(report.get("dy", 0.0)),
        "rotated": abs(alpha) > ROTATION_THRESHOLD_RAD,
        "method": "venv-ecc",
        "output_path": str(output_path),
        "converged": bool(report.get("converged", False)),
    }


def _merge_venv(paths, output_path):
    """Merge via the venv worker: align all passes to pass 0, weighted blend."""
    script_args = ["merge", str(output_path), "--ref", "0"] + paths
    outcome = _run_venv(script_args)
    if outcome["error"] is not None:
        return {"success": False, "error": outcome["error"],
                "method": "venv", "report": {}}
    if not os.path.isfile(str(output_path)):
        return {"success": False,
                "error": "venv backend reported success but wrote no output",
                "method": "venv", "report": {}}
    return {"success": True, "error": None, "method": "venv",
            "report": outcome["report"]}


def _average_venv(paths, output_path, mode):
    """Average via the venv worker: align all passes to pass 0 (ECC),
    merge by mean or median (numpy), report per-pass alignment + noise.

    The worker's ``average`` entry reuses the SAME ``align_to_reference``
    registration its ``merge`` entry uses — never a new implementation.
    """
    script_args = [
        "average", str(output_path), "--ref", "0", "--mode", mode,
    ] + paths
    outcome = _run_venv(script_args)
    if outcome["error"] is not None:
        return {"success": False, "error": outcome["error"],
                "method": "venv", "report": {}}
    if not os.path.isfile(str(output_path)):
        return {"success": False,
                "error": "venv backend reported success but wrote no output",
                "method": "venv", "report": {}}
    return {"success": True, "error": None, "method": "venv",
            "report": outcome["report"]}


def _align_failure(message):
    """A full align contract dict for a failed venv run."""
    return {
        "success": False,
        "error": message,
        "dx": 0.0,
        "dy": 0.0,
        "rotated": False,
        "method": "venv-ecc",
        "output_path": None,
        "converged": False,
    }


# --- PIL backend --------------------------------------------------------


def _align_pil(reference_path, moving_path, output_path):
    """Translation-only alignment, pure PIL (the no-venv path)."""
    with Image.open(str(reference_path)) as im:
        reference = im.convert("RGB")
    with Image.open(str(moving_path)) as im:
        moving = im.convert("RGB")
    if reference.size != moving.size:
        raise ValueError(
            f"pass sizes differ: {reference.size} vs {moving.size}"
        )
    dx, dy = _recover_translation(reference, moving)
    aligned = moving.transform(
        reference.size, Image.AFFINE, (1, 0, dx, 0, 1, dy)
    )
    _save_tiff(aligned, output_path, dpi=recorded_dpi(reference_path))
    return {
        "success": True,
        "error": None,
        "dx": float(dx),
        "dy": float(dy),
        "rotated": False,
        "method": "pil-translation",
        "output_path": str(output_path),
        "converged": True,
    }


def _merge_pil(reference_path, moving_path, output_path):
    """Two-pass weighted merge, pure PIL (the no-venv path)."""
    with Image.open(str(reference_path)) as im:
        reference = im.convert("RGB")
    with Image.open(str(moving_path)) as im:
        moving = im.convert("RGB")
    if reference.size != moving.size:
        raise ValueError(
            f"pass sizes differ: {reference.size} vs {moving.size}"
        )
    dx, dy = _recover_translation(reference, moving)
    aligned = moving.transform(
        reference.size, Image.AFFINE, (1, 0, dx, 0, 1, dy)
    )
    merged = _blend_two(reference, aligned)
    _save_tiff(
        merged,
        output_path,
        description=MERGE_DESCRIPTION.format(count=2),
        dpi=recorded_dpi(reference_path),
    )
    report = {
        "passes": [
            {"index": 0, "dx": 0.0, "dy": 0.0, "alpha": 0.0, "converged": True},
            {"index": 1, "dx": float(dx), "dy": float(dy), "alpha": 0.0,
             "converged": True},
        ],
        "rms_between_passes": _pil_rms_between(reference, moving),
        "converged": True,
        "reference_index": 0,
    }
    return {"success": True, "error": None, "method": "pil", "report": report}


def _average_pil(paths, output_path, mode):
    """Align every pass to pass 0 with :func:`align_passes`, then average.

    Pure stdlib+PIL. The alignment reuses the existing
    :func:`align_passes` per pass (its aligned products go to a private
    temp directory that is removed again — no sidecar files survive).
    The merge is :func:`_mean_of_passes`: the passes are summed at
    full precision and rounded ONCE, half to even, exactly as the venv's
    ``np.rint(stack.mean(axis=0))`` (issue #209), valid for ANY pass
    count; ``mode`` may only reach here as ``"median"`` with exactly two
    passes, whose median IS the mean, so one code path covers both
    honestly.

    ``alignments`` records come straight from :func:`align_passes`
    (``method`` is ``"pil-translation"`` on this path); pass 0 is the
    reference and records zero shift with ``method: "reference"``.
    """
    with Image.open(str(paths[0])) as im:
        reference = im.convert("RGB")
    aligned = [reference]
    alignments = [_reference_alignment_record(0)]
    scratch = tempfile.mkdtemp(prefix="hdr-average-")
    try:
        for index, path in enumerate(paths[1:], start=1):
            scratch_path = os.path.join(scratch, f"aligned_{index}.tiff")
            result = align_passes(paths[0], path, scratch_path)
            if not result.get("success"):
                return {
                    "success": False,
                    "error": (
                        f"pass {index} alignment failed: {result.get('error')}"
                    ),
                    "method": "pil",
                    "report": {},
                }
            with Image.open(result["output_path"]) as im:
                im.load()
                aligned.append(im.convert("RGB"))
            alignments.append({
                "index": index,
                "dx": float(result["dx"]),
                "dy": float(result["dy"]),
                "method": result["method"],
                "converged": bool(result["converged"]),
            })
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    merged = _mean_of_passes(aligned)
    _save_tiff(
        merged,
        output_path,
        description=AVERAGED_DESCRIPTION.format(count=len(paths), mode=mode),
        dpi=recorded_dpi(paths[0]),
    )
    noise_single = _noise_single_pass(aligned)
    report = {
        "mode": mode,
        "pass_count": len(paths),
        "alignments": alignments,
        "noise_single_pass": noise_single,
        "noise_expected_merged": noise_single / math.sqrt(len(paths)),
    }
    return {"success": True, "error": None, "method": "pil", "report": report}


def _mean_of_passes(images):
    """Per-pixel mean of same-size RGB images, rounded once (issue #209).

    Each channel is summed over every pass in exact 32-bit integer
    arithmetic (``ImageMath``), then divided with ONE rounding, half
    to even, so the result equals the venv path's
    ``np.rint(stack.mean(axis=0))``. A running ``Image.blend`` would
    truncate at every step and drift dark (about 0.8 levels at four
    passes). ``(2·S + N) / (2·N)`` rounds half up in integers (plain
    ``/`` truncates; every operand is non-negative); an exact tie is
    when ``2·S + N`` divides by ``2·N``, and an odd result there steps
    down one level to the even neighbour. Operands stay far below 2³¹.
    """
    count = len(images)
    names = [f"p{index}" for index in range(count)]

    def mean_callable(env):
        total = env[names[0]]
        for name in names[1:]:
            total = total + env[name]
        rounded_up = (2 * total + count) / (2 * count)
        tie = env["equal"]((2 * total + count) % (2 * count), 0)
        return env["convert"](rounded_up - (tie & (rounded_up & 1)), "L")

    channels = [
        ImageMath.lambda_eval(
            mean_callable,
            **{
                name: image.getchannel(index)
                for name, image in zip(names, images)
            },
        )
        for index in range(3)
    ]
    return Image.merge("RGB", channels)


def _recover_translation(reference_rgb, moving_rgb):
    """Full-resolution integer content shift of moving relative to reference.

    1. Both passes are downscaled to ≤ ``PIL_SEARCH_WIDTH`` px wide
       (grayscale) and the integer (dx, dy) ∈ [-32, 32]² minimizing
       the RMS difference — ``ImageChops.difference`` +
       ``ImageStat.Stat(...).rms`` — is found exhaustively on a
       fixed central window (inset by the search range, so every
       candidate crops a fully valid region of both thumbnails).
    2. The thumbnail shift is scaled to full resolution and refined
       ± the thumbnail quantization (plus slack) integer px on a
       central full-resolution window — the ≤256-px search cannot
       see sub-thumbnail fractions, this step recovers them.
    """
    reference_gray = reference_rgb.convert("L")
    moving_gray = moving_rgb.convert("L")
    width, height = reference_gray.size
    scale = min(1.0, PIL_SEARCH_WIDTH / width)
    if scale < 1.0:
        thumb_size = (PIL_SEARCH_WIDTH, max(1, round(height * scale)))
        reference_thumb = reference_gray.resize(thumb_size, Image.LANCZOS)
        moving_thumb = moving_gray.resize(thumb_size, Image.LANCZOS)
    else:
        reference_thumb, moving_thumb = reference_gray, moving_gray

    dx_thumb, dy_thumb = _search_translation(
        reference_thumb, moving_thumb, PIL_SEARCH_RANGE
    )
    full_per_thumb = 1.0 / scale
    refine_range = max(PIL_REFINE_MIN_RANGE, math.ceil(full_per_thumb) + 2)
    return _refine_translation(
        reference_gray,
        moving_gray,
        dx_thumb * full_per_thumb,
        dy_thumb * full_per_thumb,
        refine_range,
    )


def _search_translation(reference_thumb, moving_thumb, search_range):
    """Exhaustive integer search over ±search_range thumbnail pixels."""
    thumb_w, thumb_h = reference_thumb.size
    inset = search_range
    while inset > 0 and (thumb_w - 2 * inset < 8 or thumb_h - 2 * inset < 8):
        inset -= 1
    box = (inset, inset, thumb_w - inset, thumb_h - inset)
    reference_window = reference_thumb.crop(box)
    best = (0, 0)
    best_rms = None
    for dx in range(-search_range, search_range + 1):
        for dy in range(-search_range, search_range + 1):
            moving_window = moving_thumb.crop(
                (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
            )
            rms = ImageStat.Stat(
                ImageChops.difference(reference_window, moving_window)
            ).rms[0]
            if best_rms is None or rms < best_rms:
                best_rms = rms
                best = (dx, dy)
    return best


def _refine_translation(reference_gray, moving_gray, dx_est, dy_est, refine_range):
    """Integer hill-climb around the scaled estimate at full resolution.

    Candidates are scored on a central ≤ ``PIL_REFINE_WINDOW_MAX``
    window, inset enough that every candidate crop stays inside the
    moving image (no black-fill padding in the comparison).
    """
    cx = int(round(dx_est))
    cy = int(round(dy_est))
    width, height = reference_gray.size
    margin_x = abs(cx) + refine_range + 2
    margin_y = abs(cy) + refine_range + 2
    crop_w = min(width - 2 * margin_x, PIL_REFINE_WINDOW_MAX)
    crop_h = min(height - 2 * margin_y, PIL_REFINE_WINDOW_MAX)
    if crop_w < 8 or crop_h < 8:
        # Degenerate geometry (tiny image or an absurd estimate):
        # the estimate is the honest answer we have.
        return cx, cy
    x0 = (width - crop_w) // 2
    y0 = (height - crop_h) // 2
    box = (x0, y0, x0 + crop_w, y0 + crop_h)
    reference_window = reference_gray.crop(box)
    best = (cx, cy)
    best_rms = None
    for dx in range(cx - refine_range, cx + refine_range + 1):
        for dy in range(cy - refine_range, cy + refine_range + 1):
            moving_window = moving_gray.crop(
                (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
            )
            rms = ImageStat.Stat(
                ImageChops.difference(reference_window, moving_window)
            ).rms[0]
            if best_rms is None or rms < best_rms:
                best_rms = rms
                best = (dx, dy)
    return best


def _blend_two(reference_rgb, aligned_rgb):
    """PIL exposure fusion of two aligned passes.

    Closeness masks come from ``point()`` LUTs on grayscale copies —
    ``255 - |2v - 255|``, i.e. weight 1 at mid-range and 0 at the
    clipped ends — blurred with ``GaussianBlur(BLUR_SIGMA)`` so the
    pass selection has no seams. The weighted average
    ``Σ w·v / (Σ w + ε)`` runs per channel through ``ImageMath``
    (PIL 12's ``lambda_eval``) in exact 32-bit integer arithmetic
    with round-to-nearest; ``ImageChops.add(scale=2)`` supplies the
    unweighted mean for the degenerate all-clipped guard.
    """
    reference_gray = reference_rgb.convert("L")
    aligned_gray = aligned_rgb.convert("L")
    lut = lambda v: 255 - abs(2 * v - 255)
    reference_mask = reference_gray.point(lut).filter(
        ImageFilter.GaussianBlur(BLUR_SIGMA)
    )
    aligned_mask = aligned_gray.point(lut).filter(
        ImageFilter.GaussianBlur(BLUR_SIGMA)
    )
    channels = [
        ImageMath.lambda_eval(
            _blend_callable,
            a=reference_rgb.getchannel(index),
            b=aligned_rgb.getchannel(index),
            wa=reference_mask,
            wb=aligned_mask,
        )
        for index in range(3)
    ]
    merged = Image.merge("RGB", channels)

    # Degenerate all-clipped pixels: Σw ≈ 0 would collapse the blend
    # to 0/ε = black, a value no pass measured. Paste the honest
    # unweighted pass mean there instead (ImageChops.add with
    # scale=2 averages without clipping).
    weight_sum = ImageChops.add(reference_mask, aligned_mask, 2.0)
    low = weight_sum.point(
        lambda s: 255 if s < WEIGHT_FLOOR * 255 else 0
    )
    if low.getextrema()[1]:
        mean_channels = [
            ImageChops.add(
                reference_rgb.getchannel(index),
                aligned_rgb.getchannel(index),
                2.0,
            )
            for index in range(3)
        ]
        merged.paste(Image.merge("RGB", mean_channels), (0, 0), low)
    return merged


def _blend_callable(env):
    """ImageMath function body for the weighted two-pass blend.

    ``(2·num + den) / (2·den)`` divides with round-to-nearest in
    integer arithmetic (plain ``/`` truncates); ``den``'s ``+1`` is
    the ε that keeps all-clipped pixels finite (they are repainted
    by the degenerate guard afterwards). Operands stay far below
    2³¹.
    """
    a, b, wa, wb = env["a"], env["b"], env["wa"], env["wb"]
    numerator = (a * wa + b * wb) * 255
    denominator = (wa + wb) * 255 + 1
    return env["convert"](
        (2 * numerator + denominator) / (2 * denominator), "L"
    )


def _pil_rms_between(reference_rgb, moving_rgb):
    """RMS of the grayscale difference between two RAW passes."""
    diff = ImageChops.difference(
        reference_rgb.convert("L"), moving_rgb.convert("L")
    )
    return float(ImageStat.Stat(diff).rms[0])


def _reference_alignment_record(index):
    """The ``alignments`` record of a run's reference pass (never moved)."""
    return {
        "index": index,
        "dx": 0.0,
        "dy": 0.0,
        "method": "reference",
        "converged": True,
    }


def _noise_single_pass(aligned_images):
    """Estimated noise σ of one pass from the aligned passes.

    Mean over aligned pass pairs ``(i, j)`` and channels of the stddev
    of the SIGNED difference ``pass_i − pass_j``, divided by √2 (two
    independent passes each carrying noise σ differ with stddev σ·√2).

    The signed-difference stddev uses the exact identity
    ``std(D)² = rms(|D|)² − mean(D)²`` with ``mean(D) = mean(pass_i) −
    mean(pass_j)`` — pure PIL ``ImageStat``, no pixel loops, and no
    clamping bias from an abs-difference shortcut.
    """
    total = 0.0
    samples = 0
    for first in range(len(aligned_images)):
        for second in range(first + 1, len(aligned_images)):
            for channel in range(3):
                left = aligned_images[first].getchannel(channel)
                right = aligned_images[second].getchannel(channel)
                rms = ImageStat.Stat(ImageChops.difference(left, right)).rms[0]
                delta = (
                    ImageStat.Stat(left).mean[0] - ImageStat.Stat(right).mean[0]
                )
                total += math.sqrt(max(0.0, rms * rms - delta * delta))
                samples += 1
    if not samples:
        return 0.0
    return (total / samples) / math.sqrt(2.0)


# --- shared helpers -----------------------------------------------------


def _require_matching_sizes(paths):
    """Raise ValueError when passes differ in size (merge conventions)."""
    reference_size = None
    for path in paths:
        with Image.open(str(path)) as im:
            size = im.size
        if reference_size is None:
            reference_size = size
        elif size != reference_size:
            raise ValueError(
                f"pass sizes differ: {reference_size} vs {size}"
            )
    return reference_size


def _require_readable(path, label):
    """Raise FileNotFoundError for a missing input (never-raise callers)."""
    if not os.path.isfile(str(path)):
        raise FileNotFoundError(f"{label} file not found: {path}")
    return str(path)


def _require_new_output(output_path, input_paths):
    """Reject an output path that IS an input (originals are sacred)."""
    output_real = os.path.realpath(str(output_path))
    for path in input_paths:
        if os.path.realpath(str(path)) == output_real:
            raise ValueError(
                "output must be a new file, never an input pass "
                "(original scans are never modified)"
            )


def _ensure_parent(output_path):
    """Create the output's parent directory if needed."""
    parent = os.path.dirname(os.path.abspath(str(output_path)))
    if parent:
        os.makedirs(parent, exist_ok=True)


def _save_tiff(image, output_path, description=None, dpi=None):
    """Write a TIFF; never fail the save over the description nicety.

    ``dpi`` (issue #283) is the reference pass's resolution
    (:func:`studio.depth.recorded_dpi`), so a merged, averaged or
    aligned file keeps it; None writes none, as before.
    """
    extra = {"dpi": dpi} if dpi else {}
    if description:
        try:
            image.save(str(output_path), format="TIFF", description=description, **extra)
            return
        except TypeError:
            pass  # a PIL build without the description kwarg
    image.save(str(output_path), format="TIFF", **extra)


def _last_line(stdout):
    """The last non-empty stdout line, stripped; '' when there is none."""
    for line in reversed((stdout or "").splitlines()):
        if line.strip():
            return line.strip()
    return ""


def _stderr_tail(stderr):
    """A short, single-line tail of a failed run's stderr."""
    text = (stderr or "").strip().replace("\n", " | ")
    return text[-300:]
