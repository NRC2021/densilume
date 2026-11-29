"""Adapter contract for Pickle Negatives Studio.

Every converter adapter implements this uniform interface. Adapters are
black-box wrappers around existing tools — they invoke the tool via subprocess,
capture results, and return outputs plus a manifest. No algorithm
reimplementation, no modification of the original scan file.
"""

import hashlib
import json
import os
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class ConversionResult:
    """Result of a single adapter conversion run."""

    adapter_name: str
    tool_version: str
    command: str
    exit_code: int
    duration_seconds: float
    outputs: List[str] = field(default_factory=list)
    output_hashes: dict = field(default_factory=dict)
    image_stats: dict = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)
    manifest_path: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "adapter": self.adapter_name,
            "tool_version": self.tool_version,
            "command": self.command,
            "exit_code": self.exit_code,
            "duration_seconds": round(self.duration_seconds, 3),
            "outputs": self.outputs,
            "output_hashes": self.output_hashes,
            "image_stats": self.image_stats,
            "warnings": self.warnings,
        }

    def save_manifest(self, manifest_dir: str) -> str:
        """Write the conversion manifest as JSON next to the outputs."""
        manifest_dir = Path(manifest_dir)
        manifest_dir.mkdir(parents=True, exist_ok=True)
        name = f"{self.adapter_name}_manifest.json"
        path = manifest_dir / name
        path.write_text(json.dumps(self.to_dict(), indent=2) + "\n")
        self.manifest_path = str(path)
        return str(path)


def sha256_file(path: str) -> str:
    """Compute SHA-256 of a file without loading it all into memory."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def image_stats(image_path: str) -> dict:
    """Compute basic image statistics using PIL (already available)."""
    try:
        from PIL import Image, ImageStat
        im = Image.open(image_path)
        result = {
            "format": im.format,
            "mode": im.mode,
            "size": list(im.size),
        }
        if im.mode in ("RGB", "RGBA"):
            rgb = im.convert("RGB")
            stats = ImageStat.Stat(rgb)
            result["mean_rgb"] = [round(v, 2) for v in stats.mean]
            result["stddev_rgb"] = [round(v, 2) for v in stats.stddev]
        elif im.mode == "L":
            stats = ImageStat.Stat(im)
            result["mean"] = round(stats.mean[0], 2)
            result["stddev"] = round(stats.stddev[0], 2)
        im.close()
        return result
    except Exception as e:
        return {"error": str(e)}


def run_tool(
    command: List[str],
    timeout: int = 600,
    cwd: Optional[str] = None,
    env_extra: Optional[dict] = None,
) -> tuple:
    """Run an external tool and capture stdout/stderr/exit code."""
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    start = time.time()
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
            env=env,
        )
        return proc.returncode, proc.stdout, proc.stderr, time.time() - start
    except subprocess.TimeoutExpired:
        return -1, "", f"timeout after {timeout}s", time.time() - start
    except FileNotFoundError:
        return -1, "", f"tool not found: {command[0]}", time.time() - start


class BaseAdapter(ABC):
    """Abstract base class for all converter adapters."""

    name: str = "base"
    description: str = ""
    tool_path: str = ""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if the underlying tool is present and runnable."""
        ...

    @abstractmethod
    def convert(
        self,
        input_path: str,
        output_dir: str,
        options: Optional[dict] = None,
    ) -> ConversionResult:
        """Convert a scan TIFF and return a ConversionResult.

        Args:
            input_path: Path to the original scan file (never modified).
            output_dir: Directory to write converted outputs and manifest.
            options: Adapter-specific options dict.
        """
        ...

    def validate_input(self, input_path: str) -> List[str]:
        """Check the input file exists and is a readable image. Returns warnings."""
        warnings = []
        p = Path(input_path)
        if not p.exists():
            warnings.append(f"Input file does not exist: {input_path}")
            return warnings
        try:
            from PIL import Image
            im = Image.open(input_path)
            im.close()
        except Exception as e:
            warnings.append(f"Cannot open input as image: {e}")
        return warnings
