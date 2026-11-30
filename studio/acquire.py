"""Scanner acquisition module for Pickle Negatives Studio.

Wraps `scanimage` / SANE `epkowa` for 8-bit acquisition from the
Epson Perfection V550. 16-bit acquisition is a verified limitation
(see ADR-0006); this module enforces 8-bit and warns if the user
attempts higher bit depths.

Beyond the single-shot `scan_8bit`, this module also provides the
frame-level acquisition plumbing for the preview-window feature
(issue #33):

- `preview_scan` — fast native preview (`--preview=yes`) of the full
  platen, reporting the image's real DPI so callers can map preview
  pixels to platen millimetres.
- `scan_frame` — one frame (a sub-area of the platen in mm) with a
  brightness control and platen-bounds clamping.
- `scan_frames` — sequential multi-frame / multi-pass orchestration
  with per-frame error isolation, cancellation and progress
  callbacks.

No scanner access occurs on import. All operations are explicit.
"""

import re
import subprocess
import time
from pathlib import Path
from typing import Callable, List, Optional

from PIL import Image


class ScannerNotReady(Exception):
    """Raised when the scanner is not detected or not responsive."""
    pass


class AcquisitionError(Exception):
    """Raised when a scan attempt fails."""
    pass


class ScannerInfo:
    """Information about a detected scanner."""

    def __init__(self, device_name: str, model: str, backend: str):
        self.device_name = device_name
        self.model = model
        self.backend = backend

    def __repr__(self):
        return f"ScannerInfo({self.device_name!r}, model={self.model!r}, backend={self.backend!r})"


def list_scanners(timeout: int = 30) -> List[ScannerInfo]:
    """Run `scanimage -L` and return detected scanners.

    Returns an empty list if none are found. Does not raise on
    absence — the caller decides whether absence is an error.
    """
    try:
        proc = subprocess.run(
            ["scanimage", "-L"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except FileNotFoundError:
        return []
    except subprocess.TimeoutExpired:
        return []

    scanners = []
    for line in proc.stdout.splitlines():
        # Format: device `epkowa:interpreter:001:041' is a Epson Perfection V550 Photo flatbed scanner
        match = re.match(
            r"device [`']([^`']+)' is a (.+?) (?:flatbed scanner|film scanner)",
            line.strip(),
        )
        if match:
            device_name = match.group(1)
            model = match.group(2)
            backend = device_name.split(":")[0] if ":" in device_name else "unknown"
            scanners.append(ScannerInfo(device_name, model, backend))
    return scanners


def is_scanner_healthy(timeout: int = 30) -> bool:
    """Check if a V550 is detected with a proper model name (not 'unknown model')."""
    scanners = list_scanners(timeout)
    for s in scanners:
        if "V550" in s.model and "unknown" not in s.model.lower():
            return True
    return False


# Platen bounds in millimetres, as accepted by the epkowa geometry
# options (-l/-t/-x/-y).
PLATEN_MAX_X_MM = 215.9
PLATEN_MAX_Y_MM = 297.18


def _detect_v550(timeout: int = 30) -> Optional[str]:
    """Return the SANE device name of a healthy V550, or None.

    Mirrors the detection inside `scan_8bit` (same filter, same
    first-match choice) so the newer entry points stay consistent
    with it.
    """
    for s in list_scanners(timeout):
        if "V550" in s.model and "unknown" not in s.model.lower():
            return s.device_name
    return None


def scan_8bit(
    output_path: str,
    device: Optional[str] = None,
    resolution: int = 400,
    area: Optional[tuple] = None,
    source: str = "Flatbed",
    film_type: Optional[str] = None,
    timeout: int = 600,
    *,
    brightness: int = 0,
) -> dict:
    """Acquire an 8-bit Color scan from the V550 via `scanimage`.

    Args:
        output_path: Where to write the TIFF.
        device: SANE device name (auto-detected if None).
        resolution: DPI (400, 800, 1600, or 3200 for epkowa).
        area: (left, top, width, height) in mm. None = full platen.
        source: "Flatbed" or "Transparency Unit".
        film_type: "Positive Film", "Negative Film", or None.
        timeout: Maximum seconds to wait.
        brightness: -100..100 exposure shift passed to the backend as
            `--brightness`. 0 (the default) omits the flag entirely, so
            the command stays identical to the pre-brightness format.

    Returns:
        dict with keys: exit_code, bytes_read, duration, output_path, command

    Raises:
        ScannerNotReady: If no V550 is detected.
        AcquisitionError: If the scan fails.
    """
    if device is None:
        scanners = list_scanners()
        v550 = [s for s in scanners if "V550" in s.model and "unknown" not in s.model.lower()]
        if not v550:
            raise ScannerNotReady(
                "No Epson Perfection V550 detected. "
                "Power-cycle the scanner and wait for a solid green light."
            )
        device = v550[0].device_name

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "scanimage",
        "-d", device,
        "--mode", "Color",
        "--depth", "8",
        "--resolution", str(resolution),
        "--source", source,
        "--format", "tiff",
        "-o", str(output),
    ]

    if area is not None:
        left, top, width, height = area
        cmd.extend(["-l", str(left), "-t", str(top), "-x", str(width), "-y", str(height)])
    else:
        cmd.extend(["-l", "0", "-t", "0", "-x", "215.9", "-y", "297.18"])

    if film_type and source == "Transparency Unit":
        cmd.extend(["--film-type", film_type])

    if brightness:
        cmd.extend(["--brightness", str(brightness)])

    start = time.time()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise AcquisitionError(f"Scan timed out after {timeout}s")
    except FileNotFoundError:
        raise AcquisitionError("scanimage not found")

    duration = time.time() - start
    result = {
        "exit_code": proc.returncode,
        "duration": round(duration, 2),
        "output_path": str(output),
        "command": " ".join(cmd),
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }

    if proc.returncode != 0:
        raise AcquisitionError(
            f"Scan failed (exit {proc.returncode}): {proc.stderr.strip()[:200]}"
        )

    if not output.exists() or output.stat().st_size < 1000:
        raise AcquisitionError("Scan produced no valid output file")

    result["file_size"] = output.stat().st_size
    return result


def preview_scan(
    output_path: str,
    device: Optional[str] = None,
    source: str = "Flatbed",
    film_type: Optional[str] = None,
    timeout: int = 180,
) -> dict:
    """Run a fast native preview scan of the full platen.

    Uses the backend's `--preview=yes` mode at its own fast preview
    resolution — no `--resolution` flag is passed; the backend's
    preview default is the quick path. The image's actual DPI is read
    back from the TIFF so callers can convert preview pixels into
    platen millimetres.

    Args:
        output_path: Where to write the preview TIFF.
        device: SANE device name (auto-detected if None).
        source: "Flatbed" or "Transparency Unit".
        film_type: "Positive Film", "Negative Film", or None
            (only applied for the Transparency Unit, as in `scan_8bit`).
        timeout: Maximum seconds to wait.

    Returns:
        dict with the `scan_8bit`-style keys (exit_code, duration,
        output_path, command, stdout, stderr, file_size) plus:
        "dpi" — (xdpi, ydpi) floats read from the TIFF;
        "dpi_assumed" — True iff the TIFF carried no usable DPI tags
        and the (400.0, 400.0) fallback was used, False otherwise;
        "width" / "height" — the preview image size in pixels.

    Raises:
        ScannerNotReady: If no V550 is detected.
        AcquisitionError: If the scan fails, produces no valid output,
        or the output is not a readable TIFF.
    """
    if device is None:
        device = _detect_v550()
        if device is None:
            raise ScannerNotReady(
                "No Epson Perfection V550 detected. "
                "Power-cycle the scanner and wait for a solid green light."
            )

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        "scanimage",
        "-d", device,
        "--mode", "Color",
        "--depth", "8",
        # epkowa's --preview is a `(yes|no)` option: scanimage only
        # accepts the equals form, `--preview yes` is rejected with
        # "argument without option" (found in live verification #36).
        "--preview=yes",
        "--source", source,
        "--format", "tiff",
        "-o", str(output),
        # Full-platen geometry.
        "-l", "0", "-t", "0", "-x", "215.9", "-y", "297.18",
    ]

    if film_type and source == "Transparency Unit":
        cmd.extend(["--film-type", film_type])

    start = time.time()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise AcquisitionError(f"Preview scan timed out after {timeout}s")
    except FileNotFoundError:
        raise AcquisitionError("scanimage not found")

    duration = time.time() - start
    result = {
        "exit_code": proc.returncode,
        "duration": round(duration, 2),
        "output_path": str(output),
        "command": " ".join(cmd),
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }

    if proc.returncode != 0:
        raise AcquisitionError(
            f"Preview scan failed (exit {proc.returncode}): {proc.stderr.strip()[:200]}"
        )

    if not output.exists() or output.stat().st_size < 1000:
        raise AcquisitionError("Preview scan produced no valid output file")

    result["file_size"] = output.stat().st_size

    try:
        with Image.open(str(output)) as im:
            width, height = im.size
            dpi = im.info.get("dpi")
    except Exception as exc:
        raise AcquisitionError(f"Preview scan output is not a readable TIFF: {exc}")

    # "The tag is missing" is not simply `dpi is None`: Pillow's TIFF
    # reader synthesises (1, 1) when a TIFF carries no XResolution /
    # YResolution tags, and a RESOLUTION_UNIT that is neither inch nor
    # centimetre leaves "dpi" absent entirely. Both mean the file has
    # no usable DPI — fall back to the assumed 400 dpi and say so via
    # "dpi_assumed". (Tag values decode as Pillow IFDRational, a
    # Fraction subclass, so the check is float()-based rather than
    # isinstance-based.)
    xdpi = ydpi = 0.0
    if isinstance(dpi, (tuple, list)) and len(dpi) == 2:
        try:
            xdpi, ydpi = float(dpi[0]), float(dpi[1])
        except (TypeError, ValueError):
            xdpi = ydpi = 0.0
    if xdpi > 1 and ydpi > 1:
        result["dpi"] = (xdpi, ydpi)
        result["dpi_assumed"] = False
    else:
        result["dpi"] = (400.0, 400.0)
        result["dpi_assumed"] = True
    result["width"] = width
    result["height"] = height
    return result


def scan_frame(
    output_path: str,
    area_mm: tuple,
    brightness: int = 0,
    device: Optional[str] = None,
    resolution: int = 400,
    source: str = "Flatbed",
    film_type: Optional[str] = None,
    timeout: int = 600,
) -> dict:
    """Scan one frame — a sub-area of the platen — to its own TIFF.

    `area_mm` is a 4-tuple `(left, top, width, height)` in millimetres.
    Boxes that stick slightly out of the platen (0..215.9 x 0..297.18
    mm) are clamped into bounds and the result records
    `"clamped": True`. Non-numeric values, a non-4-tuple, or a
    degenerate box (zero or negative extent, even after clamping)
    raise `AcquisitionError` before the scanner is ever contacted.

    Args:
        output_path: Where to write the frame TIFF.
        area_mm: (left, top, width, height) in mm.
        brightness: -100..100 exposure shift (0 omits the flag).
        device: SANE device name (auto-detected if None).
        resolution: DPI for the frame scan.
        source: "Flatbed" or "Transparency Unit".
        film_type: "Positive Film", "Negative Film", or None.
        timeout: Maximum seconds to wait.

    Returns:
        `scan_8bit`'s result dict, plus "clamped": True iff the
        requested area was adjusted to fit the platen bounds
        (False otherwise).

    Raises:
        AcquisitionError: For malformed or degenerate areas, and for
        scan failures (same contract as `scan_8bit`).
        ScannerNotReady: If no V550 is detected.
    """
    try:
        left, top, width, height = area_mm
    except (TypeError, ValueError):
        raise AcquisitionError(
            f"area_mm must be a 4-tuple (left, top, width, height) in mm, "
            f"got {area_mm!r}"
        )

    for value in (left, top, width, height):
        if not isinstance(value, (int, float)):
            raise AcquisitionError(
                f"area_mm values must be numeric (mm), got {area_mm!r}"
            )

    # Clamp the box into the platen: left/top into >= 0, the right and
    # bottom edges (left + width, top + height) into <= the platen
    # bounds. Types are preserved when no clamping is needed, so
    # in-bounds integer geometry stays pretty in the command line.
    c_left = min(max(left, 0), PLATEN_MAX_X_MM)
    c_top = min(max(top, 0), PLATEN_MAX_Y_MM)
    c_right = min(max(left + width, 0), PLATEN_MAX_X_MM)
    c_bottom = min(max(top + height, 0), PLATEN_MAX_Y_MM)
    c_width = c_right - c_left
    c_height = c_bottom - c_top

    if c_width <= 0 or c_height <= 0:
        raise AcquisitionError(
            "area_mm is degenerate (zero or negative extent after "
            f"clamping to the platen): {area_mm!r}"
        )

    clamped_area = (c_left, c_top, c_width, c_height)
    clamped = clamped_area != (left, top, width, height)

    result = scan_8bit(
        output_path,
        device=device,
        resolution=resolution,
        area=clamped_area,
        source=source,
        film_type=film_type,
        timeout=timeout,
        brightness=brightness,
    )
    result["clamped"] = clamped
    return result


def _frame_output_path(
    output_pattern: str, index: int, pass_no: int, multi_pass: bool
) -> str:
    """Format the output path for one pass of one frame.

    Single pass: the template as-is. Multi-pass: "_p<pass_no>" is
    inserted before the extension — deterministic naming the caller's
    merge step (studio/hdr.py) relies on.
    """
    base = output_pattern.format(index=index)
    if not multi_pass:
        return base
    stem, dot, ext = base.rpartition(".")
    if dot:
        return f"{stem}_p{pass_no}.{ext}"
    return f"{base}_p{pass_no}"


def scan_frames(
    frames_mm: List[tuple],
    output_pattern: str,
    passes: tuple = (0,),
    resolution: int = 400,
    source: str = "Flatbed",
    film_type: Optional[str] = None,
    on_frame_start: Optional[Callable[[int, int], None]] = None,
    on_frame_done: Optional[Callable[[int, dict], None]] = None,
    frame_timeout: int = 600,
    stop_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """Scan a sequence of frames sequentially, optionally multi-pass.

    Args:
        frames_mm: list of (left, top, width, height) mm 4-tuples, one
            per frame, scanned in order.
        output_pattern: str.format template for the output paths; it
            MUST contain "{index}" (the 1-based frame number), e.g.
            "/outdir/roll_frame{index:02d}.tiff". ValueError is
            raised otherwise, before any scanner interaction.
        passes: brightness offsets applied per pass. With exactly one
            pass, frame i's file is output_pattern.format(index=i).
            With several, pass p (1-based) writes that same path with
            "_p<p>" inserted before the extension (e.g.
            roll_frame01_p2.tiff). The passes are merged into a
            single file later by the caller via studio/hdr.py — not
            by this module.
        resolution: DPI for every frame scan.
        source: "Flatbed" or "Transparency Unit".
        film_type: "Positive Film", "Negative Film", or None.
        on_frame_start(index, total): called in the calling thread
            just before a frame is attempted (never for cancelled
            frames). The UI is expected to wrap it with
            GLib.idle_add.
        on_frame_done(index, frame_result): called in the calling
            thread with every frame's result, including cancelled
            ones.
        frame_timeout: per-scan timeout in seconds.
        stop_check: callable consulted before each frame; a truthy
            return stops the batch — the remaining frames get
            "error": "cancelled" in their results and the overall
            result carries "stopped": True.

    Returns:
        {"frames": [frame results], "stopped": bool, "total": N,
        "completed": N_done} where each frame result is
        {"index": i, "area_mm": tuple, "files": [paths], "error":
        None|str, "duration": float} and N_done counts the frames
        actually attempted (cancelled frames are not attempts).

    One frame's failure does not abort the rest: `AcquisitionError`
    and `ScannerNotReady` are caught per frame and their messages are
    recorded in that frame's "error" while the batch continues.

    Single-scanner contract: this function drives the only scanner
    synchronously, one scan at a time. Callers must not invoke it
    (or any other scan) concurrently.
    """
    if "{index" not in output_pattern:
        raise ValueError(
            "output_pattern must contain '{index}' for the 1-based "
            f"frame number, got {output_pattern!r}"
        )

    multi_pass = len(passes) != 1
    total = len(frames_mm)
    results = []
    completed = 0
    stopped = False

    for i, area_mm in enumerate(frames_mm, start=1):
        if not stopped and stop_check is not None and stop_check():
            stopped = True

        if stopped:
            frame_result = {
                "index": i,
                "area_mm": tuple(area_mm),
                "files": [],
                "error": "cancelled",
                "duration": 0.0,
            }
            results.append(frame_result)
            if on_frame_done is not None:
                on_frame_done(i, frame_result)
            continue

        completed += 1
        if on_frame_start is not None:
            on_frame_start(i, total)

        files = []
        error = None
        start = time.time()
        try:
            for pass_no, offset in enumerate(passes, start=1):
                out_path = _frame_output_path(
                    output_pattern, i, pass_no, multi_pass
                )
                scan_frame(
                    out_path,
                    area_mm,
                    brightness=offset,
                    resolution=resolution,
                    source=source,
                    film_type=film_type,
                    timeout=frame_timeout,
                )
                files.append(out_path)
        except (AcquisitionError, ScannerNotReady) as exc:
            error = str(exc)
        duration = round(time.time() - start, 2)

        frame_result = {
            "index": i,
            "area_mm": tuple(area_mm),
            "files": files,
            "error": error,
            "duration": duration,
        }
        results.append(frame_result)
        if on_frame_done is not None:
            on_frame_done(i, frame_result)

    return {
        "frames": results,
        "stopped": stopped,
        "total": total,
        "completed": completed,
    }


def scan_16bit_unsupported() -> str:
    """Return a human-readable explanation of why 16-bit is unavailable."""
    return (
        "16-bit acquisition is a verified limitation on this V550 path: "
        "epkowa 16-bit transfer fails repeatably, epsonscan2 has no depth "
        "control, and iscan offers no 48-bit option. See ADR-0006 and "
        "research/epson_v550_sane.md. Use 8-bit and allow the converter "
        "adapters to handle bit-depth upconversion."
    )
