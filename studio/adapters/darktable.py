"""darktable adapter — wraps the darktable snap CLI.

The snap's darktable-cli wrapper cannot export images, so the adapter
drives the in-snap binary through `snap run --shell darktable.cli`.

Sandbox notes (verified empirically):
- The snap cannot see /tmp (and /tmp/opencode), and its `home` interface
  blocks hidden directories under the real home (~/.cache, ~/.local), so
  neither works for staging.
- The snap-private home, /home/<user>/snap/darktable/current/, is
  writable from outside the snap and readable inside it. All staging
  (input copy, XMP copy, config, cache, exported JPEG) happens there, in
  a per-run directory that is always cleaned up afterwards.
"""

import os
import re
import shlex
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Optional

from .. import app_dirs
from ._common import (
    command_to_str,
    package_result,
    snapshot_files,
)
from .base import BaseAdapter, ConversionResult

DARKTABLE_CLI = "/snap/darktable/current/usr/bin/darktable-cli"
DARKTABLE_DATADIR = "/snap/darktable/current/usr/share/darktable"
DARKTABLE_MODULEDIR = "/snap/darktable/current/usr/lib/x86_64-linux-gnu/darktable"
SNAP_YAML = "/snap/darktable/current/meta/snap.yaml"
SNAP_CURRENT = "/snap/darktable/current"

#: Negadoctor sidecar presets persisted alongside the studio tools.
XMP_PRESETS = {
    "color": "negadoctor_color.xmp",
    "color_base": "negadoctor_color_base.xmp",
    "bw": "negadoctor_bw.xmp",
}

#: The negadoctor presets' folder below a converter-tools folder.
XMP_SUBDIR = Path("share") / "xmp"

#: The snap-private home is the only spot under $HOME that is writable from
#: outside the snap and readable inside it (the snap's `home` interface
#: blocks /tmp and hidden directories like ~/.cache or ~/.local).
STAGING_ROOT = app_dirs.darktable_staging_dir()


class DarktableAdapter(BaseAdapter):
    """Adapter for darktable's negadoctor export (snap package)."""

    name = "darktable"
    description = "darktable negadoctor export via the snap's darktable-cli."

    def __init__(self, xmp_dir=None, staging_root=None):
        self.tool_path = DARKTABLE_CLI
        # The presets are looked up one by one: in the given folder, or in
        # the new tools folder first and then the old one (issue #420).
        if xmp_dir:
            self.xmp_dirs = [str(xmp_dir)]
        else:
            self.xmp_dirs = [str(folder / XMP_SUBDIR) for folder in app_dirs.tools_dirs()]
        self.xmp_dir = self.xmp_dirs[0]
        self.staging_root = str(staging_root or STAGING_ROOT)

    def preset_path(self, preset):
        """The negadoctor preset ``preset`` (a key of :data:`XMP_PRESETS`).

        The first of :attr:`xmp_dirs` that holds the file, else the file in
        the first folder (which a "not found" warning then names).
        """
        name = XMP_PRESETS[preset]
        for folder in self.xmp_dirs:
            candidate = Path(folder) / name
            if candidate.exists():
                return candidate
        return Path(self.xmp_dirs[0]) / name

    def is_available(self) -> bool:
        """True if the snap binary and the negadoctor presets are present."""
        if not shutil.which("snap"):
            return False
        if not Path(DARKTABLE_CLI).exists():
            return False
        return self.preset_path("color").exists()

    def _tool_version(self) -> str:
        """Parse the version from the snap metadata; safe if missing."""
        version = "unknown"
        try:
            yaml_text = Path(SNAP_YAML).read_text()
            match = re.search(r"^version:\s*(.+)$", yaml_text, re.MULTILINE)
            if match:
                version = match.group(1).strip()
        except OSError:
            pass
        try:
            revision = os.readlink(SNAP_CURRENT)
        except OSError:
            revision = "?"
        return f"{version} rev {revision} (snap)"

    def _run_snap_shell(self, script: str, timeout: int) -> tuple:
        """Feed commands to the darktable snap shell and capture results."""
        start = time.time()
        try:
            proc = subprocess.run(
                ["snap", "run", "--shell", "darktable.cli"],
                input=script,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            return proc.returncode, proc.stdout, proc.stderr, time.time() - start
        except subprocess.TimeoutExpired:
            return -1, "", f"timeout after {timeout}s", time.time() - start
        except FileNotFoundError:
            return -1, "", "snap command not found", time.time() - start

    def convert(
        self,
        input_path: str,
        output_dir: str,
        options: Optional[dict] = None,
    ) -> ConversionResult:
        """Export a JPEG through darktable's negadoctor and package it."""
        options = options or {}
        warnings = self.validate_input(input_path)
        out_dir = Path(output_dir)
        version = self._tool_version()

        if not Path(input_path).exists():
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )
        if not self.is_available():
            warnings.append("darktable snap or negadoctor XMP presets are missing")
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )

        # Which negadoctor sidecar to apply.
        xmp_path = options.get("xmp_path")
        if xmp_path is None:
            preset = str(options.get("preset", "color"))
            if preset not in XMP_PRESETS:
                warnings.append(f"unknown preset {preset!r}, falling back to 'color'")
                preset = "color"
            xmp_path = str(self.preset_path(preset))
        xmp_path = str(xmp_path)
        if not Path(xmp_path).exists():
            warnings.append(f"XMP preset not found: {xmp_path}")
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )

        out_dir.mkdir(parents=True, exist_ok=True)
        before = snapshot_files(out_dir)

        # Stage input, XMP, config and cache in the snap-private home.
        staging = Path(self.staging_root) / uuid.uuid4().hex
        config_dir = staging / "config"
        cache_dir = staging / "cache"
        try:
            config_dir.mkdir(parents=True, exist_ok=True)
            cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            warnings.append(f"cannot create darktable staging dir: {e}")
            return package_result(
                self.name, version, command_to_str([]), -1, 0.0, out_dir, warnings
            )
        stem = Path(input_path).stem
        staging_input = staging / f"{stem}{Path(input_path).suffix}"
        staging_xmp = staging / "preset.xmp"
        # darktable-cli expands its own $(...) variables and drops
        # backslashes in the output name, so the output is staged under a
        # fixed name and copied back as <stem>.jpg (#210).
        staging_output = staging / "output.jpg"
        final_output = out_dir / f"{stem}.jpg"
        shutil.copy2(input_path, staging_input)  # read-only: the original is never touched
        # The snap cannot read ~/.local, so the preset is staged too.
        shutil.copy2(xmp_path, staging_xmp)

        timeout = int(options.get("timeout", 600))
        jpeg_quality = int(options.get("jpeg_quality", 95))
        # Every path is shell-quoted (the other values are fixed literals or
        # an int): the script runs in the snap's shell, and scan names such
        # as "Roll 1.tif", "scan (1).tif" or "Mum's roll.tif" must reach
        # darktable-cli as one argument, never as shell syntax (#210).
        q = shlex.quote
        script = (
            f"{q(DARKTABLE_CLI)} \\\n"
            f"  {q(str(staging_input))} \\\n"
            f"  {q(str(staging_xmp))} \\\n"
            f"  {q(str(staging_output))} \\\n"
            f"  --verbose --core \\\n"
            f"  --datadir {q(DARKTABLE_DATADIR)} \\\n"
            f"  --moduledir {q(DARKTABLE_MODULEDIR)} \\\n"
            f"  --configdir {q(str(config_dir))} \\\n"
            f"  --cachedir {q(str(cache_dir))} \\\n"
            f"  --library :memory: \\\n"
            f"  --conf write_sidecar_files=never \\\n"
            f"  --conf plugins/imageio/format/jpeg/quality={jpeg_quality} \\\n"
            f"  --disable-opencl\n"
            "exit\n"
        )
        command_repr = "snap run --shell darktable.cli <<'EOF'\n" + script + "EOF"
        exit_code, duration = -1, 0.0
        try:
            exit_code, _, stderr, duration = self._run_snap_shell(script, timeout)
            if staging_output.exists():
                shutil.copy2(staging_output, final_output)
            elif exit_code == 0:
                warnings.append("darktable exited 0 but produced no output file")
            if exit_code != 0:
                warnings.append(
                    f"darktable-cli failed (exit {exit_code}): {stderr.strip()[:500]}"
                )
        finally:
            shutil.rmtree(str(staging), ignore_errors=True)

        return package_result(
            self.name,
            version,
            command_repr,
            exit_code,
            duration,
            out_dir,
            warnings,
            before,
        )
