"""minilab adapter — wraps `minilab develop`.

minilab develops scans of 35mm negatives: it measures the film base in
the gaps next to the frame, inverts the image, and applies a look. A
strip scan produces one numbered output per detected frame.
"""

import os
from pathlib import Path
from typing import Optional

from .. import app_dirs
from ._common import (
    command_to_str,
    package_result,
    snapshot_files,
)
from .base import BaseAdapter, ConversionResult, run_tool


class MinilabAdapter(BaseAdapter):
    """Adapter for minilab's negative develop command."""

    name = "minilab"
    description = "minilab develop — 35mm negative inversion with looks."

    def __init__(self, cli_path=None):
        self.tool_path = str(cli_path or app_dirs.find_tool("bin/minilab"))
        self._version_cache = None

    def is_available(self) -> bool:
        """True if the binary exists and answers --version."""
        path = Path(self.tool_path)
        if not (path.exists() and os.access(str(path), os.X_OK)):
            return False
        return self._get_version() != "unknown"

    def _get_version(self) -> str:
        """Run `minilab --version` once and cache the parsed result."""
        if self._version_cache is None:
            exit_code, stdout, _, _ = run_tool([self.tool_path, "--version"], timeout=30)
            first_line = stdout.strip().splitlines()[0] if stdout.strip() else ""
            if exit_code == 0 and first_line.startswith("minilab"):
                self._version_cache = first_line.replace("minilab", "", 1).strip()
            else:
                self._version_cache = "unknown"
        return self._version_cache

    def convert(
        self,
        input_path: str,
        output_dir: str,
        options: Optional[dict] = None,
    ) -> ConversionResult:
        """Develop the scan with minilab and package the outputs."""
        options = options or {}
        warnings = self.validate_input(input_path)
        out_dir = Path(output_dir)
        version = self._get_version()

        if not Path(input_path).exists():
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )
        if not self.is_available():
            warnings.append(f"minilab not found or not runnable: {self.tool_path}")
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        before = snapshot_files(out_dir)
        out_path = out_dir / "minilab.tif"
        command = [
            self.tool_path,
            "develop",
            str(input_path),
            str(out_path),
            "--film",
            str(options.get("film", "colour")),
        ]
        # Optional value flags, passed straight through when set.
        value_flags = {
            "look": "--look",
            "depth": "--depth",
            "base": "--base",
            "stock": "--stock",
        }
        for key, flag in value_flags.items():
            if options.get(key) is not None:
                command += [flag, str(options[key])]
        if options.get("whole"):
            command.append("--whole")
        timeout = int(options.get("timeout", 600))
        exit_code, _, stderr, duration = run_tool(command, timeout=timeout)
        if exit_code != 0:
            warnings.append(
                f"minilab develop failed (exit {exit_code}): {stderr.strip()[:500]}"
            )
        elif not out_path.exists() and not list(out_dir.glob("minilab-*.tif")):
            warnings.append("minilab exited 0 but the expected output is missing")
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
