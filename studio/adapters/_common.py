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

from .. import app_dirs
from .base import ConversionResult, image_stats, sha256_file

#: JSON manifest written when the tools were installed, below the tools
#: folder. It is looked up like every tool file: the new folder first, then
#: the old one (:func:`studio.app_dirs.find_tool`, issue #420).
TOOLS_MANIFEST_NAME = "tools_manifest.json"


def new_output_dir(parent, name: str) -> str:
    """Create and return a fresh, empty folder for one conversion run.

    Issue #212: every run used to write into ``<parent>/<name>``, so
    converting the same scan again silently overwrote the earlier
    results, and because no *new* file names appeared the run reported
    "produced no output files". Now the first run gets ``<name>``, and
    each later run the first free ``<name>-2``, ``<name>-3``, … An
    existing folder (even an empty one) or a file of that name is never
    reused, so earlier results stay byte-identical and every output of
    this run is new to the adapter's snapshot. ``mkdir`` without
    ``exist_ok`` claims the name atomically, so two runs started at the
    same time (Convert and Queue on one scan) never share a folder.
    Other ``OSError`` (no permission, read-only disk) propagates, just
    as ``os.makedirs`` did before.
    """
    parent = Path(parent)
    parent.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        candidate = parent / (name if index == 1 else f"{name}-{index}")
        try:
            candidate.mkdir()
        except FileExistsError:
            index += 1
            continue
        return str(candidate)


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
        data = json.loads(app_dirs.find_tool(TOOLS_MANIFEST_NAME).read_text())
        return str(data["tools"][tool_key]["version"])
    except (OSError, KeyError, ValueError):
        return "unknown"


def command_to_str(command: List[str]) -> str:
    """Render a command list for the manifest; empty means 'not run'."""
    return shlex.join(command) if command else "(not run)"
