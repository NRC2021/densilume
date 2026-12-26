"""Output bit-depth conversion (GitHub issue #32).

The V550 capture path is 8-bit only (a verified epkowa driver
limitation — see ADR-0006), so this module is the OUTPUT side of
the owner's bit-depth request: it converts an 8-bit scan into
honestly-labeled deeper files — 16-bit grayscale, 48-bit RGB or
64-bit RGBA — without ever touching the original.

Honesty rules (same philosophy as the converter adapters — the app
never claims capabilities the machine cannot deliver):

- "8" is a byte-for-byte copy: no conversion, no pretence.
- The deeper formats are upconversions of 8-bit data — each 8-bit
  value v is widened to v * 257, mapping 0..255 onto the full
  0..65535 range — and every converted TIFF carries ``DEPTH_NOTE``
  in its description tag saying exactly that.

Backends, by depth:

- "8" — stdlib ``shutil.copyfile`` (backend "copy").
- "16-gray" — system PIL writes a 16-bit grayscale TIFF (mode
  ``I;16``) (backend "pil").
- "48-rgb" / "64-rgba" — system PIL cannot write multi-channel
  16-bit TIFFs, so these run the standalone
  ``studio/depth_venv_script.py`` under the sanctioned filmscan
  venv (numpy + tifffile) as a subprocess; the venv is never
  imported into studio code (hard constraint #4). When the venv is
  absent these depths honestly drop out of
  :func:`available_depths` (backend "venv").

The input scan is only ever opened read-only; this module never
writes to it. ``convert_depth`` snapshots the input's
(size, mtime) at entry and re-checks it at exit, so the returned
``input_unchanged`` is verified, not assumed — and an output path
that would overwrite the input is refused outright (the project's
"original scans are never modified" rule).

This module never imports GTK so it stays headless-testable
exactly like ``studio/framedetect.py`` and ``studio/icc.py``.

Issue: https://github.com/NRC2021/densilume/issues/32

Run from the repo root:

    python3 -m unittest tests.test_depth -v
"""

import array
import math
import os
import shutil
import subprocess
from pathlib import Path

from PIL import Image

#: Selectable output depth ids, in UI order.
OUTPUT_DEPTHS = ("8", "16-gray", "48-rgb", "64-rgba")

#: Human labels for each depth id (UI text). Each label states
#: exactly what the output file contains.
DEPTH_LABELS = {
    "8": "8-bit RGB (no conversion)",
    "16-gray": "16-bit grayscale",
    "48-rgb": "48-bit RGB (16-bit per channel)",
    "64-rgba": "64-bit RGBA (16-bit per channel)",
}

#: Depth ids that need no venv: 8-bit passthrough and PIL 16-bit
#: grayscale. The Scan pane offers these until the venv probe answers
#: (issue #176).
ALWAYS_AVAILABLE_DEPTHS = ("8", "16-gray")

#: Honest note embedded in converted TIFFs and shown in the UI:
#: the capture itself is 8-bit, deeper outputs are upconverted.
DEPTH_NOTE = (
    "Capture is 8-bit (verified V550/epkowa limit); output files "
    "are upconverted after the scan."
)

#: The sanctioned filmscan venv (numpy + tifffile). Invoked by
#: subprocess only — never imported into studio code.
VENV_PYTHON = Path.home() / ".venvs" / "filmscan" / "bin" / "python"

#: The standalone script the venv python runs for 48/64-bit output
#: (it imports tifffile/numpy freely and never imports studio).
VENV_SCRIPT = Path(__file__).with_name("depth_venv_script.py")

#: Subprocess timeout, seconds, for one venv conversion.
VENV_TIMEOUT = 120

#: Subprocess timeout, seconds, for the venv availability probe.
VENV_PROBE_TIMEOUT = 30

#: 8-bit v widened to 16-bit: v * 257 maps 0..255 onto 0..65535.
WIDEN_FACTOR = 257

#: bits_per_sample reported per depth id.
_BITS_PER_SAMPLE = {
    "8": 8,
    "16-gray": 16,
    "48-rgb": [16, 16, 16],
    "64-rgba": [16, 16, 16, 16],
}

#: mode argument the venv script expects, per depth id.
_VENV_MODE = {"48-rgb": "48", "64-rgba": "64"}

#: Module-level cache for :func:`venv_available` (computed once
#: per process; tests may pre-seed or reset it).
_VENV_CACHE = None


def venv_available() -> bool:
    """True when the filmscan venv can run tifffile + numpy.

    The probe (one ``import tifffile, numpy`` subprocess) runs once
    per process and the result is cached in the module global
    ``_VENV_CACHE`` (``None`` means "not probed yet"). Never raises.
    """
    global _VENV_CACHE
    if _VENV_CACHE is None:
        _VENV_CACHE = _probe_venv()
    return _VENV_CACHE


def _probe_venv() -> bool:
    """Run the actual availability check (uncached)."""
    if not VENV_PYTHON.is_file():
        return False
    try:
        probe = subprocess.run(
            [str(VENV_PYTHON), "-c", "import tifffile, numpy"],
            capture_output=True,
            timeout=VENV_PROBE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def available_depths() -> tuple:
    """Depth ids selectable right now, in UI order.

    8-bit passthrough and PIL 16-bit grayscale are always
    available; 48/64-bit TIFF writing needs the filmscan venv and
    honestly drops out of the list when it is absent.
    """
    depths = ALWAYS_AVAILABLE_DEPTHS
    if venv_available():
        depths += ("48-rgb", "64-rgba")
    return depths


#: Grey modes whose values sit on the 16-bit 0..65535 scale: the modes
#: Pillow opens a 16-bit greyscale file in, and its 32-bit integer "I".
WIDE_GREY_MODES = ("I;16", "I;16L", "I;16B", "I;16N", "I")


def narrow_to_8bit(image):
    """An 8-bit ``"L"`` copy of a 16-bit (or 32-bit integer) grey image.

    Each value v becomes ``round(v / WIDEN_FACTOR)``, the inverse of the
    "16-gray" upconversion, so an upconverted file comes back exactly;
    values outside 0..65535 clamp to 0 or 255. Pillow's own
    ``convert("L")`` / ``convert("RGB")`` clip these modes at 255 instead,
    which turns every tone white (issue #196). Any other mode is returned
    as it is (the same object), so 8-bit callers are unaffected. The input
    is never mutated.
    """
    if image.mode not in WIDE_GREY_MODES:
        return image
    wide = image if image.mode == "I" else image.convert("I")
    return wide.point(lambda value: value * (1 / WIDEN_FACTOR) + 0.5).convert("L")


def convert_depth(input_path, output_path, depth) -> dict:
    """Convert an 8-bit capture to the requested output depth.

    Never raises: every failure — unknown depth, missing input, an
    output that would overwrite the input, unreadable image, absent
    venv, subprocess failure — comes back as an error dict with the
    same keys as a success result, in the style of
    ``studio/framedetect.py``.

    The input is only ever opened read-only. Its (size, mtime) is
    snapshotted at entry and re-checked at exit, so
    ``input_unchanged`` in the result is verified rather than
    assumed.

    Returns a dict with:

    - ``success``: bool
    - ``error``: ``None`` on success, a description on failure
    - ``depth``: the requested depth id, as passed in
    - ``backend``: ``"copy"`` | ``"pil"`` | ``"venv"``, ``None`` on
      failure
    - ``bits_per_sample``: ``8`` | ``16`` | ``[16, 16, 16]`` |
      ``[16, 16, 16, 16]``, ``None`` on failure
    - ``output_path``: str of the requested output path
    - ``input_unchanged``: verified True/False
    """
    before = _snapshot(input_path)
    try:
        output_repr = str(output_path)
    except Exception:
        output_repr = "<unprintable output path>"
    result = {
        "success": False,
        "error": None,
        "depth": depth,
        "backend": None,
        "bits_per_sample": None,
        "output_path": output_repr,
        "input_unchanged": True,
    }
    try:
        if depth not in OUTPUT_DEPTHS:
            result["error"] = (
                f"unknown depth {depth!r}; expected one of "
                + ", ".join(OUTPUT_DEPTHS)
            )
            return result
        source = Path(input_path)
        target = Path(output_path)
        if not source.is_file():
            result["error"] = f"input file not found: {input_path}"
            return result
        if _same_file(source, target):
            result["error"] = (
                "output path would overwrite the original scan; "
                "choose a different output file"
            )
            return result

        if depth == "8":
            _copy_passthrough(source, target)
            backend, bits = "copy", _BITS_PER_SAMPLE["8"]
        elif depth == "16-gray":
            _write_16bit_gray(source, target)
            backend, bits = "pil", _BITS_PER_SAMPLE["16-gray"]
        else:
            if not venv_available():
                result["error"] = (
                    f"{DEPTH_LABELS[depth]} needs the filmscan venv "
                    f"({VENV_PYTHON}), which is not available"
                )
                return result
            _run_venv_conversion(source, target, depth)
            backend, bits = "venv", _BITS_PER_SAMPLE[depth]

        result["success"] = True
        result["backend"] = backend
        result["bits_per_sample"] = bits
        return result
    except Exception as e:
        result["success"] = False
        result["error"] = str(e) or repr(e)
        return result
    finally:
        result["input_unchanged"] = _snapshot(input_path) == before


# --- internals ---------------------------------------------------------


def _snapshot(path):
    """(size, mtime) of a file, or None when it cannot be stated."""
    try:
        stat = os.stat(path)
        return (stat.st_size, stat.st_mtime)
    except Exception:
        return None


def _same_file(source: Path, target: Path) -> bool:
    """True when source and target name the same file on disk."""
    try:
        if source.exists() and target.exists():
            return os.path.samefile(source, target)
    except OSError:
        pass
    return os.path.abspath(source) == os.path.abspath(target)


def _ensure_parent(target: Path) -> None:
    """Create the output file's parent directory if needed."""
    parent = os.path.dirname(os.path.abspath(str(target)))
    if parent:
        os.makedirs(parent, exist_ok=True)


#: TIFF tag numbers for the resolution (issue #283).
_X_RESOLUTION = 282
_Y_RESOLUTION = 283


def usable_dpi(raw):
    """A resolution as a tuple of floats, or None when it is not usable.

    Issue #385: the one rule for "a usable dpi" (PR #366 review). ``raw``
    is what PIL keeps in ``info["dpi"]``: a number or a pair, where a
    0/0 or 1/0 tag is NaN or cannot be turned into a float at all
    (``ZeroDivisionError``, depending on the Pillow). Every value must be
    positive and finite, else the whole value counts as missing. Never
    raises: a bad tag in a file is data, not a bad parameter.
    """
    if raw is None:
        return None
    try:
        if isinstance(raw, (tuple, list)):
            values = tuple(float(v) for v in raw)
        else:
            values = (float(raw),)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if values and all(math.isfinite(v) and v > 0 for v in values):
        return values
    return None


def recorded_dpi(path):
    """The dpi a TIFF at ``path`` records, or None when it records none.

    Issue #283: PIL reads a file without resolution tags as 1 dpi, so
    ``info["dpi"]`` alone cannot tell "1 dpi" from "no resolution".
    This checks the X/Y resolution tags first, and returns PIL's dpi
    (centimetres converted to inches) only when they are there. Never
    raises: an unreadable file is None too, and so is a resolution that is
    not a positive, finite number (a 0/0 or 1/0 tag, which Pillow reads as
    NaN or cannot divide; PR #366 review).
    """
    try:
        with Image.open(str(path)) as im:
            tags = getattr(im, "tag_v2", {})
            if _X_RESOLUTION not in tags or _Y_RESOLUTION not in tags:
                return None
            dpi = im.info.get("dpi")
    except (OSError, ValueError):
        return None
    return usable_dpi(dpi)


def _copy_passthrough(source: Path, target: Path) -> None:
    """Byte-for-byte copy of the original — no conversion at all."""
    _ensure_parent(target)
    shutil.copyfile(source, target)


def _write_16bit_gray(source: Path, target: Path) -> None:
    """Write a 16-bit grayscale TIFF from an 8-bit scan, PIL only.

    The image is converted to "L" and each value v widened to
    ``v * WIDEN_FACTOR`` (0..255 onto 0..65535) in an
    ``array.array("H")``; ``Image.frombytes`` builds the 16-bit
    image, saved with the source's dpi (issue #208). ``DEPTH_NOTE`` is
    saved as the TIFF description tag when
    the PIL build accepts the kwarg — the note is a nicety and is
    never allowed to fail an otherwise correct save.
    """
    with Image.open(source) as im:
        gray = im.convert("L")
        size = gray.size
        raw = gray.tobytes()
        # Keep the capture's resolution (issue #208): PIL reports it as
        # dpi (centimetre units are converted) and writes it in inches.
        dpi = im.info.get("dpi")

    widened = array.array("H", (value * WIDEN_FACTOR for value in raw))
    image16 = Image.frombytes("I;16", size, widened.tobytes())

    extra = {"dpi": tuple(float(v) for v in dpi)} if dpi else {}

    _ensure_parent(target)
    try:
        image16.save(str(target), format="TIFF", description=DEPTH_NOTE, **extra)
    except Exception:
        # This PIL build rejects the description kwarg (or chokes on
        # it): save a correct file without the note rather than fail.
        image16.save(str(target), format="TIFF", **extra)


def _run_venv_conversion(source: Path, target: Path, depth) -> None:
    """Run depth_venv_script.py under the filmscan venv python.

    Raises on any failure (missing script, nonzero exit, timeout);
    the caller's never-raise contract turns it into an error dict.
    """
    if not VENV_SCRIPT.is_file():
        raise FileNotFoundError(f"venv helper script not found: {VENV_SCRIPT}")
    _ensure_parent(target)
    completed = subprocess.run(
        [
            str(VENV_PYTHON),
            str(VENV_SCRIPT),
            str(source),
            str(target),
            _VENV_MODE[depth],
        ],
        capture_output=True,
        text=True,
        timeout=VENV_TIMEOUT,
    )
    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip().splitlines()
        detail = stderr[-1] if stderr else f"exit code {completed.returncode}"
        raise RuntimeError(f"venv depth conversion failed: {detail}")
