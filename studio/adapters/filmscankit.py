"""FilmScanKit adapter — wraps the local FilmScanKit venv.

FilmScanKit is a pre-existing local project. Its CLI only imports cleanly
when run with the project directory as cwd, so the adapter always spawns
the venv python with cwd set to the project root.
"""

import os
import re
from pathlib import Path
from typing import Optional

from ._common import (
    manifest_tool_version,
    package_result,
    snapshot_files,
)
from ._common import command_to_str as join_command
from .base import BaseAdapter, ConversionResult, run_tool

FILMSCANKIT_DIR = Path.home() / "Applications" / "FilmScanKit"
FILMSCANKIT_PYTHON = Path.home() / ".venvs" / "filmscan" / "bin" / "python"


class FilmScanKitAdapter(BaseAdapter):
    """Adapter for the FilmScanKit processing pipeline (local venv)."""

    name = "filmscankit"
    description = "FilmScanKit process pipeline (local venv, negative inversion)."

    def __init__(self, project_dir=None, python_path=None):
        self.project_dir = str(project_dir or FILMSCANKIT_DIR)
        self.python_path = str(python_path or FILMSCANKIT_PYTHON)
        self.tool_path = self.python_path

    def is_available(self) -> bool:
        """True if the venv python and the filmscan package are present."""
        python = Path(self.python_path)
        if not (python.exists() and os.access(str(python), os.X_OK)):
            return False
        return (Path(self.project_dir) / "filmscan" / "cli.py").exists()

    def _tool_version(self) -> str:
        """Parse __version__ from the package without importing it."""

        try:
            text = (Path(self.project_dir) / "filmscan" / "__init__.py").read_text()
            match = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', text)
            if match:
                return match.group(1)
        except OSError:
            pass
        return manifest_tool_version("filmscankit")

    def convert(
        self,
        input_path: str,
        output_dir: str,
        options: Optional[dict] = None,
    ) -> ConversionResult:
        """Process the scan with FilmScanKit and package the outputs."""
        options = options or {}
        warnings = self.validate_input(input_path)
        out_dir = Path(output_dir)
        version = self._tool_version()

        if not Path(input_path).exists():
            return package_result(
                self.name, version, "(not run)", -1, 0.0, out_dir, warnings
            )
        if not self.is_available():
            warnings.append(
                f"FilmScanKit venv or project not found: {self.python_path} / "
                f"{self.project_dir}"
            )
            return package_result(
                self.name, version, "(not run)", -1, 0.0, out_dir, warnings
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        before = snapshot_files(out_dir)
        command = [
            self.python_path,
            "-m",
            "filmscan.cli",
            "process",
            str(input_path),
            "--out",
            str(out_dir),
            "--film",
            str(options.get("film", "color_negative")),
            "--layout",
            str(options.get("layout", "none")),
        ]
        if options.get("negative", True):
            command.append("--negative")
        timeout = int(options.get("timeout", 600))
        # filmscan only imports with the project directory as cwd.
        exit_code, _, stderr, duration = run_tool(
            command, timeout=timeout, cwd=self.project_dir
        )
        if exit_code != 0:
            warnings.append(
                f"FilmScanKit process failed (exit {exit_code}): {stderr.strip()[-500:]}"
            )
        return package_result(
            self.name,
            version,
            f"(cwd: {self.project_dir}) " + join_command(command),
            exit_code,
            duration,
            out_dir,
            warnings,
            before,
        )
