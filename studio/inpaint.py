"""Content-aware defect repair via the sanctioned filmscan venv.

``studio.adjust.smart_heal`` calls :func:`heal` for substantial
defect masks; this module runs ``studio/heal_venv_script.py`` under
the filmscan venv python (numpy + tifffile + OpenCV Telea
inpainting) as a subprocess. The venv is never imported into studio
code (hard constraint #4) — exactly the pattern of
``studio/depth.py`` / ``studio/hdr.py``.

Every failure — absent venv, bad arguments, subprocess error, bad
output — comes back as ``None`` so the caller repairs in-process
with its pure-PIL fallback instead. Nothing here ever raises on
failure, and inputs are never mutated.

Import-light: stdlib + PIL only.

Issue: https://github.com/NRC2021/densilume/issues/68
"""

import subprocess
import tempfile
from pathlib import Path

from PIL import Image

#: The sanctioned filmscan venv (numpy + tifffile + cv2). Invoked by
#: subprocess only — never imported into studio code.
VENV_PYTHON = Path.home() / ".venvs" / "filmscan" / "bin" / "python"

#: The standalone script the venv python runs for content-aware repair.
VENV_SCRIPT = Path(__file__).with_name("heal_venv_script.py")

#: Subprocess timeout, seconds, for one repair.
VENV_TIMEOUT = 120

#: Subprocess timeout, seconds, for the venv availability probe.
VENV_PROBE_TIMEOUT = 10

#: Module-level cache for :func:`available` (computed once).
_VENV_CACHE = None


def available() -> bool:
    """True when the filmscan venv can run cv2 + numpy + tifffile.

    The probe (one ``import cv2, numpy, tifffile`` subprocess) runs
    once and is cached for the process lifetime.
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
            [str(VENV_PYTHON), "-c", "import cv2, numpy, tifffile"],
            capture_output=True,
            timeout=VENV_PROBE_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def heal(image: Image, mask: Image):
    """Repair ``image`` where ``mask`` is 255, content-aware.

    ``mask`` is an "L" image the size of ``image``; only its white
    pixels are repaired. Returns a NEW image in ``image``'s mode and
    size, or ``None`` on any failure so the caller can fall back.
    Never raises; the inputs are never mutated or closed.
    """
    if image.mode not in ("L", "RGB") or mask.mode != "L":
        return None
    if image.size != mask.size or image.size[0] == 0 or image.size[1] == 0:
        return None
    if not available() or mask.histogram()[255] == 0:
        return None
    before = image.tobytes()
    try:
        with tempfile.TemporaryDirectory(prefix="lumenosity-heal-") as tmp:
            tmp = Path(tmp)
            image_path = tmp / "image.tiff"
            mask_path = tmp / "mask.tiff"
            output_path = tmp / "out.tiff"
            image.save(image_path)
            mask.save(mask_path)
            run = subprocess.run(
                [
                    str(VENV_PYTHON),
                    str(VENV_SCRIPT),
                    str(image_path),
                    str(mask_path),
                    str(output_path),
                ],
                capture_output=True,
                timeout=VENV_TIMEOUT,
            )
            if run.returncode != 0 or not output_path.is_file():
                return None
            healed = Image.open(output_path)
            healed.load()
            if healed.size != image.size:
                return None
            if healed.mode != image.mode:
                healed = healed.convert(image.mode)
            else:
                healed = healed.copy()
    except (OSError, subprocess.SubprocessError, ValueError, Image.DecompressionBombError):
        return None
    if image.tobytes() != before:
        return None
    return healed
