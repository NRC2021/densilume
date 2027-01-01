"""Negative Vibes adapter — wraps the nv-cli headless renderer.

nv-cli (from the Negative Vibes project) renders raw scans through the
nv-process pipeline: film-base estimation, inversion, auto levels, dust
removal and deconvolution.
"""

import os
from pathlib import Path
from typing import Optional

from .. import app_dirs
from ._common import (
    command_to_str,
    manifest_tool_version,
    package_result,
    snapshot_files,
)
from .base import BaseAdapter, ConversionResult, run_tool


class NegativeVibesAdapter(BaseAdapter):
    """Adapter for the Negative Vibes nv-cli render pipeline."""

    name = "negative_vibes"
    description = "Negative Vibes nv-cli render (inversion, auto levels, dust removal)."

    def __init__(self, cli_path=None):
        self.tool_path = str(cli_path or app_dirs.find_tool("bin/nv-cli"))

    def is_available(self) -> bool:
        """True if the nv-cli binary exists and is executable."""
        path = Path(self.tool_path)
        return path.exists() and os.access(str(path), os.X_OK)

    def convert(
        self,
        input_path: str,
        output_dir: str,
        options: Optional[dict] = None,
    ) -> ConversionResult:
        """Render the scan with nv-cli and package the outputs."""
        options = options or {}
        warnings = self.validate_input(input_path)
        out_dir = Path(output_dir)
        version = manifest_tool_version("nv-cli")

        if not Path(input_path).exists():
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )
        if not self.is_available():
            warnings.append(f"nv-cli not found or not executable: {self.tool_path}")
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        before = snapshot_files(out_dir)
        output_ext = str(options.get("output_ext", "ppm"))
        out_path = out_dir / f"negative_vibes.{output_ext}"
        command = [
            self.tool_path,
            "render",
            str(input_path),
            "-o",
            str(out_path),
            "--dpi",
            str(options.get("dpi", 400)),
        ]
        if options.get("diagnose", True):
            command.append("--diagnose")
        # Optional value flags, passed straight through when set.
        value_flags = {
            "image_type": "--image-type",
            "profile": "--profile",
            "film_base": "--film-base",
            "exposure": "--exposure",
            "black_point": "--black-point",
            "white_point": "--white-point",
            "midtone": "--midtone",
            "deconvolve": "--deconvolve",
        }
        for key, flag in value_flags.items():
            if options.get(key) is not None:
                command += [flag, str(options[key])]
        # Optional boolean flags (render with the tool's defaults otherwise).
        if options.get("no_auto_crop"):
            command.append("--no-auto-crop")
        if options.get("no_auto_tone"):
            command.append("--no-auto-tone")
        timeout = int(options.get("timeout", 600))
        exit_code, _, stderr, duration = run_tool(command, timeout=timeout)
        if exit_code != 0:
            warnings.append(
                f"nv-cli render failed (exit {exit_code}): {stderr.strip()[:500]}"
            )
        elif not out_path.exists():
            warnings.append("nv-cli exited 0 but the expected output is missing")
        return package_result(
            self.name,
            version,
            command_to_str(command),
            exit_code,
            duration,
            out_dir,
            warnings,
            before,
        )
