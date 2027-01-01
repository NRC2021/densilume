"""NegPy adapter — wraps the NegPy AppImage renderer.

NegPy ships as a PyInstaller AppImage. The AppImage is extracted once to a
stable location; afterwards its AppRun entry point renders scans headless
using the offscreen Qt platform plugin and a throwaway user directory, so
no GUI state is ever touched.
"""

import re
import shutil
import tempfile
from pathlib import Path
from typing import List, Optional

from .. import app_dirs
from ._common import (
    command_to_str,
    manifest_tool_version,
    package_result,
    snapshot_files,
)
from .base import BaseAdapter, ConversionResult, run_tool


class NegPyAdapter(BaseAdapter):
    """Adapter for the NegPy negative-inversion renderer (AppImage)."""

    name = "negpy"
    description = "NegPy negative-inversion renderer (AppImage, offscreen Qt)."

    def __init__(self, appimage_path=None, squashfs_dir=None):
        # Each tool file is looked up in the new tools folder first, then
        # in the old one (issue #420). An unpack made under the old name
        # is used as it is; with none anywhere, a fresh one goes to the
        # new folder.
        self.tool_path = str(
            appimage_path or app_dirs.find_tool("bin/NegPy-0.71.1-x86_64.AppImage")
        )
        self.squashfs_dir = str(
            squashfs_dir or app_dirs.find_tool("negpy-squashfs/AppRun").parent
        )

    def is_available(self) -> bool:
        """True if the extracted AppRun or the AppImage itself is present."""
        if (Path(self.squashfs_dir) / "AppRun").exists():
            return True
        return Path(self.tool_path).exists()

    def _tool_version(self) -> str:
        """Version from the persisted manifest, falling back to the filename."""
        version = manifest_tool_version("negpy")
        if version != "unknown":
            return version
        match = re.search(r"NegPy-([0-9][0-9.]*)-", Path(self.tool_path).name)
        return match.group(1) if match else "unknown"

    def _ensure_apprun(self, warnings: List[str]) -> Optional[str]:
        """Return the AppRun path, extracting the AppImage on first use."""
        apprun = Path(self.squashfs_dir) / "AppRun"
        if apprun.exists():
            return str(apprun)
        appimage = Path(self.tool_path)
        if not appimage.exists():
            warnings.append(f"NegPy AppImage not found: {appimage}")
            return None
        # --appimage-extract always writes ./squashfs-root relative to cwd.
        extract_parent = Path(self.squashfs_dir).parent
        try:
            extract_parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            warnings.append(f"cannot create the folder for NegPy's unpack: {exc}")
            return None
        exit_code, _, stderr, _ = run_tool(
            [self.tool_path, "--appimage-extract"],
            timeout=900,
            cwd=str(extract_parent),
        )
        fresh = extract_parent / "squashfs-root"
        if exit_code != 0 or not (fresh / "AppRun").exists():
            warnings.append(
                f"AppImage extraction failed (exit {exit_code}): {stderr.strip()[:300]}"
            )
            return None
        if Path(self.squashfs_dir).exists():
            shutil.rmtree(str(Path(self.squashfs_dir)), ignore_errors=True)
        fresh.rename(self.squashfs_dir)
        apprun = Path(self.squashfs_dir) / "AppRun"
        if not apprun.exists():
            warnings.append("extracted NegPy AppRun is missing")
            return None
        return str(apprun)

    def convert(
        self,
        input_path: str,
        output_dir: str,
        options: Optional[dict] = None,
    ) -> ConversionResult:
        """Render the scan with NegPy and package the outputs."""
        options = options or {}
        warnings = self.validate_input(input_path)
        out_dir = Path(output_dir)
        version = self._tool_version()

        if not Path(input_path).exists():
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )
        if not self.is_available():
            warnings.append(
                "NegPy is not available (no AppImage and no extracted AppRun)"
            )
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )
        apprun = self._ensure_apprun(warnings)
        if apprun is None:
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        before = snapshot_files(out_dir)
        user_dir = Path(tempfile.mkdtemp(prefix="negpy-user-"))
        command = [
            apprun,
            "--render",
            str(input_path),
            "--format",
            str(options.get("format", "tiff")),
            "--bit-depth",
            str(options.get("bit_depth", 16)),
            "--color-space",
            str(options.get("color_space", "srgb")),
            "--output-dir",
            str(out_dir),
        ]
        if options.get("original_size", True):
            command.append("--original-size")
        timeout = int(options.get("timeout", 600))
        try:
            exit_code, _, stderr, duration = run_tool(
                command,
                timeout=timeout,
                env_extra={
                    "QT_QPA_PLATFORM": "offscreen",
                    "NEGPY_USER_DIR": str(user_dir),
                },
            )
        finally:
            shutil.rmtree(str(user_dir), ignore_errors=True)
        if exit_code != 0:
            warnings.append(
                f"NegPy render failed (exit {exit_code}): {stderr.strip()[:500]}"
            )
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
