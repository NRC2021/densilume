"""Scanner acquisition module for Pickle Negatives Studio.

Wraps `scanimage` / SANE `epkowa` for 8-bit acquisition from the
Epson Perfection V550. 16-bit acquisition is a verified limitation
(see ADR-0006); this module enforces 8-bit and warns if the user
attempts higher bit depths.

No scanner access occurs on import. All operations are explicit.
"""

import os
import re
import subprocess
import time
from pathlib import Path
from typing import List, Optional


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


def scan_8bit(
    output_path: str,
    device: Optional[str] = None,
    resolution: int = 400,
    area: Optional[tuple] = None,
    source: str = "Flatbed",
    film_type: Optional[str] = None,
    timeout: int = 600,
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


def scan_16bit_unsupported() -> str:
    """Return a human-readable explanation of why 16-bit is unavailable."""
    return (
        "16-bit acquisition is a verified limitation on this V550 path: "
        "epkowa 16-bit transfer fails repeatably, epsonscan2 has no depth "
        "control, and iscan offers no 48-bit option. See ADR-0006 and "
        "research/epson_v550_sane.md. Use 8-bit and allow the converter "
        "adapters to handle bit-depth upconversion."
    )
