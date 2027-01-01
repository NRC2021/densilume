"""Edge-preserving grain and noise reduction via the filmscan venv (issue #97).

The ``noise_reduction`` op (``studio/ops/noise_reduction.py``) calls
:func:`denoise`. When the filmscan venv can run it, this module runs
``studio/denoise_venv_script.py`` under the venv python (OpenCV non-local
means, which keeps edges sharp) as a subprocess. Otherwise it falls back
to the existing median filter (``studio.adjust.reduce_grain``) in-process.
The result dict always says which engine ran and, for the fallback, why.

The venv is never imported into studio code (hard constraint #4) -- the
pattern of ``studio/inpaint.py``, ``studio/depth.py`` and ``studio/hdr.py``.

The availability probe (issue #180's lesson) runs the venv script's
``--probe`` mode, which executes the real denoise code path -- every
OpenCV call it makes -- on tiny arrays, so a venv whose OpenCV lacks
them is reported unavailable. The probe blocks for up to
:data:`VENV_PROBE_TIMEOUT` seconds, so it must never run on the GTK
thread: the window runs it with the startup checks (``studio.startup``)
on a worker thread, and later calls read the cached answer.
:func:`cached_check` reads that answer without ever probing.

Nothing here raises on a venv failure: an absent venv, a failed probe,
a subprocess error, a timeout or a bad output all end in the median
fallback with a reason. Inputs are never mutated.

Import-light: stdlib + PIL only.

Issue: https://github.com/NRC2021/densilume/issues/97
"""

import math
import subprocess
import tempfile
import threading
from pathlib import Path

from PIL import Image

from . import adjust

#: The sanctioned filmscan venv (numpy + tifffile + cv2). Invoked by
#: subprocess only -- never imported into studio code.
VENV_PYTHON = Path.home() / ".venvs" / "filmscan" / "bin" / "python"

#: The standalone script the venv python runs.
VENV_SCRIPT = Path(__file__).with_name("denoise_venv_script.py")

#: Subprocess timeout, seconds, for one denoise run (a full-resolution
#: frame takes seconds; a 1200-pixel proxy about a third of a second).
VENV_TIMEOUT = 180

#: Subprocess timeout, seconds, for the availability probe. Below the
#: startup checks' 45 s deadline, so the probe reports its own result.
VENV_PROBE_TIMEOUT = 20

#: The engines this module can run. Recorded in the result dict.
ENGINE_NLM = "cv2-nlmeans"
ENGINE_MEDIAN = "pil-median"

#: Why the median fallback ran (plain words). The loading screen shows the
#: first two and docs/USER_MANUAL.md quotes them; the other two are only
#: in the result dict.
REASON_NO_VENV = "the filmscan venv is not installed"
REASON_PROBE_FAILED = "OpenCV denoising could not run in the filmscan venv"
REASON_RUN_FAILED = "the filmscan venv denoise run failed"
REASON_TIMED_OUT = "the filmscan venv denoise run did not finish in time"

#: One sentence per engine (docs/USER_MANUAL.md quotes them). The panel
#: note and the save message use these fixed wordings: they learn only
#: WHICH engine ran (``studio.ops.record_engine``), not why. Only the
#: fallback needs saying in a save message (``studio.ops.noise_reduction``).
ENGINE_NLM_NOTE = "Noise reduction runs as edge-preserving non-local means in the filmscan venv."
ENGINE_MEDIAN_NOTE = (
    "Noise reduction: median-filter fallback — non-local means in the "
    "filmscan venv did not run."
)
#: The result dict's fallback note, which can say why (a ``REASON_*``).
ENGINE_MEDIAN_REASON_NOTE = "Noise reduction: median-filter fallback — {reason}."

#: Median-filter strength range of ``adjust.reduce_grain``.
MEDIAN_MAX_STRENGTH = 7

#: Cached probe answer (a dict, see :func:`check`), guarded by ``_LOCK``.
_CHECK_CACHE = None
_LOCK = threading.Lock()


def check():
    """Whether the venv engine can run: ``{"available", "engine", "reason"}``.

    ``engine`` is :data:`ENGINE_NLM` when available, else
    :data:`ENGINE_MEDIAN` with ``reason`` saying why. The probe runs once
    per process and is cached; concurrent callers wait for the one probe.
    Blocks for up to :data:`VENV_PROBE_TIMEOUT` seconds the first time:
    never call it on the GTK thread. Never raises.
    """
    global _CHECK_CACHE
    with _LOCK:
        if _CHECK_CACHE is None:
            _CHECK_CACHE = _probe()
        return dict(_CHECK_CACHE)


def cached_check():
    """The cached :func:`check` answer, or None when no probe has finished.

    Never probes and never blocks on a probe, so the UI thread may call it.
    """
    cache = _CHECK_CACHE
    return None if cache is None else dict(cache)


def available():
    """True when the venv engine can run (probes once; see :func:`check`)."""
    return check()["available"]


def _result(available_now, reason=None):
    return {
        "available": available_now,
        "engine": ENGINE_NLM if available_now else ENGINE_MEDIAN,
        "reason": None if available_now else reason,
    }


def _probe():
    """Run the venv script's ``--probe`` mode (uncached). Never raises."""
    if not VENV_PYTHON.is_file():
        return _result(False, REASON_NO_VENV)
    try:
        run = subprocess.run(
            [str(VENV_PYTHON), str(VENV_SCRIPT), "--probe"],
            capture_output=True,
            timeout=VENV_PROBE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return _result(False, REASON_PROBE_FAILED)
    if run.returncode != 0:
        return _result(False, REASON_PROBE_FAILED)
    return _result(True)


def median_strength(luminance, color):
    """The ``adjust.reduce_grain`` strength (0..7) the fallback uses.

    The median filter cannot tell brightness noise from colour noise, so
    it follows the stronger of the two; any non-zero strength filters.
    """
    strongest = max(float(luminance), float(color))
    return int(math.ceil(MEDIAN_MAX_STRENGTH * strongest / 100.0))


def fallback(image, luminance, color):
    """The median-filter fallback on a NEW image ("L" or "RGB")."""
    return adjust.reduce_grain(image, median_strength(luminance, color))


def run_venv(image, luminance, color, detail):
    """Denoise ``image`` in the venv: ``(new_image, None)`` or ``(None, reason)``.

    ``image`` is "L" or "RGB". Does not consult the probe. Never raises;
    the input is never mutated or closed.
    """
    if image.mode not in ("L", "RGB") or 0 in image.size:
        return None, REASON_RUN_FAILED
    before = image.tobytes()
    try:
        with tempfile.TemporaryDirectory(prefix="lumenosity-denoise-") as tmp:
            tmp = Path(tmp)
            input_path = tmp / "in.tiff"
            output_path = tmp / "out.tiff"
            image.save(input_path, format="TIFF")
            run = subprocess.run(
                [
                    str(VENV_PYTHON),
                    str(VENV_SCRIPT),
                    str(input_path),
                    str(output_path),
                    repr(float(luminance)),
                    repr(float(color)),
                    repr(float(detail)),
                ],
                capture_output=True,
                timeout=VENV_TIMEOUT,
            )
            if run.returncode != 0 or not output_path.is_file():
                return None, REASON_RUN_FAILED
            with Image.open(output_path) as opened:
                opened.load()
                if opened.size != image.size or opened.mode != image.mode:
                    return None, REASON_RUN_FAILED
                result = opened.copy()
    except subprocess.TimeoutExpired:
        return None, REASON_TIMED_OUT
    except (OSError, subprocess.SubprocessError, ValueError, Image.DecompressionBombError):
        return None, REASON_RUN_FAILED
    if image.tobytes() != before:
        return None, REASON_RUN_FAILED
    return result, None


def denoise(image, luminance, color, detail):
    """Reduce grain and noise; returns ``{"image", "engine", "reason", "note"}``.

    ``luminance``, ``color`` and ``detail`` are 0..100 (validated by the
    op). ``image`` comes back as a NEW image in a work mode ("L", or "RGB"
    for anything else, as ``adjust.reduce_grain`` does). ``engine`` is
    :data:`ENGINE_NLM` or :data:`ENGINE_MEDIAN`; for the fallback,
    ``reason`` says why and ``note`` is the sentence the UI shows. Never
    raises on a venv failure.
    """
    work = adjust._work_copy(image)
    status = check()
    reason = status["reason"]
    if status["available"]:
        result, reason = run_venv(work, luminance, color, detail)
        if result is not None:
            return {
                "image": result,
                "engine": ENGINE_NLM,
                "reason": None,
                "note": ENGINE_NLM_NOTE,
            }
    return {
        "image": fallback(work, luminance, color),
        "engine": ENGINE_MEDIAN,
        "reason": reason,
        "note": ENGINE_MEDIAN_REASON_NOTE.format(reason=reason),
    }
