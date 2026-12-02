"""Raw archive export: an untouched capture plus its settings (issue #112, PAR-64).

A raw archive is the capture exactly as scanned plus the settings that
say how to develop it later — no rendered positive, so the frame can be
re-derived whenever it is needed. The core is four entry points:

- :func:`render_fingerprint` — the reproducible identity of one render
  (decision D8: a PIXEL fingerprint, never the TIFF file bytes);
- :func:`export_raw_archive` — copy the capture and its sidecar through
  :func:`studio.export.export_scan`, then finish the manifest;
- :func:`verify_archive` — re-check every checksum the manifest records;
- :func:`open_archive` — verify, then hand back the capture and recipe.

The rule the whole module serves (decision D9): **an archive is never
written to**. :func:`export_raw_archive` refuses an output directory
that already holds an archive, and a later re-edit writes BESIDE the
archive — ``<archive>_renders/<stem>_edited.tiff`` plus that render's
own sidecar — never inside it. Nothing here goes through
:func:`studio.edit_io.save_edit`: that rewrites the recipe's source
path (which feeds ``recipe_hash`` and the render metadata) and writes
into the source's folder.

Everything here is stdlib + PIL. :func:`export_raw_archive` and
:func:`verify_archive` never raise; :func:`open_archive` raises
``ValueError`` when the archive does not verify, and
:func:`render_fingerprint` raises ``ValueError`` on bad input.

Issue: https://github.com/NRC2021/densilume/issues/112

Run from the repo root:

    python3 -m unittest tests.test_raw_archive -v
"""

import hashlib
import json
import os
from pathlib import Path
from typing import List

from PIL import Image

from . import recipe as recipes
from .adapters.base import sha256_file
from .export import MANIFEST_NAME, compute_checksums, export_scan
from .recipe import Recipe
from .render import render

#: PIL modes whose ``tobytes()`` are raw 8 bits per channel (decision
#: D8's "raw 8-bit pixel bytes"); anything else is converted to RGB
#: before the render, so a fingerprint is always 8-bit.
_EIGHT_BIT_MODES = ("L", "LA", "P", "PA", "RGB", "RGBA", "CMYK", "YCbCr", "LAB", "HSV")

#: Shown when an archive opens cleanly with its archived settings.
OPENED_NOTE = "Opened the untouched capture and its saved settings from the archive."

#: Shown when an archive opens cleanly but archived no settings.
NO_SETTINGS_NOTE = (
    "Opened the untouched capture from the archive; no saved settings were archived."
)


# ---------------------------------------------------------------------------
# render_fingerprint (decision D8)
# ---------------------------------------------------------------------------

def render_fingerprint(image_path, recipe) -> dict:
    """The reproducible identity of ``recipe`` rendered on ``image_path``.

    Decision D8: this is a PIXEL fingerprint, never the TIFF file
    bytes. Those embed ``recipe_hash``, which includes the source path,
    so two copies of one archive in different folders would differ; the
    pixels do not. The capture is rendered IN MEMORY exactly like the
    8-bit path of :func:`studio.render.render_file` (an image whose
    mode is not 8 bits per channel is converted to RGB first) and the
    fingerprint is the SHA-256 of ``<mode>:<width>x<height>:`` followed
    by the raw pixel bytes.

    Returns ``{"sha256", "mode", "size", "steps"}``: ``size`` is
    ``[width, height]`` and ``steps`` the op labels the render applied —
    both are recorded in the archive manifest. Raises ``ValueError`` on
    a bad recipe, a missing file, or an image that cannot be read; the
    file is only ever read.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"render_fingerprint needs a Recipe, got {recipe!r}")
    if not image_path:
        raise ValueError(f"render_fingerprint needs an image path, got {image_path!r}")
    try:
        path = Path(image_path)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"render_fingerprint needs an image path, got {image_path!r}: {exc}"
        ) from None
    if not path.is_file():
        raise ValueError(
            f"render_fingerprint needs a readable image file, got {image_path!r}"
        )
    try:
        with Image.open(str(path)) as image:
            image.load()
            source = image if image.mode in _EIGHT_BIT_MODES else image.convert("RGB")
            rendered, steps = render(source, recipe)
            mode = rendered.mode
            size = [rendered.width, rendered.height]
            pixels = rendered.tobytes()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"cannot render image {image_path}: {exc}") from None
    framed = f"{mode}:{size[0]}x{size[1]}:".encode("ascii") + pixels
    return {
        "sha256": hashlib.sha256(framed).hexdigest(),
        "mode": mode,
        "size": size,
        "steps": list(steps),
    }


# ---------------------------------------------------------------------------
# export_raw_archive
# ---------------------------------------------------------------------------

def export_raw_archive(original_path, output_dir) -> dict:
    """Archive an untouched capture plus its settings (issue #112).

    Reuses :func:`studio.export.export_scan` to copy the capture and
    its sidecar into ``output_dir`` (verified SHA-256 copies; the
    originals are only ever read), then rewrites the manifest ATOMICALLY
    (temporary file + ``os.replace``), adding ``"mode": "raw-archive"``,
    ``"checksums"`` — the SHA-256 of every archived file — and
    ``"render_fingerprint"`` (decision D8) for the archived capture
    rendered with its settings. The manifest's own checksum is not
    stored: a file cannot hash itself.

    Never raises. Returns ``{"ok", "archive_dir", "manifest_path",
    "capture_path", "recipe_path", "render_fingerprint", "errors",
    "message"}``: ``ok`` is False with the reasons in ``errors`` (the
    first one in ``message``) when the archive could not be written —
    an unwritable output directory among them. Decision D9: an archive
    is never written to, so an ``output_dir`` that already holds an
    archive is refused before anything is copied.
    """
    errors: List[str] = []
    result = {
        "ok": False,
        "archive_dir": None,
        "manifest_path": None,
        "capture_path": None,
        "recipe_path": None,
        "render_fingerprint": None,
        "errors": errors,
        "message": "",
    }
    try:
        out_dir = Path(output_dir) if output_dir else None
    except (TypeError, ValueError):
        out_dir = None
    if out_dir is None:
        errors.append(f"No output directory given: {output_dir}")
        result["message"] = errors[0]
        return result
    result["archive_dir"] = str(out_dir)
    if (out_dir / MANIFEST_NAME).exists():
        errors.append(f"Refusing to write into an existing archive: {out_dir}")
        result["message"] = errors[0]
        return result

    try:
        scan = export_scan(
            original_path=str(original_path),
            selected_output_path=None,
            output_dir=str(out_dir),
            options={"mode": "raw-archive"},
        )
    except Exception as exc:  # export_scan reports failures; this is the belt
        errors.append(f"Raw archive export failed: {exc}")
        result["message"] = errors[0]
        return result
    errors.extend(scan.get("errors") or [])
    result["capture_path"] = scan.get("original_path")
    result["recipe_path"] = scan.get("recipe_path")
    result["manifest_path"] = scan.get("manifest_path")
    if not scan.get("success"):
        if not errors:
            errors.append("Raw archive export failed.")
        result["message"] = errors[0]
        return result

    # The fingerprint is the archived copy rendered with the settings
    # that were archived beside it — the two files the manifest names.
    loaded = recipes.load_sidecar(str(original_path))
    try:
        fingerprint = render_fingerprint(scan["original_path"], loaded["recipe"])
    except ValueError as exc:
        errors.append(str(exc))
        result["message"] = errors[0]
        return result
    result["render_fingerprint"] = fingerprint

    manifest_path = Path(scan["manifest_path"])
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["mode"] = "raw-archive"
        checksums = compute_checksums(str(out_dir))
        # compute_checksums hashes every file it finds, but the manifest
        # cannot hash itself: this rewrite changes its bytes.
        checksums.pop(MANIFEST_NAME, None)
        manifest["checksums"] = checksums
        manifest["render_fingerprint"] = fingerprint
        _write_json_atomic(manifest_path, manifest)
    except (OSError, ValueError, TypeError) as exc:
        errors.append(f"Failed to rewrite manifest {manifest_path}: {exc}")
        result["message"] = errors[0]
        return result

    result["ok"] = True
    result["message"] = "; ".join(errors) if errors else ""
    return result


def _write_json_atomic(path: Path, data: dict) -> Path:
    """Write ``data`` as UTF-8 JSON to ``path``, then replace atomically.

    The same temporary-file pattern as :func:`studio.recipe.save`, so a
    failed write never leaves a half-written manifest. Raises ``OSError``
    on a write failure (the caller reports it).
    """
    text = json.dumps(data, indent=2) + "\n"
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return path


# ---------------------------------------------------------------------------
# verify_archive / open_archive
# ---------------------------------------------------------------------------

def verify_archive(path) -> dict:
    """Check every checksum a raw archive's manifest records.

    ``path`` is the archive folder or its ``export_manifest.json``.
    Every file listed in the manifest's ``checksums`` must exist and
    hash to the recorded SHA-256; the manifest must name the archived
    capture, and archived settings (when present) must still load.

    Never raises. Returns ``{"ok", "errors", "manifest", "capture",
    "recipe"}``: ``ok`` is ``not errors``; ``manifest`` is the parsed
    manifest (``None`` when it could not be read); ``capture`` is the
    archived capture's path (a ``str``); ``recipe`` the archived
    :class:`studio.recipe.Recipe` (``None`` when the archive holds no
    readable settings).
    """
    result = {"ok": False, "errors": [], "manifest": None, "capture": None, "recipe": None}
    errors = result["errors"]
    try:
        if not path:
            raise ValueError(f"verify_archive needs a path, got {path!r}")
        target = Path(path)
        if target.is_dir():
            root, manifest_path = target, target / MANIFEST_NAME
        else:
            root, manifest_path = target.parent, target

        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            errors.append(f"Manifest not found: {manifest_path}")
            return result
        except (OSError, ValueError) as exc:
            errors.append(f"Manifest unreadable: {manifest_path}: {exc}")
            return result
        if not isinstance(manifest, dict):
            errors.append(f"Manifest is not a JSON object: {manifest_path}")
            return result
        result["manifest"] = manifest

        checksums = manifest.get("checksums")
        if not isinstance(checksums, dict) or not checksums:
            errors.append(f"Manifest records no checksums: {manifest_path}")
        else:
            for rel in sorted(checksums, key=str):
                name = str(rel)
                file_path = root / name
                if not file_path.is_file():
                    errors.append(f"Archived file missing: {name}")
                    continue
                try:
                    got = sha256_file(str(file_path))
                except (OSError, ValueError) as exc:
                    errors.append(f"Archived file unreadable: {name}: {exc}")
                    continue
                want = checksums[rel]
                if got != want:
                    errors.append(
                        f"Checksum mismatch: {name} (expected {want}, got {got})"
                    )

        original = manifest.get("original_scan")
        name = original.get("archived_as") if isinstance(original, dict) else None
        if not isinstance(name, str) or not name:
            errors.append("Manifest does not name the archived capture")
        else:
            capture = root / name
            if capture.is_file():
                result["capture"] = str(capture)
            else:
                errors.append(f"Archived capture missing: {name}")

        entry = manifest.get("recipe")
        if isinstance(entry, dict) and entry.get("archived_as"):
            side_name = str(entry["archived_as"])
            side_path = root / side_name
            if not side_path.is_file():
                errors.append(f"Archived settings missing: {side_name}")
            else:
                try:
                    result["recipe"] = recipes.load(side_path)
                except (OSError, ValueError, TypeError) as exc:
                    errors.append(f"Archived settings unreadable: {exc}")
    except Exception as exc:  # verify_archive never raises
        errors.append(f"Archive verification failed: {exc}")
    result["ok"] = not errors
    return result


def open_archive(path) -> tuple:
    """Verify a raw archive and open it: ``(capture_path, Recipe, note)``.

    Returns the archived capture's path (a ``str`` — the capture is
    only ever read), its :class:`studio.recipe.Recipe` (the archived
    settings, or a default recipe when the archive holds none, exactly
    like :func:`studio.edit_io.open_for_edit`), and a short human note
    (:data:`OPENED_NOTE` or :data:`NO_SETTINGS_NOTE`). Raises
    ``ValueError`` when the archive does not verify, with the
    verification errors in the message. Nothing is ever written.
    """
    verified = verify_archive(path)
    if not verified["ok"]:
        raise ValueError("archive verification failed: " + "; ".join(verified["errors"]))
    capture = verified["capture"]
    recipe = verified["recipe"]
    if recipe is not None:
        return capture, recipe, OPENED_NOTE
    try:
        default = Recipe(ops=[], source=recipes.source_from_file(capture))
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"cannot read the archived capture {capture}: {exc}") from None
    return capture, default, NO_SETTINGS_NOTE
