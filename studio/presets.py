"""Named setting presets for the Edit pane (issue #75, PAR-05).

A preset is a *named partial recipe*: its validated ops only, one JSON
file per preset under ``~/.config/densilume/presets/`` (backlog APP-006).
Applying one merges its ops into the current recipe — plan decision E4:
a partial paste or preset can add or replace settings, never remove one.

Pure stdlib + :mod:`studio.ops` + :mod:`studio.export` (name sanitising)
— no GTK, no ``studio.ui``. The directory is always passed in first so
tests use a temp dir and never touch the real ``~/.config``. Writes are
atomic (temp file + rename), like :mod:`studio.layouts`.

Issue: https://github.com/NRC2021/densilume/issues/75

Run from the repo root:

    python3 -m unittest tests.test_presets -v
"""

import json
import os
from pathlib import Path

from . import ops as oplib
from .export import sanitize_batch_name

#: Preset file schema id.
SCHEMA = "densilume.preset/1"

#: Longest accepted display name.
NAME_MAX = 64


def default_presets_dir() -> Path:
    """The one place the home path appears: ``~/.config/densilume/presets``."""
    return Path.home() / ".config" / "densilume" / "presets"


def preset_filename(name) -> str:
    """Filesystem-safe ``<sanitized>.json`` for a display name.

    ``export.sanitize_batch_name`` rules (issue #105): everything outside
    ``[A-Za-z0-9._-]`` collapses to ``-`` and leading/trailing ``.``/``-``
    are stripped, so ``..``, ``/abs`` and spaces can never survive as
    anything but a plain component INSIDE the directory. Raises
    ``ValueError`` when nothing valid remains or ``name`` is not a str.
    """
    if not isinstance(name, str):
        raise ValueError(f"preset name must be a string, got {name!r}")
    cleaned = sanitize_batch_name(name)
    if not cleaned:
        raise ValueError(
            f"preset name {name!r} contains nothing usable as a file name"
        )
    return f"{cleaned}.json"


def _validate_name(name) -> str:
    """Trimmed display name, 1..NAME_MAX characters (``ValueError``)."""
    if not isinstance(name, str):
        raise ValueError(f"preset name must be a string, got {name!r}")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("preset name must not be empty")
    if len(cleaned) > NAME_MAX:
        raise ValueError(
            f"preset name must be at most {NAME_MAX} characters, got {len(cleaned)}"
        )
    return cleaned


def _validate_payload(payload) -> dict:
    """Validated ``{"name", "ops"}`` from one parsed preset payload."""
    if not isinstance(payload, dict):
        raise ValueError("preset payload must be a JSON object")
    schema = payload.get("schema")
    if schema != SCHEMA:
        raise ValueError(
            f"unsupported preset schema {schema!r} (expected {SCHEMA!r})"
        )
    name = _validate_name(payload.get("name"))
    ops = payload.get("ops")
    checked = oplib.validate_ops(ops)
    if not checked:
        raise ValueError(f"preset {name!r} contains no ops")
    return {"name": name, "ops": checked}


def _write_payload(path, payload):
    """Atomically write one preset JSON file (temp file + rename).

    A write or rename that fails part-way removes its temp file, as
    :func:`studio.recipe.save` does, so a failed save leaves nothing
    behind and the previous file (if any) untouched (issue #199).
    """
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        tmp.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _existing_name(path):
    """Display name of the valid preset stored at ``path``, else ``None``.

    A missing, unreadable or corrupt file yields ``None``: it is not a
    preset the Presets menu shows (``list_presets`` skips it), so saving
    over it replaces nothing the user can see.
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return _validate_payload(payload)["name"]
    except (OSError, ValueError):
        return None


def save_preset(directory, name, ops) -> Path:
    """Validate and atomically save one preset; return its file path.

    ``name`` is the display name (1..NAME_MAX characters);
    ``ops`` must validate to at least one op. The directory is created
    when missing. Saving again under the same name replaces the file.

    Two names can sanitise to one file name ("B&W punchy" and
    "B/W punchy" are both ``B-W-punchy.json``). When that file already
    holds a preset with a *different* name, the save is refused with a
    ``ValueError`` instead of silently replacing it (issue #199).
    """
    display = _validate_name(name)
    checked = oplib.validate_ops(ops)
    if not checked:
        raise ValueError("a preset must contain at least one op")
    payload = {"schema": SCHEMA, "name": display, "ops": checked}
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / preset_filename(display)
    existing = _existing_name(path)
    if existing is not None and existing != display:
        raise ValueError(
            f'A preset with a similar name already exists: "{existing}"'
        )
    _write_payload(path, payload)
    return path


def load_preset(directory, name) -> dict:
    """Load one preset by name: ``{"name", "ops"}``.

    Raises ``ValueError`` when the file is missing, unparseable, of the
    wrong schema or holds bad ops (JSON errors are normalized to
    ``ValueError``).
    """
    path = Path(directory) / preset_filename(name)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"preset {name!r} not found") from exc
    except OSError as exc:
        raise ValueError(f"preset {name!r} could not be read: {exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"preset {name!r} is not valid JSON: {exc}") from exc
    return _validate_payload(payload)


def list_presets(directory) -> list:
    """Display names of every readable preset, sorted case-insensitively.

    A corrupt file (bad JSON, wrong schema, bad ops) is silently
    skipped — it raises ``ValueError`` only when loaded explicitly. A
    missing directory yields ``[]``.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    names = []
    for path in directory.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            name = _validate_payload(payload)["name"]
        except (OSError, ValueError):
            continue
        names.append(name)
    return sorted(names, key=str.lower)


def delete_preset(directory, name) -> bool:
    """Delete one preset; True when removed, False when it was absent."""
    path = Path(directory) / preset_filename(name)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True
