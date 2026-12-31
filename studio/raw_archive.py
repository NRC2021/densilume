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
archive — ``<archive>_renders/<stem>_edited.tiff`` plus a sidecar
beside it naming the archived capture it was made from — never inside
it. Nothing here goes through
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
from dataclasses import replace
from pathlib import Path
from typing import List

from PIL import Image

from . import recipe as recipes
from .adapters.base import sha256_file
from .depth import narrow_to_8bit
from .export import MANIFEST_NAME, compute_checksums, export_scan
from .recipe import Recipe
from . import ops as oplib
from .render import render_recording

#: PIL modes whose ``tobytes()`` are raw 8 bits per channel (decision
#: D8's "raw 8-bit pixel bytes"). A 16-bit grey image is narrowed to
#: ``"L"`` first (issue #289); anything else is converted to RGB before
#: the render, so a fingerprint is always 8-bit.
_EIGHT_BIT_MODES = ("L", "LA", "P", "PA", "RGB", "RGBA", "CMYK", "YCbCr", "LAB", "HSV")

#: Shown when an archive opens cleanly with its archived settings.
OPENED_NOTE = "Opened the untouched capture and its saved settings from the archive."

#: The next step when an archive fails its checksum check (issue #255):
#: the Edit pane shows it in its error banner with the failure.
CHECKSUM_FAILED_NEXT_STEP = (
    "A file in the archive changed after it was written; open a backup "
    "copy of the archive instead."
)

#: Shown when an archive opens cleanly but archived no settings.
NO_SETTINGS_NOTE = (
    "Opened the untouched capture from the archive; no saved settings were archived."
)

#: The manifest key that records how ``render_fingerprint`` was computed
#: (issue #289). A manifest without it was written before #289: version 1.
FINGERPRINT_VERSION_KEY = "render_fingerprint_version"

#: The fingerprint version :func:`export_raw_archive` writes now.
#:
#: - 1 (no key): a 16-bit grey capture was converted with Pillow's
#:   ``convert("RGB")``, which clips every tone above 255 to white, so
#:   its fingerprint was of an all-white picture.
#: - 2 (issue #289): a 16-bit grey capture is narrowed to 8-bit grey
#:   (:func:`studio.depth.narrow_to_8bit`) exactly as
#:   :func:`studio.render.render_file` does. Every other input gives the
#:   same fingerprint as version 1.
FINGERPRINT_VERSION = 2


# ---------------------------------------------------------------------------
# render_fingerprint (decision D8)
# ---------------------------------------------------------------------------

def render_fingerprint(image_path, recipe) -> dict:
    """The reproducible identity of ``recipe`` rendered on ``image_path``.

    Decision D8: this is a PIXEL fingerprint, never the TIFF file
    bytes. Those embed ``recipe_hash``, which includes the source path,
    so two copies of one archive in different folders would differ; the
    pixels do not. The capture is rendered IN MEMORY like the 8-bit
    path of :func:`studio.render.render_file`: a 16-bit (or 32-bit
    integer) grey image is narrowed to 8-bit grey by
    :func:`studio.depth.narrow_to_8bit`, just as ``render_file`` does
    (issue #289, :data:`FINGERPRINT_VERSION` 2), and any other mode that
    is not 8 bits per channel is converted to RGB. The fingerprint is
    the SHA-256 of ``<mode>:<width>x<height>:`` followed by the raw
    pixel bytes.

    Returns ``{"sha256", "mode", "size", "steps", "engines"}``: ``size``
    is ``[width, height]``, ``steps`` the op labels the render applied and
    ``engines`` the ``{op_id: engine}`` of every op that picked an engine
    at render time (``{}`` when none did) — all recorded in the archive
    manifest, so a later re-render can tell when it ran a different
    engine (:func:`engine_mismatch_note`). Raises ``ValueError`` on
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
        with Image.open(str(path)) as opened:
            opened.load()
            image = narrow_to_8bit(opened)  # 16-bit grey: scaled, never clipped (#289)
            source = image if image.mode in _EIGHT_BIT_MODES else image.convert("RGB")
            rendered, steps, engines = render_recording(source, recipe)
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
        "engines": dict(engines),
    }


#: Shown after an archive re-render that used a different engine than the
#: archive's fingerprint recorded (issue #85 review, option 3).
ENGINE_MISMATCH_NOTE = (
    "This render ran {step} with {now}, but the archive was fingerprinted "
    "with {then}, so it will not match the archived render."
)


def engine_mismatch_note(archived, rendered) -> str:
    """A warning when ``rendered`` engines differ from ``archived`` ones.

    Both are ``{op_id: engine}`` dicts (``archived`` from the manifest's
    ``render_fingerprint``, ``rendered`` from ``render_file``). Only an op
    present in both with different engines is a mismatch: an op the
    archive did not record (an older archive, or a tool turned on since)
    cannot be compared. Returns ``""`` when nothing differs; never raises.
    """
    if not isinstance(archived, dict) or not isinstance(rendered, dict):
        return ""
    notes = []
    for op_id in sorted(set(archived) & set(rendered), key=str):
        if archived[op_id] == rendered[op_id]:
            continue
        try:
            step = oplib.get(op_id).LABEL
        except ValueError:
            step = str(op_id)
        notes.append(
            ENGINE_MISMATCH_NOTE.format(
                step=step, now=rendered[op_id], then=archived[op_id]
            )
        )
    return " ".join(notes)


# ---------------------------------------------------------------------------
# export_raw_archive
# ---------------------------------------------------------------------------

def export_raw_archive(original_path, output_dir) -> dict:
    """Archive an untouched capture plus its settings (issue #112).

    Reuses :func:`studio.export.export_scan` to copy the capture and
    its sidecar into ``output_dir`` (verified SHA-256 copies; the
    originals are only ever read), then rewrites the manifest ATOMICALLY
    (temporary file + ``os.replace``), adding ``"mode": "raw-archive"``,
    ``"checksums"`` (the SHA-256 of every archived file),
    ``"render_fingerprint"`` (decision D8) for the archived capture
    rendered with its settings, and :data:`FINGERPRINT_VERSION_KEY`, the
    version of that fingerprint (issue #289). The manifest's own
    checksum is not stored: a file cannot hash itself.

    Given a scan's ``_adjusted`` copy or deep output, it archives the
    capture whose settings sit beside it instead (:func:`_capture_for`,
    issue #195), so the settings are applied once, to the capture. The
    copy, the archived settings and the fingerprint all use the one
    capture and sidecar that lookup chose.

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

    # Issue #195: a Preview-window scan passes on its ``_adjusted`` copy
    # or its deep ``<name>.tiff``, not the capture. Archive the capture
    # those settings belong to, so they are never paired with a file
    # they were already applied to.
    capture, sidecar, capture_error = _capture_for(original_path)
    if capture_error:
        errors.append(capture_error)
        result["message"] = errors[0]
        return result

    try:
        scan = export_scan(
            original_path=str(capture),
            selected_output_path=None,
            output_dir=str(out_dir),
            options={"mode": "raw-archive"},
            recipe_sidecar=sidecar,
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
    loaded = recipes.load_sidecar_at(sidecar)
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
        manifest[FINGERPRINT_VERSION_KEY] = FINGERPRINT_VERSION
        _write_json_atomic(manifest_path, manifest)
    except (OSError, ValueError, TypeError) as exc:
        errors.append(f"Failed to rewrite manifest {manifest_path}: {exc}")
        result["message"] = errors[0]
        return result

    result["ok"] = True
    result["message"] = "; ".join(errors) if errors else ""
    return result


#: Name endings the Preview window gives a scan's products (issue #195).
ADJUSTED_SUFFIX = "_adjusted"
CAPTURE8_SUFFIX = "_capture8"


def _capture_for(original_path):
    """The capture ``original_path``'s settings belong to (issue #195).

    Returns ``(capture, sidecar, error)``. A Preview-window scan passes
    on ``<name>_adjusted.tiff`` (settings already applied) or, after a
    deep scan, the upconverted ``<name>.tiff``; the untouched capture is
    ``<name>.tiff`` or ``<name>_capture8.tiff``, with its settings
    beside it. The candidates, best first:

    - for ``<name>_adjusted.tiff``: the capture ``<name>.tiff`` (see
      the next point), then the file's own settings, which Edit writes
      when it is saved there and which must not win over the capture's;
    - for a plain ``<name>.tiff``: ``<name>_capture8.tiff`` and then
      the file itself when ``<name>.tiff`` really is deep (its TIFF
      BitsPerSample, :func:`_is_deep`) or missing; the file alone when
      it is 8-bit. An 8-bit ``<name>.tiff`` is a capture, never a deep
      output, so a ``_capture8`` left by an earlier deep scan of the
      same name is neither archived nor paired with it.

    The first candidate with settings is the capture, and ``sidecar`` is
    its settings file. With none, the file is its own capture and
    ``sidecar`` is None: it is archived as it is, with no settings,
    whatever :func:`studio.recipe.find_sidecar` would fall back to.
    When the settings found belong to another file that is not there,
    ``error`` says so: they must never be archived with a file they were
    already applied to. A path that is not a file comes back unchanged
    for :func:`studio.export.export_scan` to report. Never raises.
    """
    try:
        path = Path(original_path)
        if not path.is_file():
            return original_path, None, None
        stem, suffix = path.stem, path.suffix
        if stem.endswith(ADJUSTED_SUFFIX):
            base = path.with_name(stem[: -len(ADJUSTED_SUFFIX)] + suffix)
            candidates = _plain_capture_candidates(base) + [path]
        else:
            candidates = _plain_capture_candidates(path)
        for capture in candidates:
            sidecar = recipes.sidecar_path(capture)
            if not sidecar.is_file():
                continue
            if capture == path or capture.is_file():
                return capture, sidecar, None
            return None, None, (
                f"Cannot archive {path.name}: its settings belong to "
                f"the capture {capture.name}, which is missing."
            )
    except (OSError, TypeError, ValueError):
        pass  # an unusable path: export_scan reports it
    return original_path, None, None


def _plain_capture_candidates(plain):
    """Captures a plain ``<name>.tiff`` may stand for, best first (issue #195)."""
    if plain.is_file() and not _is_deep(plain):
        return [plain]
    return [plain.with_name(f"{plain.stem}{CAPTURE8_SUFFIX}{plain.suffix}"), plain]


def _is_deep(path):
    """True when ``path`` is a TIFF with more than 8 bits per sample.

    Reads the BitsPerSample tag (258) from the header only; no pixels
    are loaded. The mode cannot tell: PIL opens 48/64-bit RGB(A) TIFFs
    as plain ``RGB``/``RGBA``. Anything unreadable counts as not deep.
    Never raises.
    """
    try:
        with Image.open(path) as image:
            tags = getattr(image, "tag_v2", None)
            bits = tags.get(258) if tags is not None else None
    except Exception:  # never raises: any unreadable file is "not deep"
        return False
    if isinstance(bits, int):
        bits = (bits,)
    try:
        return any(int(b) > 8 for b in bits or ())
    except (TypeError, ValueError):
        return False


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

def fingerprint_version(manifest):
    """The fingerprint version a raw-archive manifest records (issue #289).

    ``manifest`` is the parsed manifest (``verify_archive``'s
    ``"manifest"``). Returns :data:`FINGERPRINT_VERSION_KEY`'s value
    when it is a positive ``int``, and ``1`` when the key is absent: an
    archive written before #289. Returns ``None`` when ``manifest`` is
    not a dict or the value is anything else. Never raises.

    Only a reader of ``render_fingerprint`` needs this:
    :func:`verify_archive` checks checksums, never the fingerprint, so
    an archive of either version verifies the same way.
    """
    if not isinstance(manifest, dict):
        return None
    if FINGERPRINT_VERSION_KEY not in manifest:
        return 1
    value = manifest[FINGERPRINT_VERSION_KEY]
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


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
    readable settings); ``recipe_status`` is ``"none"`` (no settings
    archived), ``"loaded"``, ``"newer"`` (the archived settings were
    saved by a newer version: not a failure, issue #304) or ``"corrupt"``
    (also reported in ``errors``).
    """
    result = {
        "ok": False,
        "errors": [],
        "manifest": None,
        "capture": None,
        "recipe": None,
        "recipe_status": "none",
    }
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
                result["recipe_status"] = "corrupt"
                errors.append(f"Archived settings missing: {side_name}")
            else:
                try:
                    result["recipe"] = recipes.load(side_path)
                    result["recipe_status"] = "loaded"
                except recipes.NewerRecipeError:
                    # Valid, but written by a newer version: the archive is
                    # intact, so this is not a failure (issue #304).
                    result["recipe_status"] = "newer"
                except (OSError, ValueError, TypeError) as exc:
                    result["recipe_status"] = "corrupt"
                    errors.append(f"Archived settings unreadable: {exc}")
    except Exception as exc:  # verify_archive never raises
        errors.append(f"Archive verification failed: {exc}")
    result["ok"] = not errors
    return result


def open_archive(path, working_space="srgb") -> tuple:
    """Verify a raw archive and open it: ``(capture_path, Recipe, note)``.

    Returns the archived capture's path (a ``str`` — the capture is
    only ever read), its :class:`studio.recipe.Recipe` (the archived
    settings, or a default recipe when the archive holds none, exactly
    like :func:`studio.edit_io.open_for_edit`), and a short human note
    (:data:`OPENED_NOTE` or :data:`NO_SETTINGS_NOTE`). Raises
    ``ValueError`` when the archive does not verify, with the
    verification errors in the message. Nothing is ever written.

    Archived settings saved by a newer version (issue #304) are not a
    verification failure: the capture opens with default settings and the
    note is the Edit pane's own newer-version wording
    (:func:`studio.recipe.unreadable_note`), naming the archive folder.
    """
    verified = verify_archive(path)
    if not verified["ok"]:
        raise ValueError("archive verification failed: " + "; ".join(verified["errors"]))
    capture = verified["capture"]
    recipe = verified["recipe"]
    if recipe is not None:
        return capture, recipe, OPENED_NOTE
    try:
        default = Recipe(
            ops=[],
            source=recipes.source_from_file(capture),
            colour=recipes.create_colour(capture, working_space),
        )
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(f"cannot read the archived capture {capture}: {exc}") from None
    if verified["recipe_status"] == "newer":
        target = Path(path)
        folder = target if target.is_dir() else target.parent
        return capture, default, recipes.unreadable_note("newer", folder.name)
    return capture, default, NO_SETTINGS_NOTE


# ---------------------------------------------------------------------------
# attach_to_edit_page (the Edit pane seam, issue #75)
# ---------------------------------------------------------------------------

def attach_to_edit_page(page) -> None:
    """Register the raw-archive opener on an Edit pane (issue #112).

    Called by :class:`studio.ui.edit_page.EditPage` at construction
    (issue #75's ``EXTENSION_MODULES``). The opener claims an archive
    folder — or its ``export_manifest.json`` — whose manifest has
    ``"mode": "raw-archive"``, and hands back an
    :class:`studio.edit_io.EditTarget` with ``kind="archive"``, the
    label ``"{folder} (raw archive)"``, and its own ``save`` hook.

    The hook serves decision D9: **an archive is never written to**. It
    renders the archived capture to ``<archive>_renders/<stem>_edited.tiff``
    (then ``-2``, ``-3``, … — never an overwrite) plus a sidecar beside
    it whose ``source`` is the archived capture (issue #194), all BESIDE
    the archive. Nothing goes through
    :func:`studio.edit_io.save_edit`, which writes into the source's
    folder — the archive itself.

    Decision D11: when the archive fails its checksum check the opener
    shows its OWN error ``Archive {folder} failed its checksum check:
    {details}`` (the Edit pane's banner, with a next step, issue #255)
    and returns ``None``. It does not raise ``ValueError``
    there — the Edit pane's generic opener contract would wrap that in
    ``Could not open {file}: {message}`` and the two sentences would
    nest inside each other. An archive that verifies but whose capture
    cannot be read still raises, so that failure gets the honest generic
    wrap.

    Issue: https://github.com/NRC2021/densilume/issues/112

    Run from the repo root:

        python3 -m unittest tests.test_raw_archive_ui -v
    """
    from .edit_io import EditTarget

    def archive_folder(item):
        """The raw-archive folder for ``item``, or None when not one.

        ``item`` is the archive folder itself or its
        ``export_manifest.json``. Only a manifest with
        ``"mode": "raw-archive"`` is claimed; a plain export archive
        belongs to no opener.
        """
        try:
            path = Path(item)
        except (TypeError, ValueError):
            return None
        if path.is_dir():
            folder, manifest = path, path / MANIFEST_NAME
        elif path.name == MANIFEST_NAME:
            folder, manifest = path.parent, path
        else:
            return None
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if isinstance(data, dict) and data.get("mode") == "raw-archive":
            return folder
        return None

    def archived_engines(folder):
        """The engines the archive's fingerprint recorded, else ``{}``."""
        try:
            data = json.loads((folder / MANIFEST_NAME).read_text(encoding="utf-8"))
            engines = data["render_fingerprint"]["engines"]
        except (OSError, ValueError, KeyError, TypeError):
            return {}
        return engines if isinstance(engines, dict) else {}

    def next_render(renders, capture):
        """The next free ``<stem>_edited.tiff`` name under ``renders``.

        Never an overwrite: ``<stem>_edited-2.tiff``, ``-3``, …
        """
        candidate = renders / f"{capture.stem}_edited.tiff"
        counter = 1
        while candidate.exists():
            counter += 1
            candidate = renders / f"{capture.stem}_edited-{counter}.tiff"
        return candidate

    def make_save(folder, capture):
        """The target's ``save`` hook: a render BESIDE the archive (D9)."""

        def save(recipe):
            from .render import render_file

            if not isinstance(recipe, Recipe):
                return {
                    "ok": False,
                    "render": None,
                    "sidecar": None,
                    "backup": None,
                    "message": f"archive save needs a Recipe, got {recipe!r}",
                }
            render_name = None
            try:
                renders = folder.parent / (folder.name + "_renders")
                out = next_render(renders, capture)
                result = render_file(
                    str(capture), recipe, str(out), depth=recipe.output["depth"]
                )
                if not isinstance(result, dict) or not result.get("success"):
                    message = (
                        str(result.get("error"))
                        if isinstance(result, dict) and result.get("error")
                        else "the render did not succeed"
                    )
                    return {
                        "ok": False,
                        "render": None,
                        "sidecar": None,
                        "backup": None,
                        "message": message,
                    }
                render_name = str(out)
                # The render's sidecar, beside the render — the
                # capture inside the archive is only ever read. Its
                # source is the archived capture the render was made
                # from (issue #194): the provenance is kept, and the
                # render opens in Edit as itself, not edited twice.
                saved = replace(
                    recipe, source=recipes.source_from_file(str(capture))
                )
                sidecar = recipes.save_sidecar(saved, render_name)
                notes = [str(result["error"])] if result.get("error") else []
                mismatch = engine_mismatch_note(
                    archived_engines(folder), result.get("engines")
                )
                if mismatch:
                    notes.append(mismatch)
                # Like save_edit: a weaker engine is never silent, even
                # when the archive was fingerprinted with the same one
                # or recorded none (River's decision, PR #154).
                notes.extend(oplib.engine_notes(result.get("engines") or {}))
                return {
                    "ok": True,
                    "render": render_name,
                    "sidecar": str(sidecar),
                    "backup": None,
                    "message": " ".join(notes),
                }
            except Exception as exc:
                return {
                    "ok": False,
                    "render": render_name,
                    "sidecar": None,
                    "backup": None,
                    "message": str(exc) or repr(exc),
                }

        return save

    def opener(item):
        """``EditTarget`` for one raw archive, or None when not claimed.

        Decision D11: a checksum failure is the opener's own error (the
        pane's banner, issue #255) and ``None`` — never a raised
        ``ValueError``.
        """
        folder = archive_folder(item)
        if folder is None:
            return None
        verified = verify_archive(folder)
        if not verified["ok"]:
            page.show_error(
                "Archive {folder} failed its checksum check: {details}".format(
                    folder=folder.name,
                    details="; ".join(verified["errors"]),
                ),
                CHECKSUM_FAILED_NEXT_STEP,
            )
            return None
        capture, recipe, note = open_archive(folder, page.get_working_space())
        return EditTarget(
            image_path=str(capture),
            recipe=recipe,
            note=note,
            kind="archive",
            label=f"{folder.name} (raw archive)",
            save=make_save(folder, Path(capture)),
        )

    page.register_opener(opener, (MANIFEST_NAME,), "Raw archives")
