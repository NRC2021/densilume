"""Metadata: what a picture shows and where it came from (issue #116).

A photographer records a title, a description, the date the picture was
taken (not the scan date), the film stock, camera, lens, roll and frame,
photographer, copyright and notes. This module keeps those in a small
record beside the capture, and on export writes them into the archive:

- a **metadata record**, ``<capture>.lumenosity.meta.json`` (schema
  ``lumenosity.metadata/1``): the fields above plus ``captured_at``, the
  moment the SCAN happened, taken by the scanner code when the scan
  starts. A new scan written over a file starts a fresh record;
- **EXIF** inside the archived positive (a file the archive owns), for the
  tags EXIF has a place for: ImageDescription, Artist, Copyright,
  DateTimeOriginal (the date taken), and DateTimeDigitized with
  OffsetTimeDigitized ``+00:00`` (the scan time, in UTC);
- an **XMP sidecar** ``<file>.xmp`` beside each archived image, carrying
  every field. XMP is UTF-8, so it is also where text EXIF cannot hold goes.

Only Pillow and the standard library write anything. The original scan is
never opened for writing: embedding rewrites the archive's own copy of a
positive, atomically, and only when that changes no pixel (an 8-bit TIFF
saved with a lossless compression, or a JPEG, whose EXIF block is replaced
byte for byte without re-encoding it). Otherwise the file is left alone and
the XMP sidecar still holds the values.

EXIF text is 7-bit ASCII. Pillow would turn anything else into ``?``, so a
value with other characters is NOT written to EXIF; it stays in the XMP
sidecar and the manifest says so.

Pure module: no GTK, no scanner. :func:`record_capture_time`,
:func:`discard_record` and :func:`archive_metadata` never raise; everything else raises ``ValueError``
on bad parameters.

Issue: https://github.com/NRC2021/densilume/issues/116

Run its tests from the repo root:

    python3 -m unittest tests.test_metadata -v
"""

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from . import icc
from . import recipe as recipe_module

SCHEMA = "lumenosity.metadata/1"

#: ``<capture>`` + this is the metadata record beside a capture.
SIDECAR_SUFFIX = ".lumenosity.meta.json"

#: The per-file fields, in the order the form and the XMP list them.
FIELDS = (
    "title",
    "description",
    "date_taken",
    "film_stock",
    "camera",
    "lens",
    "roll_frame",
    "photographer",
    "copyright",
    "notes",
)

#: Longest text a field may hold.
MAX_FIELD_LENGTH = 4000

#: Fields that may run over several lines.
_MULTILINE = ("description", "notes")

_XMP_MAX_BYTES = 1 << 20

NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "dc": "http://purl.org/dc/elements/1.1/",
    "exif": "http://ns.adobe.com/exif/1.0/",
    "tiff": "http://ns.adobe.com/tiff/1.0/",
    "aux": "http://ns.adobe.com/exif/1.0/aux/",
    # The app's own fields (film stock, roll and frame, notes), named
    # after the app, Lumenosity (issue #172). The address is a fixed
    # label that never has to open, and it cannot change once exported
    # files carry it.
    "lumenosity": "https://github.com/NRC2021/lumenosity/ns/1.0/",
}
for _prefix, _uri in NS.items():
    ET.register_namespace(_prefix, _uri)

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EXIF_DATE = re.compile(r"^(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})$")

_EXIF_IFD = 0x8769
_TAG_DESCRIPTION, _TAG_ARTIST, _TAG_COPYRIGHT = 270, 315, 33432
_TAG_DATE_ORIGINAL, _TAG_DATE_DIGITIZED = 36867, 36868
_TAG_OFFSET_DIGITIZED = 36882  # OffsetTimeDigitized (EXIF 2.31)
#: Tags whose value is an offset to another directory. Copying one into a
#: rebuilt EXIF block would point at the wrong bytes, so they are dropped.
_GPS_IFD, _INTEROP_IFD = 0x8825, 0xA005
_POINTER_TAGS = (_EXIF_IFD, _GPS_IFD, _INTEROP_IFD)
#: The tags that live in the Exif directory rather than the main one.
_SUB_TAGS = (_TAG_DATE_ORIGINAL, _TAG_DATE_DIGITIZED, _TAG_OFFSET_DIGITIZED)


# --- values ---------------------------------------------------------------

def parse_date(text):
    """Normalise a date taken to ``YYYY-MM-DD`` or ``YYYY-MM-DDTHH:MM:SS``.

    Accepts ISO dates and date-times (``2026-12-01``, ``2026-12-01
    09:30``, ``2026-12-01T09:30:15``) and EXIF's ``2026:12:01 09:30:15``.
    Raises ValueError for anything else, including a day that does not
    exist.
    """
    if not isinstance(text, str):
        raise ValueError(f"a date must be text, got {text!r}")
    value = text.strip()
    exif = _EXIF_DATE.match(value)
    if exif:
        value = "{}-{}-{}T{}:{}:{}".format(*exif.groups())
    value = value.replace(" ", "T", 1)
    for pattern, fmt in (
        ("%Y-%m-%d", "%Y-%m-%d"),
        ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:00"),
        ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S"),
    ):
        try:
            parsed = datetime.strptime(value, pattern)
        except ValueError:
            continue
        if parsed.year < 1826:  # the first photograph
            break
        return parsed.strftime(fmt)
    raise ValueError(
        f"not a date: {text!r} (use YYYY-MM-DD, optionally with a time HH:MM[:SS])"
    )


def normalise(fields):
    """A complete ``{field: text or None}`` dict for ``fields``.

    Unknown keys, values that are not text, text over
    :data:`MAX_FIELD_LENGTH`, control characters (a new line is fine in
    ``description`` and ``notes``) and an invalid ``date_taken`` raise
    ValueError. Blank text becomes None; surrounding blanks are removed.
    """
    if not isinstance(fields, dict):
        raise ValueError(f"metadata must be a dict, got {fields!r}")
    unknown = sorted(set(fields) - set(FIELDS))
    if unknown:
        raise ValueError(f"unknown metadata field(s): {', '.join(map(str, unknown))}")
    result = {}
    for name in FIELDS:
        value = fields.get(name)
        if value is None:
            result[name] = None
            continue
        if not isinstance(value, str):
            raise ValueError(f"{name} must be text, got {value!r}")
        text = value.strip()
        if name in _MULTILINE:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        elif "\n" in text or "\r" in text:
            raise ValueError(f"{name} must be one line")
        if len(text) > MAX_FIELD_LENGTH:
            raise ValueError(f"{name} is too long ({len(text)} > {MAX_FIELD_LENGTH})")
        if _CONTROL.search(text):
            raise ValueError(f"{name} contains a control character")
        if not text:
            result[name] = None
        elif name == "date_taken":
            result[name] = parse_date(text)
        else:
            result[name] = text
    return result


def _check_captured_at(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"captured_at must be text, got {value!r}")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"captured_at is not an ISO 8601 time: {value!r}") from None
    if parsed.tzinfo is None:
        raise ValueError(f"captured_at needs a time zone (UTC): {value!r}")
    return value


@dataclass
class Record:
    """What is known about one picture: its fields and its scan time."""

    fields: dict = field(default_factory=dict)
    captured_at: str = None

    def __post_init__(self):
        self.fields = normalise(self.fields)
        self.captured_at = _check_captured_at(self.captured_at)

    def filled(self):
        """``{field: text}`` for the fields that have a value."""
        return {k: v for k, v in self.fields.items() if v is not None}

    def is_empty(self):
        return not self.filled() and self.captured_at is None

    def to_dict(self):
        return {"schema": SCHEMA, "fields": dict(self.fields), "captured_at": self.captured_at}

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError(f"a metadata record must be an object, got {data!r}")
        extra = sorted(set(data) - {"schema", "fields", "captured_at"})
        if extra:
            raise ValueError(f"unknown key(s) in the metadata record: {', '.join(extra)}")
        if data.get("schema") != SCHEMA:
            raise ValueError(
                f"unsupported metadata schema {data.get('schema')!r} (this build reads {SCHEMA!r})"
            )
        return cls(fields=data.get("fields") or {}, captured_at=data.get("captured_at"))


# --- the record on disk ---------------------------------------------------

def meta_path(image_path):
    """``<image>.lumenosity.meta.json``: where ``image_path``'s record lives."""
    recipe_module.sidecar_path(image_path)  # the same ValueError for a bad path
    return Path(str(image_path) + SIDECAR_SUFFIX)


def meta_candidates(image_path):
    """The records that may describe ``image_path``, best first.

    Like the settings sidecar's: the file's own, then the capture an
    ``_adjusted`` file came from, then ``<base>_capture8``
    (:func:`studio.recipe.sidecar_captures`). The record has had only its
    Lumenosity name, so there is no older name to look for.
    """
    return [
        Path(str(capture) + SIDECAR_SUFFIX)
        for capture in recipe_module.sidecar_captures(image_path)
    ]


def load(path):
    """Read a metadata record file; raises ValueError when it is not valid."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path} is not valid JSON: {exc}") from None
    return Record.from_dict(data)


def save(record, path):
    """Write ``record`` to ``path`` (must end in ``.json``), atomically."""
    if not isinstance(record, Record):
        raise ValueError(f"save needs a Record, got {record!r}")
    target = Path(path)
    if target.suffix.lower() != ".json":
        raise ValueError(f"a metadata record path must end in .json, got {str(path)!r}")
    text = json.dumps(record.to_dict(), indent=2, ensure_ascii=False) + "\n"
    tmp = target.with_name(target.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()
    return target


def load_for(image_path):
    """The record that describes ``image_path``. NEVER raises.

    ``{"status": "loaded" | "missing" | "corrupt", "record", "path",
    "message"}``; ``record`` is an empty :class:`Record` unless loaded.
    """
    found = None
    try:
        for candidate in meta_candidates(image_path):
            if candidate.is_file():
                found = candidate
                break
        if found is None:
            return {"status": "missing", "record": Record(), "path": None, "message": None}
        return {"status": "loaded", "record": load(found), "path": found, "message": None}
    except (OSError, ValueError, TypeError) as exc:
        return {"status": "corrupt", "record": Record(), "path": found, "message": str(exc)}


def now_utc():
    """The current time as ``captured_at`` text (UTC, whole seconds)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_capture_time(image_path, when=None):
    """Record when the scan that made ``image_path`` happened. NEVER raises.

    Called by the scanner code once a scan (or the merge or crop that
    makes an exposure's file) has written ``image_path``. It writes
    ``<image>.lumenosity.meta.json`` with ``captured_at`` (``when``, ISO 8601
    with a time zone, taken when the scan started; default: now, UTC).

    A new scan is a new picture, so the record always starts fresh: a
    record left by an earlier scan of the same file name is replaced, and
    none of its fields or its scan time carry over. The image is never
    opened. Returns the record's path, or None when nothing was written.
    """
    try:
        stamp = _check_captured_at(when) if when is not None else now_utc()
        return save(Record(captured_at=stamp), meta_path(image_path))
    except Exception:
        return None


def discard_record(image_path):
    """Remove the metadata record beside ``image_path``. NEVER raises.

    Used for intermediate scans (multi-pass and multi-sample passes, the
    single capture a split crops from): the exposure's own file carries the
    scan time, so their records would be orphans. The image itself is
    never touched. Returns True when a record was removed.
    """
    try:
        path = meta_path(image_path)
        if path.is_file():
            path.unlink()
            return True
    except Exception:
        pass
    return False


# --- EXIF -----------------------------------------------------------------

def _exif_date(iso):
    """``2026-12-01`` / ``2026-12-01T09:30:15`` / ``...+00:00`` -> EXIF's text."""
    value = parse_date(iso[:19]) if iso else None
    if value is None:
        return None
    if len(value) == 10:
        value += "T00:00:00"
    return value.replace("-", ":", 2).replace("T", " ")


def _is_ascii(text):
    return all(ord(c) < 128 for c in text)


def exif_values(record):
    """``(values, left_out)`` for a record: the EXIF tags to write.

    ``values`` maps tag id to ASCII text (ImageDescription, Artist,
    Copyright in the main directory; DateTimeOriginal, DateTimeDigitized
    and OffsetTimeDigitized for the Exif directory). DateTimeDigitized is
    written in UTC, so OffsetTimeDigitized is always ``+00:00``. ``left_out`` maps a field
    name to why it was not written: EXIF text is ASCII, so a value with
    other characters stays in the XMP sidecar.

    The description tag holds the description, or the title when there is
    no description.
    """
    fields = record.filled()
    values, left_out = {}, {}
    wanted = (
        (_TAG_DESCRIPTION, "description" if "description" in fields else "title"),
        (_TAG_ARTIST, "photographer"),
        (_TAG_COPYRIGHT, "copyright"),
    )
    for tag, name in wanted:
        text = fields.get(name)
        if text is None:
            continue
        if _is_ascii(text):
            values[tag] = text
        else:
            left_out[name] = "has characters EXIF text cannot hold; kept in the XMP sidecar"
    if "date_taken" in fields:
        values[_TAG_DATE_ORIGINAL] = _exif_date(fields["date_taken"])
    if record.captured_at:
        values[_TAG_DATE_DIGITIZED] = _exif_date(_utc_text(record.captured_at))
        values[_TAG_OFFSET_DIGITIZED] = "+00:00"
    return values, left_out


def _utc_text(iso):
    """``captured_at`` as a UTC date-time without the zone, for EXIF."""
    parsed = datetime.fromisoformat(iso).astimezone(timezone.utc)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S")


def _build_exif(existing, values):
    """``existing`` (an Exif or None) plus ``values``, as a new Exif.

    Directory pointers (GPS, Interoperability) are dropped, not copied:
    their values are byte offsets into the OLD block, which would point at
    the wrong data in the new one.
    """
    exif = Image.Exif()
    sub = {}
    if existing is not None:
        for tag, value in existing.items():
            if tag not in _POINTER_TAGS:
                exif[tag] = value
        sub = {
            tag: value
            for tag, value in existing.get_ifd(_EXIF_IFD).items()
            if tag not in _POINTER_TAGS
        }
    for tag, text in values.items():
        if tag in _SUB_TAGS:
            sub[tag] = text
        else:
            exif[tag] = text
    if sub:
        ifd = exif.get_ifd(_EXIF_IFD)
        ifd.update(sub)
        exif[_EXIF_IFD] = ifd
    return exif


def _jpeg_with_exif(data, payload):
    """``data`` (a JPEG) with its Exif APP1 segment replaced by ``payload``.

    Only the marker segments before the image data are touched; the
    compressed image is copied byte for byte, so no pixel changes.
    """
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG file")
    if len(payload) + 2 > 0xFFFF:
        raise ValueError("the EXIF block is too large for a JPEG")
    segment = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    pos, kept = 2, []
    while pos + 4 <= len(data) and data[pos] == 0xFF:
        marker = data[pos + 1]
        if marker == 0xDA or marker == 0xD9:  # start of image data / end
            break
        length = int.from_bytes(data[pos + 2 : pos + 4], "big")
        chunk = data[pos : pos + 2 + length]
        if not (marker == 0xE1 and chunk[4:10] == b"Exif\x00\x00"):
            kept.append((marker, chunk))
        pos += 2 + length
    out = bytearray(b"\xff\xd8")
    inserted = False
    for marker, chunk in kept:
        out += chunk
        if marker == 0xE0 and not inserted:  # the JFIF header stays first
            out += segment
            inserted = True
    if not inserted:
        out[2:2] = segment
    out += data[pos:]
    return bytes(out)


def _tiff_skip_reason(im):
    """Why a TIFF cannot be rewritten without changing a pixel, or None."""
    if getattr(im, "n_frames", 1) != 1:
        return "it is a multi-page TIFF, and rewriting it would keep only the first page"
    bits = im.tag_v2.get(258, (1,))
    if isinstance(bits, int):
        bits = (bits,)
    if any(b != 8 for b in bits):
        return f"it has {max(bits)} bits per channel, and rewriting it could lose bit depth"
    if im.mode not in ("RGB", "RGBA", "L"):
        return f"its pixel layout ({im.mode}) cannot be rewritten without changing it"
    compression = im.info.get("compression") or "raw"
    if compression not in icc._LOSSLESS_TIFF_COMPRESSIONS:
        return f"it uses {compression} compression, and rewriting it would change its pixels"
    return None


def embed_metadata(image_path, record):
    """Write ``record``'s EXIF values into ``image_path``, atomically.

    ``image_path`` must be a file the caller owns (the archive's copy of a
    positive): it is replaced via a temporary file and a rename. A JPEG
    keeps its compressed pixels byte for byte; an 8-bit TIFF with a
    lossless compression is rewritten with the same pixels, resolution,
    compression, ICC profile and descriptive tags. Anything else is left
    untouched and ``skip_reason`` says why. Existing EXIF is kept; only the
    tags in :func:`exif_values` are set.

    Returns ``{"success", "error", "skip_reason", "tags", "left_out"}`` and
    never raises. ``tags`` lists the EXIF tag names written; ``left_out``
    is :func:`exif_values`'s second value.
    """
    result = {"success": False, "error": None, "skip_reason": None, "tags": [], "left_out": {}}
    tmp = Path(image_path).with_name(Path(image_path).name + ".tmp-meta")
    try:
        values, left_out = exif_values(record)
        result["left_out"] = left_out
        if not values:
            result["skip_reason"] = "there is nothing to write into EXIF"
            return result
        with Image.open(image_path) as im:
            fmt = im.format
            if fmt == "JPEG":
                exif = _build_exif(im.getexif(), values)
                payload = exif.tobytes()
                data = _jpeg_with_exif(Path(image_path).read_bytes(), payload)
                tmp.write_bytes(data)
            elif fmt == "TIFF":
                reason = _tiff_skip_reason(im)
                if reason:
                    result["skip_reason"] = f"The positive was not rewritten: {reason}."
                    return result
                existing = Image.Exif()
                source = im.getexif()
                for tag in icc._KEPT_TIFF_TAGS:
                    if tag in source:
                        existing[tag] = source[tag]
                sub = source.get_ifd(_EXIF_IFD)
                if (im.info.get("compression") or "raw") != "raw":
                    # Pillow cannot write the Exif directory (where the
                    # dates live) into a compressed TIFF, and a rewrite
                    # would drop one that is already there.
                    if sub:
                        result["skip_reason"] = (
                            "The positive was not rewritten: it is a compressed TIFF that "
                            "already has an EXIF date block, which a rewrite would lose."
                        )
                        return result
                    values.pop(_TAG_OFFSET_DIGITIZED, None)
                    for tag in (_TAG_DATE_ORIGINAL, _TAG_DATE_DIGITIZED):
                        if values.pop(tag, None) is not None:
                            name = "date_taken" if tag == _TAG_DATE_ORIGINAL else "captured_at"
                            left_out[name] = (
                                "a compressed TIFF cannot take EXIF dates; kept in the XMP sidecar"
                            )
                    if not values:
                        result["skip_reason"] = (
                            "The positive was not rewritten: there is nothing a compressed "
                            "TIFF can hold in EXIF."
                        )
                        return result
                elif sub:
                    ifd = existing.get_ifd(_EXIF_IFD)
                    ifd.update(sub)
                    existing[_EXIF_IFD] = ifd
                exif = _build_exif(existing, values)
                kwargs = {"format": "TIFF", "exif": exif}
                if im.info.get("compression"):
                    kwargs["compression"] = im.info["compression"]
                if im.info.get("dpi"):
                    kwargs["dpi"] = im.info["dpi"]
                if im.info.get("icc_profile"):
                    kwargs["icc_profile"] = im.info["icc_profile"]
                im.save(str(tmp), **kwargs)
            else:
                result["skip_reason"] = (
                    f"The positive is a {fmt or 'non-TIFF/JPEG'} file: metadata is only "
                    "embedded in a TIFF or a JPEG."
                )
                return result
        os.replace(str(tmp), str(image_path))
        result["success"] = True
        result["tags"] = sorted(_TAG_NAMES[tag] for tag in values)
    except Exception as exc:
        result["error"] = str(exc) or repr(exc)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return result


_TAG_NAMES = {
    _TAG_DESCRIPTION: "ImageDescription",
    _TAG_ARTIST: "Artist",
    _TAG_COPYRIGHT: "Copyright",
    _TAG_DATE_ORIGINAL: "DateTimeOriginal",
    _TAG_DATE_DIGITIZED: "DateTimeDigitized",
    _TAG_OFFSET_DIGITIZED: "OffsetTimeDigitized",
}


def read_embedded(image_path):
    """The metadata EXIF holds in ``image_path``, as a dict (read only).

    Keys present only when the file has them: ``description`` (the
    ImageDescription tag), ``photographer`` (Artist), ``copyright``,
    ``date_taken`` (DateTimeOriginal, normalised) and ``scanned_at``
    (DateTimeDigitized, normalised, without a zone: UTC).
    """
    found = {}
    with Image.open(image_path) as im:
        exif = im.getexif()
        sub = exif.get_ifd(_EXIF_IFD)
    for key, source, tag in (
        ("description", exif, _TAG_DESCRIPTION),
        ("photographer", exif, _TAG_ARTIST),
        ("copyright", exif, _TAG_COPYRIGHT),
    ):
        value = source.get(tag)
        if isinstance(value, str) and value.strip():
            found[key] = value.strip()
    for key, tag in (("date_taken", _TAG_DATE_ORIGINAL), ("scanned_at", _TAG_DATE_DIGITIZED)):
        value = sub.get(tag)
        if isinstance(value, str) and value.strip():
            try:
                found[key] = parse_date(value)
            except ValueError:
                pass
    return found


# --- XMP ------------------------------------------------------------------

def _q(prefix, name):
    return f"{{{NS[prefix]}}}{name}"


def xmp_text(record):
    """``record`` as an XMP packet (UTF-8 text).

    ``dc:title``, ``dc:description``, ``dc:creator`` (the photographer),
    ``dc:rights``, ``exif:DateTimeOriginal`` (the date taken),
    ``exif:DateTimeDigitized`` (the scan time), ``tiff:Model`` (the
    camera) and ``aux:Lens`` are standard; the film stock, the roll and
    frame and the notes use the app's own ``lumenosity:`` names.
    """
    fields = record.filled()
    root = ET.Element(_q("x", "xmpmeta"))
    rdf = ET.SubElement(root, _q("rdf", "RDF"))
    desc = ET.SubElement(rdf, _q("rdf", "Description"))
    desc.set(_q("rdf", "about"), "")

    def alt(prefix, name, text):
        node = ET.SubElement(ET.SubElement(desc, _q(prefix, name)), _q("rdf", "Alt"))
        item = ET.SubElement(node, _q("rdf", "li"))
        item.set("{http://www.w3.org/XML/1998/namespace}lang", "x-default")
        item.text = text

    def simple(prefix, name, text):
        ET.SubElement(desc, _q(prefix, name)).text = text

    if "title" in fields:
        alt("dc", "title", fields["title"])
    if "description" in fields:
        alt("dc", "description", fields["description"])
    if "photographer" in fields:
        seq = ET.SubElement(ET.SubElement(desc, _q("dc", "creator")), _q("rdf", "Seq"))
        ET.SubElement(seq, _q("rdf", "li")).text = fields["photographer"]
    if "copyright" in fields:
        alt("dc", "rights", fields["copyright"])
    if "date_taken" in fields:
        simple("exif", "DateTimeOriginal", fields["date_taken"])
    if record.captured_at:
        simple("exif", "DateTimeDigitized", record.captured_at)
    if "camera" in fields:
        simple("tiff", "Model", fields["camera"])
    if "lens" in fields:
        simple("aux", "Lens", fields["lens"])
    for name, tag in (("film_stock", "FilmStock"), ("roll_frame", "RollFrame"), ("notes", "Notes")):
        if name in fields:
            simple("lumenosity", tag, fields[name])
    ET.indent(root)
    body = ET.tostring(root, encoding="unicode")
    return (
        '<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        + body
        + '\n<?xpacket end="w"?>\n'
    )


def write_xmp(record, path):
    """Write ``record`` as an XMP sidecar at ``path`` (``.xmp``), atomically."""
    if not isinstance(record, Record):
        raise ValueError(f"write_xmp needs a Record, got {record!r}")
    target = Path(path)
    if target.suffix.lower() != ".xmp":
        raise ValueError(f"an XMP sidecar path must end in .xmp, got {str(path)!r}")
    tmp = target.with_name(target.name + ".tmp")
    try:
        tmp.write_text(xmp_text(record), encoding="utf-8", newline="\n")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink()
    return target


def read_xmp(path):
    """Read an XMP sidecar into a :class:`Record`. Raises ValueError.

    Understands what :func:`xmp_text` writes. A file over 1 MiB, or with a
    DOCTYPE or entity declaration, is refused.
    """
    raw = Path(path).read_bytes()
    if len(raw) > _XMP_MAX_BYTES:
        raise ValueError(f"{path} is too large to be an XMP sidecar")
    if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
        raise ValueError(f"{path} declares entities, which are not allowed")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"{path} is not valid XMP: {exc}") from None
    desc = root.find(f".//{_q('rdf', 'Description')}")
    if desc is None:
        raise ValueError(f"{path} has no rdf:Description")

    def text(prefix, name):
        node = desc.find(_q(prefix, name))
        return None if node is None else (node.text or None)

    def first_li(prefix, name):
        node = desc.find(f"{_q(prefix, name)}//{_q('rdf', 'li')}")
        return None if node is None else (node.text or None)

    fields = {
        "title": first_li("dc", "title"),
        "description": first_li("dc", "description"),
        "photographer": first_li("dc", "creator"),
        "copyright": first_li("dc", "rights"),
        "date_taken": text("exif", "DateTimeOriginal"),
        "camera": text("tiff", "Model"),
        "lens": text("aux", "Lens"),
        "film_stock": text("lumenosity", "FilmStock"),
        "roll_frame": text("lumenosity", "RollFrame"),
        "notes": text("lumenosity", "Notes"),
    }
    return Record(
        fields={k: v for k, v in fields.items() if v is not None},
        captured_at=text("exif", "DateTimeDigitized"),
    )


# --- the archive ----------------------------------------------------------

def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive_metadata(original_src, original_dest, positive_dest, out_dir, metadata=None):
    """Put a capture's metadata into an export archive. NEVER raises.

    ``metadata`` is a dict of fields (or a :class:`Record`) given at export
    time; without it the record beside ``original_src`` is used. The
    archive gets the record (``<original>.lumenosity.meta.json``), an XMP
    sidecar beside each archived image, and the EXIF values inside the
    archived positive. ``original_dest`` is only ever the target of a NEW
    sidecar file, never opened for writing.

    Returns ``(entry, errors)``. ``entry`` is the manifest's ``metadata``
    block, or None when there is nothing to record (no fields, no scan
    time): then nothing at all is written. ``errors`` lists problems in
    plain language; none of them is fatal to the archive.
    """
    errors = []
    try:
        if metadata is None:
            loaded = load_for(original_src)
            if loaded["status"] == "corrupt":
                return (
                    {
                        "status": "unreadable",
                        "note": (
                            f"The metadata record could not be read ({loaded['message']}); "
                            "it was not archived."
                        ),
                    },
                    [],
                )
            record = loaded["record"]
        elif isinstance(metadata, Record):
            record = metadata
        else:
            loaded = load_for(original_src)
            record = Record(
                fields=metadata,
                captured_at=loaded["record"].captured_at if loaded["status"] == "loaded" else None,
            )
        if record.is_empty():
            return None, []
        out_dir = Path(out_dir)
        entry = {
            "status": "archived",
            "fields": record.filled(),
            "captured_at": record.captured_at,
            "captured_at_note": (
                "recorded when the scan started"
                if record.captured_at
                else "not recorded for this file"
            ),
            "record": None,
            "xmp": [],
            "embedded": None,
        }
        record_dest = meta_path(original_dest)
        save(record, record_dest)
        entry["record"] = {"archived_as": record_dest.name, "sha256": _sha256(record_dest)}
        for dest in (original_dest, positive_dest):
            if dest is None:
                continue
            xmp_dest = dest.with_name(dest.name + ".xmp")
            write_xmp(record, xmp_dest)
            entry["xmp"].append(
                {"for": dest.name, "archived_as": xmp_dest.name, "sha256": _sha256(xmp_dest)}
            )
        if positive_dest is not None:
            embed = embed_metadata(positive_dest, record)
            entry["embedded"] = {
                "archived_as": positive_dest.name,
                "embedded": embed["success"],
                "tags": embed["tags"],
                "left_out": embed["left_out"],
            }
            if embed["skip_reason"]:
                entry["embedded"]["skip_reason"] = embed["skip_reason"]
            if embed["error"]:
                entry["embedded"]["error"] = embed["error"]
                errors.append(f"Metadata embedding failed: {embed['error']}")
            entry["embedded"]["sha256"] = _sha256(positive_dest)
        return entry, errors
    except Exception as exc:
        return None, [f"Metadata could not be archived: {exc}"]
