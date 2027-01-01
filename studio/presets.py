"""Named setting presets for the Edit pane (issue #75, PAR-05).

A preset is a *named partial recipe*: its validated ops only, one JSON
file per preset under ``~/.config/lumenosity/presets/`` (backlog APP-006).
Applying one merges its ops into the current recipe — plan decision E4:
a partial paste or preset can add or replace settings, never remove one.

A preset saved by a NEWER version (an op id or op version this build lacks,
or a setting this build does not know on a tool it has, issue #358) is kept,
listed and marked, never applied, and never replaced without a backup
(issue #304).

New presets carry ``lumenosity.preset/1``; a preset saved before the app
was renamed carries the old id (:mod:`studio.legacy_names`), which is still
read (issue #420). The format is the same.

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

from . import app_dirs, legacy_names
from . import ops as oplib
from . import recipe as recipes
from .export import sanitize_batch_name

#: Preset file schema id, the one every save writes (issue #420).
SCHEMA = "lumenosity.preset/1"

#: Every preset schema id that is read: the current one, then the one
#: presets carried before the rename.
READ_SCHEMAS = (SCHEMA, legacy_names.PRESET_SCHEMA)

#: Longest accepted display name.
NAME_MAX = 64


def default_presets_dir() -> Path:
    """``presets`` in the settings folder (:func:`studio.app_dirs.config_dir`):
    ``~/.config/lumenosity/presets``."""
    return app_dirs.config_dir() / "presets"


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


def newer_preset_note(name) -> str:
    """The message for a preset this version cannot apply (issue #304)."""
    return (
        f'Preset "{name}" was {recipes.NEWER_VERSION} — '
        "it is kept, but this version cannot apply it"
    )


def preset_label(entry) -> str:
    """The text a menu or list shows for one :func:`list_preset_entries` entry.

    A preset saved by a newer version carries the mark; any other shows its
    bare name.
    """
    if entry["newer"]:
        return f"{entry['name']} ({recipes.NEWER_MARK})"
    return entry["name"]


def _read_payload(payload):
    """``(name, ops, newer)`` from one parsed preset payload.

    ``newer`` is True when the only problem is an op id or op version this
    build lacks, or a setting this build does not know on a tool and tool
    version it does (issue #358); ``ops`` is then None. Anything else wrong raises
    ``ValueError``: a broken op outranks a newer one, as in a recipe.
    """
    if not isinstance(payload, dict):
        raise ValueError("preset payload must be a JSON object")
    schema = payload.get("schema")
    if schema not in READ_SCHEMAS:
        raise ValueError(
            f"unsupported preset schema {schema!r} (expected "
            f"{' or '.join(repr(known) for known in READ_SCHEMAS)})"
        )
    name = _validate_name(payload.get("name"))
    try:
        checked = oplib.validate_ops(payload.get("ops"), unknown_settings_newer=True)
    except oplib.NewerOpError:
        return name, None, True
    if not checked:
        raise ValueError(f"preset {name!r} contains no ops")
    return name, checked, False


def _validate_payload(payload) -> dict:
    """Validated ``{"name", "ops"}`` from one parsed preset payload.

    Raises :class:`studio.recipe.NewerRecipeError` (a ``ValueError``) for
    a preset saved by a newer version.
    """
    name, ops, newer = _read_payload(payload)
    if newer:
        raise recipes.NewerRecipeError(newer_preset_note(name))
    return {"name": name, "ops": ops}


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


def _inspect(path):
    """``{"name", "newer"}`` for the preset stored at ``path``, else ``None``.

    A missing, unreadable or corrupt file yields ``None``: it is not a
    preset the Presets menu shows (:func:`list_preset_entries` skips it),
    so saving over it replaces nothing the user can see. A preset saved by
    a newer version IS one the menu shows, so it is reported (``newer``).
    """
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        name, _ops, newer = _read_payload(payload)
    except (OSError, ValueError):
        return None
    return {"name": name, "newer": newer}


def _keep_backup(path) -> Path:
    """Keep ``path``'s bytes at the first free ``<stem>.newer-<n>.json.bak``.

    The name does not end in ``.json``, so the backup is never listed as a
    preset. It is created exclusively, so an earlier backup is never
    overwritten, and a half-written copy is removed. ``path`` itself is
    left in place. Raises ``OSError`` when the bytes cannot be kept.
    """
    data = path.read_bytes()
    number = 1
    while True:
        backup = path.with_name(f"{path.stem}.newer-{number}.json.bak")
        try:
            handle = open(backup, "xb")
        except FileExistsError:
            number += 1
            continue
        try:
            with handle:
                handle.write(data)
        except BaseException:
            backup.unlink(missing_ok=True)
            raise
        return backup


def save_preset(directory, name, ops) -> Path:
    """Validate and atomically save one preset; return its file path.

    ``name`` is the display name (1..NAME_MAX characters);
    ``ops`` must validate to at least one op. The directory is created
    when missing. Saving again under the same name replaces the file; a
    preset saved by a newer version is first kept as a backup (see
    :func:`save_preset_keeping`, which also names it).

    Two names can sanitise to one file name ("B&W punchy" and
    "B/W punchy" are both ``B-W-punchy.json``). When that file already
    holds a preset with a *different* name, the save is refused with a
    ``ValueError`` instead of silently replacing it (issue #199).
    """
    return save_preset_keeping(directory, name, ops)[0]


def save_preset_keeping(directory, name, ops) -> tuple:
    """:func:`save_preset`, returning ``(path, backup)``.

    ``backup`` is the path of the copy kept of a preset saved by a newer
    version that this save replaced, else ``None``. The copy is made
    before the file is replaced; when it cannot be made the save fails
    (``OSError``) and the newer file stays as it was (issue #304).
    """
    display = _validate_name(name)
    checked = oplib.validate_ops(ops)
    if not checked:
        raise ValueError("a preset must contain at least one op")
    payload = {"schema": SCHEMA, "name": display, "ops": checked}
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / preset_filename(display)
    existing = _inspect(path)
    if existing is not None and existing["name"] != display:
        raise ValueError(
            f'A preset with a similar name already exists: "{existing["name"]}"'
        )
    backup = _keep_backup(path) if existing is not None and existing["newer"] else None
    _write_payload(path, payload)
    return path, backup


def _preset_path(directory, name, file):
    """The file a preset call acts on: ``file`` when given, else by ``name``.

    ``file`` is a :func:`list_preset_entries` entry's ``"file"``: a bare
    ``*.json`` file name inside ``directory``, so each list entry acts on
    its OWN file even when its file name does not match its name (a newer
    preset dropped in by hand, issue #304). Anything else raises
    ``ValueError``, so it can never reach outside the folder.
    """
    if file is None:
        return Path(directory) / preset_filename(name)
    if (
        not isinstance(file, str)
        or not file.endswith(".json")
        or Path(file).name != file
        or os.sep in file
        or (os.altsep and os.altsep in file)
    ):
        raise ValueError(f"{file!r} is not a preset file name")
    return Path(directory) / file


def load_preset(directory, name, file=None) -> dict:
    """Load one preset by name: ``{"name", "ops"}``.

    With ``file`` (a :func:`list_preset_entries` entry's ``"file"``) the
    preset is read from that file instead of the file its name maps to,
    so a list entry always loads its own file.

    Raises ``ValueError`` when the file is missing, unparseable, of the
    wrong schema or holds bad ops (JSON errors are normalized to
    ``ValueError``). A preset saved by a newer version raises
    :class:`studio.recipe.NewerRecipeError`, a ``ValueError`` whose message
    names the preset and says so (issue #304).
    """
    path = _preset_path(directory, name, file)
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


def list_preset_entries(directory) -> list:
    """Every readable preset as ``{"name", "newer", "file"}``, sorted by name.

    ``newer`` marks a preset saved by a newer version: listed so it is
    never hidden, but it cannot be applied (:func:`load_preset` says why).
    ``file`` is the entry's own file name; pass it to :func:`load_preset`
    and :func:`delete_preset` so the entry acts on that file, even when two
    entries share a name (issue #304). Equal names sort by file name.
    A corrupt file (bad JSON, wrong schema, bad ops) is silently skipped,
    and raises ``ValueError`` only when loaded explicitly. A missing
    directory yields ``[]``.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    entries = []
    for path in directory.glob("*.json"):
        entry = _inspect(path)
        if entry is not None:
            entry["file"] = path.name
            entries.append(entry)
    return sorted(entries, key=lambda entry: (entry["name"].lower(), entry["file"]))


def list_presets(directory) -> list:
    """Display names of every readable preset, sorted case-insensitively.

    Includes presets saved by a newer version (see
    :func:`list_preset_entries`). A corrupt file is silently skipped. A
    missing directory yields ``[]``.
    """
    return [entry["name"] for entry in list_preset_entries(directory)]


def delete_preset(directory, name, file=None) -> bool:
    """Delete one preset; True when removed, False when it was absent.

    With ``file`` (a :func:`list_preset_entries` entry's ``"file"``) that
    file is deleted instead of the file ``name`` maps to (issue #304).
    """
    path = _preset_path(directory, name, file)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError:
        return False
    return True
