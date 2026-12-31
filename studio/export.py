"""Export/archive module for Densilume Studio.

Packages a chosen converted positive together with the original scan
into an archive directory: both files are copied (the original scan is
never modified — copy only), a human-readable JSON manifest records
checksums, image statistics, and the adapter provenance, and a contact
sheet can be generated for quick visual reference. When the original
has a recipe sidecar (``<capture>.densilume.json``, issue #74), it is
copied into the archive and the manifest's ``recipe`` entry records its
schema and hash.

Everything here is stdlib + PIL. Failures are reported in the result
dict rather than raised.
"""

import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from .adapters.base import image_stats, sha256_file
from .icc import INTENTS, convert_icc_profile, describe_profile, embed_icc_profile
from . import metadata as metadata_module
from . import recipe as recipes


MANIFEST_NAME = "export_manifest.json"

SCANNER_MODEL = "Epson Perfection V550 Photo"

_BIT_DEPTH_NOTE_FALLBACK = (
    "8-bit acquisition only: 16-bit transfer is a verified limitation "
    "on this scanner path (see ADR-0006)."
)


# ---------------------------------------------------------------------------
# Adapter result normalization
# ---------------------------------------------------------------------------

def _normalize_result(result, fallback_name: Optional[str] = None) -> dict:
    """Normalize a ConversionResult or plain result dict into one record.

    Accepts either a ConversionResult from the adapters (or anything
    exposing ``to_dict()``) or the plain dicts the convert pane builds
    (status / outputs / stats / warnings / duration), with the adapter
    name supplied via ``fallback_name``.
    """
    if hasattr(result, "to_dict"):
        d = result.to_dict()
    elif isinstance(result, dict):
        d = dict(result)
    else:
        d = {}

    name = (
        getattr(result, "adapter_name", None)
        or d.get("adapter")
        or d.get("adapter_name")
        or d.get("name")
        or fallback_name
        or "unknown"
    )
    exit_code = d.get("exit_code", getattr(result, "exit_code", None))
    status = d.get("status")
    if status is None:
        status = "pass" if exit_code == 0 else "fail"
    outputs = d.get("outputs", getattr(result, "outputs", None)) or []
    warnings = d.get("warnings", getattr(result, "warnings", None)) or []
    duration = d.get(
        "duration_seconds",
        d.get("duration", getattr(result, "duration_seconds", None)),
    )
    return {
        "name": name,
        "tool_version": d.get("tool_version", getattr(result, "tool_version", None)),
        "command": d.get("command", getattr(result, "command", None)),
        "exit_code": exit_code,
        "status": status,
        "duration_seconds": duration,
        "outputs": list(outputs),
        "warnings": list(warnings),
    }


def _iter_adapter_results(adapter_results) -> List[dict]:
    """Normalize whatever shape adapter_results comes in as."""
    if not adapter_results:
        return []
    if isinstance(adapter_results, dict):
        return [
            _normalize_result(result, fallback_name=name)
            for name, result in adapter_results.items()
        ]
    return [_normalize_result(result) for result in adapter_results]


def _find_producing_adapter(results: List[dict], selected_output_path: str):
    """Return the record whose outputs include the selected positive."""
    selected_real = os.path.realpath(selected_output_path)
    for record in results:
        for output in record["outputs"]:
            if os.path.realpath(output) == selected_real:
                return record
    return None


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _image_info_lazy(path: Path) -> tuple:
    """Return (dimensions, format, error) without decoding pixel data."""
    try:
        from PIL import Image

        with Image.open(str(path)) as im:
            return list(im.size), im.format, None
    except Exception as e:
        return None, None, f"cannot open image: {e}"


def _positive_stats(path: Path) -> tuple:
    """Return (info dict, error string) for the selected positive."""
    stats = image_stats(str(path))
    if "error" in stats:
        return None, stats["error"]
    mean_rgb = stats.get("mean_rgb")
    if mean_rgb is None and "mean" in stats:
        # Grayscale image — report the single mean across RGB channels.
        mean_rgb = [round(stats["mean"], 2)] * 3
    info = {
        "dimensions": stats.get("size"),
        "format": stats.get("format"),
        "mode": stats.get("mode"),
        "mean_rgb": mean_rgb,
    }
    return info, None


def _archive_copy(src: Path, dest: Path, errors: List[str]) -> Optional[str]:
    """Copy src to dest (src is only ever read) and verify the copy.

    Returns the SHA-256 of the archived file, or None on failure (the
    reason is appended to ``errors``).
    """
    try:
        shutil.copy2(str(src), str(dest))
        src_hash = sha256_file(str(src))
        dest_hash = sha256_file(str(dest))
    except OSError as e:
        errors.append(f"Failed to archive {src} -> {dest}: {e}")
        return None
    if src_hash != dest_hash:
        errors.append(f"Archived copy of {src} failed verification (sha256 mismatch)")
        return None
    return src_hash


def _environment_info() -> dict:
    """Scanner model and the 8-bit limitation note."""
    bit_depth_note = _BIT_DEPTH_NOTE_FALLBACK
    try:
        from .acquire import scan_16bit_unsupported

        bit_depth_note = scan_16bit_unsupported()
    except Exception:
        pass
    return {
        "scanner_model": SCANNER_MODEL,
        "bit_depth_limitation": bit_depth_note,
    }


# ---------------------------------------------------------------------------
# Named batches (issue #105)
# ---------------------------------------------------------------------------

#: Characters allowed in a batch name; everything else becomes "-".
_BATCH_DISALLOWED = re.compile(r"[^A-Za-z0-9._-]+")

#: Runs of the dash placeholder collapse into one.
_BATCH_DASHES = re.compile(r"-{2,}")

#: Hard cap for a batch name (issue #105).
BATCH_NAME_MAX = 64


def sanitize_batch_name(name) -> str:
    """Make ``name`` safe as ONE folder/file-name component (issue #105).

    Batch names come straight from a text field and end up as path
    components, so this sanitises rather than raising:

    - surrounding whitespace is trimmed;
    - runs of characters outside ``[A-Za-z0-9._-]`` (spaces, unicode,
      path separators, …) become a single ``-``;
    - repeated ``-`` collapse into one;
    - leading/trailing ``.`` and ``-`` are stripped, so ``..``,
      ``.hidden`` and ``-`` never survive;
    - the result is capped at ``BATCH_NAME_MAX`` characters.

    The result NEVER contains a path separator. When nothing valid
    remains (or the input is not a string) the result is ``""`` — the
    caller treats that as "batch naming disabled".
    """
    if not isinstance(name, str):
        return ""
    cleaned = _BATCH_DISALLOWED.sub("-", name.strip())
    cleaned = _BATCH_DASHES.sub("-", cleaned)
    cleaned = cleaned.strip(".-")
    cleaned = cleaned[:BATCH_NAME_MAX].strip(".-")
    return cleaned


def reserve_batch_index(counters: dict, name: str) -> int:
    """Reserve the next 1-based output index for a batch (issue #105).

    The single counter-advance implementation: returns
    ``counters[name] + 1`` (or 1 for a new batch) and stores it back
    into ``counters``. Callers persist the dict (``Settings.
    reserve_batch_index`` does) so two runs never share an index.

    Raises ``ValueError`` on genuinely bad parameters (a non-dict
    ``counters`` or an empty/non-string ``name``).
    """
    if not isinstance(counters, dict):
        raise ValueError("counters must be a dict")
    if not isinstance(name, str) or not name:
        raise ValueError("batch name must be a non-empty string")
    index = int(counters.get(name, 0) or 0) + 1
    counters[name] = index
    return index


def batch_base_name(name: str, index: int) -> str:
    """The shared ``<name>_<index:03d>`` base for one batch output.

    Every auxiliary file (capture, passes, adjusted) keeps this base
    plus its existing suffix. The index format grows naturally past
    999. Raises ``ValueError`` on genuinely bad parameters.
    """
    if not isinstance(name, str) or not name:
        raise ValueError("batch name must be a non-empty string")
    if isinstance(index, bool) or not isinstance(index, int):
        raise ValueError("batch index must be an integer")
    if index < 1:
        raise ValueError("batch index must be >= 1")
    return f"{name}_{index:03d}"


# ---------------------------------------------------------------------------
# export_scan
# ---------------------------------------------------------------------------

#: :func:`export_scan`'s ``recipe_sidecar`` default: look the sidecar up.
_FIND_SIDECAR = object()


def export_scan(
    original_path: str,
    selected_output_path: Optional[str] = None,
    output_dir: Optional[str] = None,
    adapter_results=None,
    options: Optional[dict] = None,
    icc_profile_bytes: Optional[bytes] = None,
    metadata: Optional[dict] = None,
    *,
    recipe_sidecar=_FIND_SIDECAR,
    convert_intent: Optional[str] = None,
) -> dict:
    """Archive a scan and its chosen converted positive.

    Copies the original scan TIFF (and, when one exists, the selected
    positive) into ``output_dir`` (the original is never modified),
    then writes a human-readable JSON manifest describing the files,
    the adapter that produced the selected positive, all other adapter
    results, and the scanner environment.

    Args:
        original_path: Path to the original scan TIFF (read-only).
        selected_output_path: Path to the converted positive to
            archive. Optional (issue #105): when ``None`` — e.g. the
            scan was archived without conversion — only the original
            is copied, the manifest records ``"positive_path": null``,
            and no positive copy is fabricated.
        output_dir: Destination directory for the archive.
        adapter_results: ConversionResult objects or result dicts,
            as a list or a {adapter_name: result} mapping.
        options: Optional export options dict, recorded in the manifest.
        icc_profile_bytes: Optional validated ICC profile bytes to
            embed into the archived positive copy (issue #4). The
            original scan copy is never touched. Requires a matching
            ``options["icc_profile"]`` entry so the assignment is
            recorded in the manifest. Ignored without a positive.
            Embedded only when lossless (issue #205); otherwise the
            positive is copied byte-identical and the manifest's
            ``embed_skip_reason`` says why.
        metadata: Optional dict of per-picture fields (title, date taken,
            film stock, …; :data:`studio.metadata.FIELDS`) given at export
            time. Without it, the metadata record beside the original
            (``<scan>.lumenosity.meta.json``) is used. Issue #116: the
            archive gets the record, an XMP sidecar beside each archived
            image and EXIF in the archived positive when that changes no
            pixel; the original copy stays byte-identical. The manifest's
            ``metadata`` block records it, with the time the scan was made
            (when it was recorded then). Nothing is written when there is
            no metadata.
        recipe_sidecar: The sidecar to archive with the original, or
            ``None`` for none. Left out, it is looked up as
            :func:`studio.recipe.load_sidecar` does; the raw archive
            passes the one it chose (issue #195), so a fallback
            candidate is never archived with the wrong capture.
        convert_intent: One of ``studio.icc.INTENTS`` (issue #108): the
            archived positive's colours are converted to the profile
            with this rendering intent, and the manifest's
            ``icc_profile`` entry records ``intent``,
            ``source_profile``, ``target_profile``, ``converted``,
            ``convert_skip_reason`` and ``source_sha256`` (the
            positive's hash before the conversion). ``None`` only
            attaches the profile, without converting.

    Returns:
        dict with keys: success, manifest_path, original_path,
        positive_path, recipe_path: archived sidecar path or None,
        icc_skip_reason: the plain-language reason the profile was left
        out of the positive, or None (issue #284), and errors. Never
        raises on missing files — problems are reported in ``errors``.

    When the original has a recipe sidecar (``<capture>.densilume.json``,
    issue #74), it is copied into the archive and the manifest's
    ``recipe`` entry records its schema and hash.
    """
    errors: List[str] = []
    result = {
        "success": False,
        "manifest_path": None,
        "original_path": None,
        "positive_path": None,
        "recipe_path": None,
        # Issue #284: why the ICC profile was left out of the positive
        # (the manifest's ``embed_skip_reason``), so the page can say so.
        "icc_skip_reason": None,
        "errors": errors,
    }

    original = Path(original_path) if original_path else None
    positive = Path(selected_output_path) if selected_output_path else None

    if original is None or not original.is_file():
        errors.append(f"Original scan not found: {original_path}")
    if positive is not None and not positive.is_file():
        errors.append(f"Selected positive not found: {selected_output_path}")
    if not output_dir:
        errors.append(f"No output directory given: {output_dir}")
    if convert_intent is not None and convert_intent not in INTENTS:
        errors.append(f"Unknown rendering intent: {convert_intent!r}")
    if errors:
        return result

    out_dir = Path(output_dir)
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        errors.append(f"Cannot create output directory {output_dir}: {e}")
        return result

    # Destination names — disambiguate if both share a basename
    # (e.g. negpy's TIFF output has the same name as the scan).
    original_dest = out_dir / original.name
    positive_dest = None
    if positive is not None:
        positive_dest = out_dir / positive.name
        if positive_dest == original_dest:
            positive_dest = out_dir / f"{positive.stem}_positive{positive.suffix}"

    # Copy the files and record verified checksums.
    original_hash = _archive_copy(original, original_dest, errors)
    if original_hash is None:
        return result
    positive_hash = None
    if positive is not None:
        positive_hash = _archive_copy(positive, positive_dest, errors)
        if positive_hash is None:
            return result

    result["original_path"] = str(original_dest)
    if positive_dest is not None:
        result["positive_path"] = str(positive_dest)

    # The capture's edit recipe (issue #74): archive the sidecar beside
    # the original and record its hash. A missing sidecar records null;
    # an unreadable one is noted and NOT archived — never a failure.
    recipe_entry = None
    if recipe_sidecar is _FIND_SIDECAR:
        loaded = recipes.load_sidecar(str(original))
    else:
        loaded = recipes.load_sidecar_at(recipe_sidecar)
    if loaded["status"] == "loaded":
        sidecar_dest = out_dir / loaded["path"].name
        sidecar_file_hash = _archive_copy(loaded["path"], sidecar_dest, errors)
        if sidecar_file_hash is None:
            return result
        result["recipe_path"] = str(sidecar_dest)
        recipe_entry = {
            "status": "archived",
            "schema": recipes.SCHEMA,
            "sha256": loaded["hash"],
            "steps": recipes.describe(loaded["recipe"]),
            "sidecar_path": str(loaded["path"]),
            "archived_as": sidecar_dest.name,
            "file_sha256": sidecar_file_hash,
        }
    elif loaded["status"] in ("corrupt", "newer"):
        recipe_entry = {
            "status": "unreadable",
            "schema": None,
            "sha256": None,
            "steps": None,
            "sidecar_path": str(loaded["path"]),
            "archived_as": None,
            "file_sha256": None,
            "note": (
                f"The settings sidecar was {recipes.NEWER_VERSION} "
                f"({loaded['message']}); it was not archived."
                if loaded["status"] == "newer"
                else f"The settings sidecar could not be read ({loaded['message']}); "
                "it was not archived."
            ),
        }

    # Embed the assigned ICC profile into the archived positive (issue #4).
    # The archived original scan copy stays byte-identical; only the
    # converted positive — a file this archive owns — is rewritten.
    icc_entry = None
    if positive_dest is not None and isinstance(options, dict) and options.get("icc_profile") is not None:
        icc_entry = dict(options["icc_profile"])
    if icc_entry is not None:
        if icc_profile_bytes:
            if convert_intent is None:
                embed = embed_icc_profile(str(positive_dest), icc_profile_bytes)
            else:
                embed = convert_icc_profile(
                    str(positive_dest), icc_profile_bytes, convert_intent
                )
                icc_entry.update(
                    intent=convert_intent,
                    source_profile=embed["source_profile"],
                    target_profile={
                        "choice": icc_entry.get("choice"),
                        **describe_profile(icc_profile_bytes),
                    },
                    converted=embed["converted"],
                    convert_skip_reason=embed["skip_reason"] or embed["error"],
                    source_sha256=positive_hash,
                )
            if embed["success"]:
                icc_entry["embedded"] = True
                # The archived file changed — re-hash the final bytes.
                positive_hash = sha256_file(str(positive_dest))
            elif embed.get("skip_reason"):
                # Issue #205: the profile could not be added without
                # changing the positive, so its copy stays byte-identical.
                icc_entry["embedded"] = False
                icc_entry["embed_skip_reason"] = embed["skip_reason"]
                result["icc_skip_reason"] = embed["skip_reason"]
            else:
                icc_entry["embedded"] = False
                icc_entry["embed_error"] = embed["error"]
                errors.append(f"ICC profile embedding failed: {embed['error']}")
        else:
            icc_entry["embedded"] = False

    # Metadata (issue #116): the record, XMP beside each archived image, and
    # EXIF inside the archived positive. The original copy is never opened.
    metadata_entry, metadata_errors = metadata_module.archive_metadata(
        original, original_dest, positive_dest, out_dir, metadata
    )
    errors.extend(metadata_errors)
    if ((metadata_entry or {}).get("embedded") or {}).get("embedded"):
        positive_hash = sha256_file(str(positive_dest))  # the final bytes

    # Identify the adapter that produced the selected positive.
    records = _iter_adapter_results(adapter_results)
    producing = (
        _find_producing_adapter(records, str(positive))
        if positive is not None
        else None
    )
    if producing is None:
        producing_adapter = {
            "name": None,
            "version": None,
            "command": None,
            "exit_code": None,
        }
    else:
        producing_adapter = {
            "name": producing["name"],
            "version": producing["tool_version"],
            "command": producing["command"],
            "exit_code": producing["exit_code"],
        }
    others = [
        {
            "name": record["name"],
            "status": record["status"],
            "duration_seconds": record["duration_seconds"],
            "warnings": record["warnings"],
        }
        for record in records
        if record is not producing
    ]

    # Image statistics.
    original_dims, original_format, original_error = _image_info_lazy(original)
    if original_error:
        errors.append(f"Original scan unreadable: {original_error}")
    positive_info, positive_error = None, None
    if positive is not None:
        positive_info, positive_error = _positive_stats(positive)
        if positive_error:
            errors.append(f"Selected positive unreadable: {positive_error}")
    if original_error or positive_error:
        return result

    if positive is not None:
        selected_positive_entry = {
            "path": str(positive),
            "sha256": positive_hash,
            "dimensions": positive_info["dimensions"],
            "format": positive_info["format"],
            "mode": positive_info["mode"],
            "mean_rgb": positive_info["mean_rgb"],
            "archived_as": positive_dest.name,
            "adapter": producing_adapter,
            "icc_profile": icc_entry,
        }
    else:
        # No converted positive (issue #105): the archive holds the
        # original only, and the manifest says so honestly instead of
        # fabricating a positive entry.
        selected_positive_entry = {
            "positive_path": None,
            "path": None,
            "sha256": None,
            "dimensions": None,
            "format": None,
            "mode": None,
            "mean_rgb": None,
            "archived_as": None,
            "adapter": {
                "name": None,
                "version": None,
                "command": None,
                "exit_code": None,
            },
            "icc_profile": None,
            "note": (
                "No converted positive: the scan was archived "
                "unconverted, so the archive holds the original only."
            ),
        }

    manifest = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "original_scan": {
            "path": str(original),
            "sha256": original_hash,
            "dimensions": original_dims,
            "format": original_format,
            "archived_as": original_dest.name,
        },
        "selected_positive": selected_positive_entry,
        "recipe": recipe_entry,
        "metadata": metadata_entry,
        "other_adapters": others,
        "environment": _environment_info(),
    }
    if positive is not None and producing is None:
        manifest["manifest_note"] = (
            "No adapter in adapter_results listed the selected output "
            "in its outputs; adapter provenance is unknown."
        )
    if options:
        manifest["options"] = options

    manifest_path = out_dir / MANIFEST_NAME
    try:
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    except OSError as e:
        errors.append(f"Failed to write manifest {manifest_path}: {e}")
        return result

    result["manifest_path"] = str(manifest_path)
    result["success"] = True
    return result


def export_raw_archive(original_path, output_dir) -> dict:
    """Archive an untouched capture plus its settings (issue #112).

    Thin alias for :func:`studio.raw_archive.export_raw_archive`, so a
    caller holding :mod:`studio.export` can archive without a second
    import. The raw-archive core lives in :mod:`studio.raw_archive`
    (fingerprint, manifest rewrite, verification); this wrapper only
    delegates. Like the core it never raises and never writes into an
    existing archive.
    """
    from .raw_archive import export_raw_archive as _export_raw_archive

    return _export_raw_archive(original_path, output_dir)


# ---------------------------------------------------------------------------
# Contact sheet
# ---------------------------------------------------------------------------

def _load_font():
    """Try DejaVu Sans, fall back to PIL's default bitmap font."""
    from PIL import ImageFont

    for name in ("DejaVuSans", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, 14)
        except OSError:
            continue
    return ImageFont.load_default()


def _fit_thumb(im, thumb_size):
    """Scale an image to fit inside thumb_size, preserving aspect."""
    im.thumbnail(thumb_size)
    return im


def generate_contact_sheet(
    image_paths,
    output_path: str,
    columns: int = 3,
    thumb_size=(400, 500),
    jpeg_quality: int = 90,
):
    """Create a JPEG contact sheet (grid of labeled thumbnails).

    Each image is scaled to fit inside ``thumb_size`` preserving its
    aspect ratio, with the filename centered below it in black on a
    white background. Unreadable or missing images get a light-gray
    placeholder cell so their label still shows.

    Args:
        image_paths: Iterable of image file paths.
        output_path: Where to write the JPEG.
        columns: Thumbnails per row.
        thumb_size: (width, height) bounding box per thumbnail.

    Returns:
        The output path. Raises only for empty input or an unwritable
        destination.
    """
    from PIL import Image, ImageDraw

    paths = [Path(p) for p in image_paths]
    if not paths:
        raise ValueError("generate_contact_sheet requires at least one image path")

    columns = max(1, int(columns))
    thumb_w, thumb_h = thumb_size
    font = _load_font()
    label_h = 22
    pad = 12
    gap = 12
    cell_w = thumb_w
    cell_h = thumb_h + label_h

    rows = -(-len(paths) // columns)  # ceil
    sheet_w = pad * 2 + columns * cell_w + (columns - 1) * gap
    sheet_h = pad * 2 + rows * cell_h + (rows - 1) * gap

    sheet = Image.new("RGB", (sheet_w, sheet_h), "white")
    draw = ImageDraw.Draw(sheet)

    for index, path in enumerate(paths):
        col = index % columns
        row = index // columns
        x = pad + col * (cell_w + gap)
        y = pad + row * (cell_h + gap)

        thumb = None
        if path.is_file():
            try:
                with Image.open(str(path)) as im:
                    thumb = _fit_thumb(im, (thumb_w, thumb_h)).convert("RGB")
            except Exception:
                thumb = None

        if thumb is None:
            # Placeholder cell for unreadable/missing images.
            draw.rectangle(
                [x, y, x + cell_w - 1, y + thumb_h - 1],
                fill=(224, 224, 224),
                outline=(160, 160, 160),
            )
            draw.text(
                (x + 8, y + 8),
                "unreadable",
                fill=(128, 128, 128),
                font=font,
            )
        else:
            # Center the thumbnail in its cell.
            tx = x + (cell_w - thumb.width) // 2
            ty = y + (thumb_h - thumb.height) // 2
            sheet.paste(thumb, (tx, ty))

        # Filename label, centered below the cell, truncated to fit.
        label = path.name
        bbox = draw.textbbox((0, 0), label, font=font)
        text_w = bbox[2] - bbox[0]
        if text_w > cell_w - 4:
            while label and text_w > cell_w - 4:
                label = label[:-1]
                bbox = draw.textbbox((0, 0), label + "…", font=font)
                text_w = bbox[2] - bbox[0]
            label += "…"
            bbox = draw.textbbox((0, 0), label, font=font)
            text_w = bbox[2] - bbox[0]
        lx = x + (cell_w - text_w) // 2 - bbox[0]
        ly = y + thumb_h + ((label_h - (bbox[3] - bbox[1])) // 2) - bbox[1]
        draw.text((lx, ly), label, fill="black", font=font)

    out = Path(output_path)
    if out.parent:
        out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(str(out), "JPEG", quality=int(jpeg_quality))
    return str(out)


# ---------------------------------------------------------------------------
# Checksums
# ---------------------------------------------------------------------------

def compute_checksums(directory: str) -> dict:
    """Compute SHA-256 for every file under a directory.

    Walks the tree deterministically (sorted) and returns a dict of
    relative POSIX path -> sha256 hex digest. Unreadable files are
    skipped; a missing directory yields an empty dict.
    """
    root = Path(directory)
    checksums = {}
    if not root.is_dir():
        return checksums

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for filename in sorted(filenames):
            file_path = Path(dirpath) / filename
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(root).as_posix()
            try:
                checksums[rel] = sha256_file(str(file_path))
            except OSError:
                continue
    return checksums
