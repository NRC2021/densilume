"""Saved frame layouts — named exposure-box sets (issue #102 / PAR-52).

The owner can save the current exposure boxes as a named layout under
``~/.config/lumenosity/layouts/`` and load them back in one click,
instead of drawing or detecting them for every holder. One JSON file
per layout, written atomically (temp file + rename, the
``studio/settings.py`` convention); layouts persist GEOMETRY only —
per-exposure scan settings are never stored.

This module is stdlib-only (json, math, os, pathlib, re) on purpose:
no GTK, no PIL, no studio.ui imports, so it imports and tests
headlessly. The preview window owns all widget wiring. File names are
sanitised with the same rules as ``export.sanitize_batch_name``
(issue #105) — traversal, separators and hidden segments never
survive — and every I/O function takes the target ``directory``
first so tests pass a temp dir. The nine built-in starter layouts
(``built_in_layouts``) are plain module data — geometry measured on
the owner's V550, never written to disk.

Issue: https://github.com/NRC2021/densilume/issues/102

Run from the repo root:

    python3 -m unittest tests.test_layouts -v
"""

import json
import math
import os
import re
from pathlib import Path

from . import app_dirs

#: Layout file format version — the payload's ``"schema"`` value.
SCHEMA_VERSION = 1

#: Display-name limit (payload ``"name"``, after trimming).
NAME_MAX = 64

#: Notes limit (payload ``"notes"``, optional).
NOTES_MAX = 500

#: Frames per layout (payload ``"frames"``).
FRAMES_MIN = 1
FRAMES_MAX = 64

#: Hard cap for the derived file-name component (mirrors
#: ``export.BATCH_NAME_MAX``).
FILENAME_MAX = 64


def default_layouts_dir() -> Path:
    """``layouts`` in the settings folder (:func:`studio.app_dirs.config_dir`):
    ``~/.config/lumenosity/layouts``."""
    return app_dirs.config_dir() / "layouts"


# --- name sanitising (same rules as export.sanitize_batch_name) ----------

#: Characters allowed in a file-name component; everything else "-".
_DISALLOWED = re.compile(r"[^A-Za-z0-9._-]+")

#: Runs of the dash placeholder collapse into one.
_DASHES = re.compile(r"-{2,}")


def layout_filename(name) -> str:
    """Filesystem-safe ``<sanitized>.json`` for a display name.

    Same rules as ``export.sanitize_batch_name`` (issue #105): runs of
    characters outside ``[A-Za-z0-9._-]`` become single ``-``,
    repeated dashes collapse and leading/trailing ``.`` and ``-`` are
    stripped — so ``..``, ``/abs``, ``.hidden`` and spaces can never
    survive as anything but a plain component. Raises ``ValueError``
    when nothing valid remains (or ``name`` is not a string).
    """
    if not isinstance(name, str):
        raise ValueError("layout name must be a string")
    cleaned = _DISALLOWED.sub("-", name.strip())
    cleaned = _DASHES.sub("-", cleaned)
    cleaned = cleaned.strip(".-")
    cleaned = cleaned[:FILENAME_MAX].strip(".-")
    if not cleaned:
        raise ValueError(
            f"layout name {name!r} contains nothing usable as a file name"
        )
    return f"{cleaned}.json"


# --- validation ----------------------------------------------------------


def _validate_name(name):
    """Trimmed display name, 1..NAME_MAX characters (``ValueError``)."""
    if not isinstance(name, str):
        raise ValueError("layout name must be a string")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("layout name must not be empty")
    if len(cleaned) > NAME_MAX:
        raise ValueError(
            f"layout name must be at most {NAME_MAX} characters, got {len(cleaned)}"
        )
    return cleaned


def _validate_source(source):
    """Trimmed scan-source provenance string (``ValueError``)."""
    if not isinstance(source, str) or not source.strip():
        raise ValueError("layout source must be a non-empty string")
    return source.strip()


def _validate_notes(notes):
    """Optional notes string, at most NOTES_MAX characters."""
    if notes is None or notes == "":
        return ""
    if not isinstance(notes, str):
        raise ValueError("layout notes must be a string")
    if len(notes) > NOTES_MAX:
        raise ValueError(
            f"layout notes must be at most {NOTES_MAX} characters, got {len(notes)}"
        )
    return notes


def _validate_frame(frame, index):
    """One ``[left, top, width, height]`` mm frame -> 4 floats.

    Every value must be a real finite number (bools do not count);
    width and height must be > 0. Left/top may be negative here —
    clamping to the scan area is a separate concern (``clamp_frames``).
    Raises ``ValueError`` naming the offending frame index.
    """
    if isinstance(frame, (str, bytes)) or not isinstance(frame, (list, tuple)):
        raise ValueError(
            f"frame {index} must be [left, top, width, height], got {frame!r}"
        )
    if len(frame) != 4:
        raise ValueError(
            f"frame {index} must have 4 values [left, top, width, height], "
            f"got {len(frame)}"
        )
    values = []
    for value in frame:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"frame {index} values must be numbers, got {value!r}"
            )
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(
                f"frame {index} values must be finite, got {value!r}"
            )
        values.append(number)
    left, top, width, height = values
    if width <= 0:
        raise ValueError(f"frame {index} width must be > 0, got {width!r}")
    if height <= 0:
        raise ValueError(f"frame {index} height must be > 0, got {height!r}")
    return (left, top, width, height)


def _validate_frames(frames):
    """The frames list -> list of 4-float tuples (``ValueError``)."""
    if not isinstance(frames, list):
        raise ValueError(
            "frames must be a list of [left, top, width, height] mm boxes"
        )
    if len(frames) < FRAMES_MIN:
        raise ValueError(f"frames must contain at least {FRAMES_MIN} box")
    if len(frames) > FRAMES_MAX:
        raise ValueError(
            f"frames must contain at most {FRAMES_MAX} boxes, got {len(frames)}"
        )
    return [_validate_frame(frame, index) for index, frame in enumerate(frames)]


def _validate_payload(payload):
    """Validate one layout payload; return ``(name, source, notes, frames)``."""
    if not isinstance(payload, dict):
        raise ValueError("layout payload must be a JSON object")
    schema = payload.get("schema")
    if type(schema) is not int or schema != SCHEMA_VERSION:
        raise ValueError(
            f"unsupported layout schema {schema!r} (expected {SCHEMA_VERSION})"
        )
    name = _validate_name(payload.get("name"))
    source = _validate_source(payload.get("source"))
    notes = _validate_notes(payload.get("notes"))
    frames = _validate_frames(payload.get("frames"))
    return name, source, notes, frames


# --- persistence ---------------------------------------------------------


def _write_payload(path, payload):
    """Atomically write one layout JSON file (temp file + rename)."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def _read_payload(directory, name):
    """Read + validate one layout file; ``ValueError`` on anything bad."""
    path = Path(directory) / layout_filename(name)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"layout {name!r} not found") from exc
    except OSError as exc:
        raise ValueError(f"layout {name!r} could not be read: {exc}") from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"layout {name!r} is not valid JSON: {exc}") from exc
    return payload


def save_layout(directory, name, source, frames, notes="") -> Path:
    """Validate and atomically save one layout; return its file path.

    ``frames`` is a list of 1..FRAMES_MAX ``[left, top, width,
    height]`` mm boxes (tuples per box are fine). The directory is
    created when missing. Saving over an existing layout of the same
    sanitized name replaces it.
    """
    display = _validate_name(name)
    source_text = _validate_source(source)
    notes_text = _validate_notes(notes)
    boxes = _validate_frames(frames)
    payload = {
        "schema": SCHEMA_VERSION,
        "name": display,
        "source": source_text,
        "notes": notes_text,
        "frames": [list(box) for box in boxes],
    }
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / layout_filename(display)
    _write_payload(path, payload)
    return path


def load_layout(directory, name) -> dict:
    """Load one layout by display name: ``{name, source, notes, frames}``.

    ``frames`` comes back as a list of 4-float tuples. Raises
    ``ValueError`` when the file is missing, unparseable or fails
    validation (JSON decode errors are normalized to ``ValueError``).
    """
    payload = _read_payload(directory, name)
    display, source, notes, frames = _validate_payload(payload)
    return {"name": display, "source": source, "notes": notes, "frames": frames}


def list_layouts(directory) -> list:
    """Display names of every readable layout, sorted case-insensitively.

    Unparseable or invalid files are silently skipped — they surface
    as ``ValueError`` when loaded explicitly. A missing directory
    yields ``[]``.
    """
    directory = Path(directory)
    if not directory.is_dir():
        return []
    names = []
    for path in directory.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(payload, dict):
            name = payload.get("name")
            if isinstance(name, str) and name.strip():
                names.append(name)
    return sorted(names, key=str.lower)


def delete_layout(directory, name) -> bool:
    """Delete one layout; True when removed, False when it was absent."""
    path = Path(directory) / layout_filename(name)
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def rename_layout(directory, old, new) -> Path:
    """Rename a layout, rewriting its ``"name"``; return the new path.

    Raises ``ValueError`` when ``old`` is missing or the sanitized
    ``new`` already exists. The payload is rewritten atomically to the
    new file and the old one removed — nothing else on disk is
    touched.
    """
    old_path = Path(directory) / layout_filename(old)
    display = _validate_name(new)
    new_path = Path(directory) / layout_filename(display)
    if not old_path.exists():
        raise ValueError(f"layout {old!r} not found")
    if new_path.exists():
        raise ValueError(f"layout {new!r} already exists")
    payload = _read_payload(directory, old)
    _source_name, source, notes, frames = _validate_payload(payload)
    _write_payload(
        new_path,
        {
            "schema": SCHEMA_VERSION,
            "name": display,
            "source": source,
            "notes": notes,
            "frames": [list(box) for box in frames],
        },
    )
    old_path.unlink()
    return new_path


# --- built-in layouts (issue #102 / PAR-52) ------------------------------


def built_in_layouts() -> list:
    """Built-in starter layouts (issue #102 / PAR-52) — measured data.

    Nine ready-made layouts for the holders the owner actually uses,
    in a fixed order: the two 35 mm strip lanes, the 120 formats and
    the 4-up slide grid (the 35 mm holder flipped upside down at
    register C) for the Epson holders, then the two Lomo
    magnetic-carrier crops. Every entry has the same shape
    ``load_layout`` returns —
    ``{name, source, frames, notes}`` with ``frames`` a list of
    ``(left, top, width, height)`` mm tuples — and ``source`` is
    always ``"Transparency Unit"``.

    The notes are honest labels, not marketing: measured entries say
    so (measured on a V550 on 2026-12-01 — the fixture values are
    pinned by tests), nominal entries say NOMINAL and tell the user
    to nudge the boxes after loading. This is internal constant data:
    no validation, but every call builds fresh lists/dicts/tuples so
    callers can mutate what they get without touching this module.
    """
    strip_lane_1 = [
        (1.92, 15.12 + k * 37.09, 24.82, 36.0) for k in range(6)
    ]
    strip_lane_2 = [
        (38.90, 15.12 + k * 37.09, 24.82, 36.0) for k in range(6)
    ]
    roll_6x6 = [(4.41, 23.18 + k * 59.0, 57.19, 56.0) for k in range(3)]
    roll_6x45 = [(4.41, 23.18 + k * 44.5, 57.19, 41.5) for k in range(4)]
    roll_6x7 = [(4.41, 23.18 + k * 72.0, 57.19, 69.0) for k in range(3)]
    roll_6x9 = [(4.41, 23.18 + k * 87.0, 57.19, 84.0) for k in range(2)]
    slides_4up = [
        (6.845, 17.594, 51.371, 51.258),
        (6.845, 72.472, 51.371, 51.321),
        (6.845, 127.351, 51.371, 51.258),
        (6.845, 182.166, 51.371, 51.321),
    ]
    lomo_sprockets = [
        (27.90, 10.0 + k * 37.9, 33.60, 36.0) for k in range(6)
    ]
    lomo_clean = [(32.30, 10.0 + k * 37.9, 24.70, 36.0) for k in range(6)]
    return [
        {
            "name": "Epson 35mm strip — lane 1",
            "source": "Transparency Unit",
            "frames": strip_lane_1,
            "notes": (
                "Measured on a V550 (2026-12-01), register A, left lane. "
                "Frame grid is NOMINAL: strip frames sit by their leader "
                "length (measured spread about 9 mm between different "
                "strips) — nudge the boxes after loading, or save a "
                "layout for your own strips (same-strip repeatability "
                "measured at 0.13 mm)."
            ),
        },
        {
            "name": "Epson 35mm strip — lane 2",
            "source": "Transparency Unit",
            "frames": strip_lane_2,
            "notes": (
                "Measured on a V550 (2026-12-01), register A, right lane. "
                "Frame grid is NOMINAL: strip frames sit by their leader "
                "length (measured spread about 9 mm between different "
                "strips) — nudge the boxes after loading, or save a "
                "layout for your own strips (same-strip repeatability "
                "measured at 0.13 mm)."
            ),
        },
        {
            "name": "Epson 120 6×6 — 3 frames",
            "source": "Transparency Unit",
            "frames": roll_6x6,
            "notes": (
                "Measured on a V550 (2026-12-01), register B, 6×6 "
                "format. Roll film slides to wherever its unrolled "
                "length puts it (measured 4.9 mm between reseats) — "
                "nudge the boxes after loading."
            ),
        },
        {
            "name": "Epson 120 6×4.5 — 4 frames",
            "source": "Transparency Unit",
            "frames": roll_6x45,
            "notes": (
                "NOMINAL, NOT MEASURED — format math on the measured "
                "120 aperture (no 6×4.5 roll available). Roll film "
                "slides — nudge the boxes after loading."
            ),
        },
        {
            "name": "Epson 120 6×7 — 3 frames",
            "source": "Transparency Unit",
            "frames": roll_6x7,
            "notes": (
                "NOMINAL, NOT MEASURED — format math on the measured "
                "120 aperture (no 6×7 roll available). Roll film "
                "slides — nudge the boxes after loading."
            ),
        },
        {
            "name": "Epson 120 6×9 — 2 frames",
            "source": "Transparency Unit",
            "frames": roll_6x9,
            "notes": (
                "NOMINAL, NOT MEASURED — format math on the measured "
                "120 aperture (no 6×9 roll available). Roll film "
                "slides — nudge the boxes after loading."
            ),
        },
        {
            "name": "Epson 4-up mounted slides",
            "source": "Transparency Unit",
            "frames": slides_4up,
            "notes": (
                "Measured on a V550 (2026-12-01), register C — the "
                "35mm holder flipped upside down. The boxes cover the "
                "whole 50 mm mount window: crop tighter to the image "
                "after loading if your slides are mounted consistently."
            ),
        },
        {
            "name": "Lomo 35mm — sprockets (full-bleed)",
            "source": "Transparency Unit",
            "frames": lomo_sprockets,
            "notes": (
                "The contact-sheet look: the whole strip width "
                "including both perforation rails. NOMINAL — the "
                "magnetic carrier has no register (measured scatter "
                "about 8 × 11 mm per load, threading and placement "
                "coupled): the boxes are a starting grid; nudge after "
                "loading, or save your own layout."
            ),
        },
        {
            "name": "Lomo 35mm — clean frames",
            "source": "Transparency Unit",
            "frames": lomo_clean,
            "notes": (
                "Clean crops of the image area only. NOMINAL — the "
                "magnetic carrier has no register (measured scatter "
                "about 8 × 11 mm per load): the boxes are a starting "
                "grid; nudge after loading, or save your own layout."
            ),
        },
    ]


# --- geometry ------------------------------------------------------------


def clamp_frames(frames, bounds) -> list:
    """Clamp ``(left, top, width, height)`` mm boxes into the scan area.

    ``bounds`` is ``(max_x_mm, max_y_mm)`` at the origin (0, 0). The
    semantics are EXACTLY ``preview_canvas.mm_to_scan_area_v2``'s
    (pinned by test): positions are pulled inside, and a box larger
    than the bound is shrunk to fit. Pure stdlib — ``preview_canvas``
    imports GTK and must never be imported here.
    """
    return [_clamp_box(frame, bounds) for frame in frames]


def _clamp_box(mm_box, bounds):
    """One mm box clamped like ``preview_canvas.mm_to_scan_area_v2``."""
    left, top, width, height = (float(v) for v in mm_box)
    max_x, max_y = (float(v) for v in bounds)
    c_left = min(max(left, 0.0), max_x)
    c_top = min(max(top, 0.0), max_y)
    c_right = min(max(left + width, 0.0), max_x)
    c_bottom = min(max(top + height, 0.0), max_y)
    return (c_left, c_top, c_right - c_left, c_bottom - c_top)
