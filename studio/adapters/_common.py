"""Shared plumbing for the concrete converter adapters.

`base.py` is frozen (already committed), so the small amount of logic that
every adapter needs — snapshotting an output directory, hashing and
profiling new files, persisting the manifest, and looking up tool versions
in the persisted tools manifest — lives here instead of being copied into
each adapter module.
"""

import json
import shlex
from pathlib import Path
from typing import Iterable, List

from .base import ConversionResult, image_stats, sha256_file

#: Root of the persisted converter tool installation.
TOOLS_ROOT = Path.home() / ".local" / "opt" / "pickle-negatives"

#: JSON manifest written when the tools were installed.
TOOLS_MANIFEST = TOOLS_ROOT / "tools_manifest.json"


def snapshot_files(output_dir: Path) -> set:
    """Return the set of files currently present under output_dir."""
    if not output_dir.exists():
        return set()
    return {path for path in output_dir.rglob("*") if path.is_file()}


def new_files(output_dir: Path, before: Iterable[Path]) -> List[Path]:
    """Return files that appeared under output_dir since the snapshot."""
    before = set(before)
    return sorted(
        path for path in output_dir.rglob("*") if path.is_file() and path not in before
    )


def package_result(
    adapter_name: str,
    tool_version: str,
    command: str,
    exit_code: int,
    duration_seconds: float,
    output_dir: Path,
    warnings: List[str],
    before: Iterable[Path] = (),
) -> ConversionResult:
    """Hash and profile every new output file and persist the manifest.

    Always returns a ConversionResult, even when the tool failed: partial
    outputs produced before a failure are still recorded. The adapter's
    own manifest file is never listed as an output — this also keeps the
    result self-consistent if another process concurrently writes a file
    of the same name into a shared output directory.
    """
    manifest_name = f"{adapter_name}_manifest.json"
    hashes = {}
    stats = {}
    outputs = [
        path for path in new_files(output_dir, before) if path.name != manifest_name
    ]
    for path in outputs:
        relative = str(path.relative_to(output_dir))
        try:
            hashes[relative] = sha256_file(str(path))
        except OSError as e:
            warnings.append(f"could not hash {relative}: {e}")
        stats[relative] = image_stats(str(path))
    if exit_code == 0 and not outputs:
        warnings.append("tool exited successfully but produced no output files")
    result = ConversionResult(
        adapter_name=adapter_name,
        tool_version=tool_version,
        command=command,
        exit_code=exit_code,
        duration_seconds=duration_seconds,
        outputs=[str(path) for path in outputs],
        output_hashes=hashes,
        image_stats=stats,
        warnings=warnings,
    )
    result.save_manifest(str(output_dir))
    return result


def manifest_tool_version(tool_key: str) -> str:
    """Look up a tool's version string in the persisted tools manifest."""
    try:
        data = json.loads(TOOLS_MANIFEST.read_text())
        return str(data["tools"][tool_key]["version"])
    except (OSError, KeyError, ValueError):
        return "unknown"


def command_to_str(command: List[str]) -> str:
    """Render a command list for the manifest; empty means 'not run'."""
    return shlex.join(command) if command else "(not run)"
