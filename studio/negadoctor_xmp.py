"""Splice a measured film-base Dmin into a darktable negadoctor XMP (#218).

darktable keeps each history entry's module settings in the entry's
``darktable:params`` attribute: the module's C params struct, written
as lowercase hex (larger structs may instead be ``gz``-prefixed,
zlib-compressed base64). For negadoctor at ``darktable:modversion="2"``
the struct is 76 bytes, little-endian::

    int32   film_stock
    float   Dmin[4]        <- film-base colour; Dmin[3] is unused padding
    float   wb_high[4]
    float   wb_low[4]
    float   D_max, offset, black, gamma, soft_clip, exposure

That layout was confirmed against the installed
``negadoctor_color_base.xmp`` (its Dmin decodes to the trial's measured
0.2105 / 0.2318 / 0.2643) and matches darktable's negadoctor source.

Pure stdlib, no GTK: the Calibration pane calls ``save_measured_preset``.
Bad input raises ``ValueError``; file errors surface as ``OSError``.
The template is only read, never written.
"""

import math
import os
import re
import struct
import tempfile
from pathlib import Path

NEGADOCTOR_MODVERSION = "2"

# film_stock, Dmin[4], wb_high[4], wb_low[4], then six scalars.
_PARAMS_FORMAT = "<i18f"
PARAMS_SIZE = struct.calcsize(_PARAMS_FORMAT)  # 76
_DMIN_OFFSET = 4  # bytes: Dmin follows the leading int32

_LI_TAG_RE = re.compile(r"<rdf:li\b[^>]*>")


def _attr_re(name):
    return re.compile(r'\bdarktable:%s="([^"]*)"' % re.escape(name))


_OPERATION_RE = _attr_re("operation")
_MODVERSION_RE = _attr_re("modversion")
_PARAMS_RE = _attr_re("params")


def _f32(value):
    """Round a Python float to the float32 darktable stores."""
    return struct.unpack("<f", struct.pack("<f", value))[0]


def decode_params(value):
    """Decode a hex ``darktable:params`` value to bytes.

    The ``gz`` (compressed base64) form is refused rather than guessed
    at; negadoctor's 76-byte struct is written as plain hex.
    """
    if value.startswith("gz"):
        raise ValueError(
            "compressed darktable:params are not supported for negadoctor"
        )
    try:
        return bytes.fromhex(value)
    except ValueError:
        raise ValueError("darktable:params is not valid hex") from None


def encode_params(data):
    """Encode params bytes the way darktable writes them (lowercase hex)."""
    return bytes(data).hex()


def _negadoctor_tags(text):
    """Return the ``<rdf:li ...>`` tag matches for negadoctor entries."""
    tags = []
    for match in _LI_TAG_RE.finditer(text):
        op = _OPERATION_RE.search(match.group(0))
        if op and op.group(1) == "negadoctor":
            tags.append(match)
    if not tags:
        raise ValueError("the template has no negadoctor entry")
    return tags


def _entry_params(tag):
    """Return (params attribute match, decoded bytes) for one entry tag."""
    version = _MODVERSION_RE.search(tag)
    if version is None or version.group(1) != NEGADOCTOR_MODVERSION:
        found = version.group(1) if version else "none"
        raise ValueError(
            f"unsupported negadoctor version {found} "
            f"(expected {NEGADOCTOR_MODVERSION})"
        )
    params = _PARAMS_RE.search(tag)
    if params is None:
        raise ValueError("the negadoctor entry has no darktable:params")
    data = decode_params(params.group(1))
    if len(data) != PARAMS_SIZE:
        raise ValueError(
            f"negadoctor params are {len(data)} bytes, expected {PARAMS_SIZE}"
        )
    return params, data


def read_dmin(text):
    """Return the (R, G, B) Dmin of every negadoctor entry in ``text``."""
    result = []
    for match in _negadoctor_tags(text):
        _, data = _entry_params(match.group(0))
        values = struct.unpack(_PARAMS_FORMAT, data)
        result.append(tuple(values[1:4]))
    return result


def _validate_dmin(dmin):
    try:
        values = tuple(float(v) for v in dmin)
    except (TypeError, ValueError):
        raise ValueError("Dmin must be three numbers") from None
    if len(values) != 3:
        raise ValueError("Dmin must be three numbers (R, G, B)")
    for v in values:
        if not math.isfinite(v) or _f32(v) <= 0.0:
            raise ValueError(f"Dmin values must be positive, got {v!r}")
    return values


def set_dmin(text, dmin):
    """Return ``text`` with every negadoctor entry's Dmin set to ``dmin``.

    Only the three Dmin floats change; every other byte of the params
    (and of the XMP) is kept. Raises ``ValueError`` if there is no
    negadoctor entry or its params are not in the known layout.
    """
    values = _validate_dmin(dmin)
    packed_dmin = struct.pack("<3f", *values)
    # Validate every entry before changing any, then splice back to front
    # so earlier offsets stay valid.
    edits = []
    for match in _negadoctor_tags(text):
        params, data = _entry_params(match.group(0))
        new_data = (
            data[:_DMIN_OFFSET]
            + packed_dmin
            + data[_DMIN_OFFSET + len(packed_dmin):]
        )
        start = match.start() + params.start(1)
        end = match.start() + params.end(1)
        edits.append((start, end, encode_params(new_data)))
    for start, end, value in reversed(edits):
        text = text[:start] + value + text[end:]
    return text


def save_measured_preset(template_path, output_path, dmin):
    """Write a copy of the template whose negadoctor Dmin is ``dmin``.

    The file is written atomically and read back before it is put in
    place: unless every negadoctor entry in the written file decodes to
    the measured values (as float32), nothing is left at
    ``output_path`` and ``ValueError`` is raised. Returns the stored
    (R, G, B) values.
    """
    template_path = Path(template_path)
    output_path = Path(output_path)
    if output_path.resolve() == template_path.resolve():
        raise ValueError("refusing to write over the template")

    text = template_path.read_bytes().decode("utf-8")
    new_text = set_dmin(text, dmin)
    expected = tuple(_f32(v) for v in _validate_dmin(dmin))

    fd, tmp = tempfile.mkstemp(
        dir=str(output_path.parent), prefix=".negadoctor_", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(new_text.encode("utf-8"))
        # mkstemp makes the file 0600; give the preset the template's mode.
        os.chmod(tmp, template_path.stat().st_mode & 0o777)
        stored = read_dmin(Path(tmp).read_bytes().decode("utf-8"))
        if any(entry != expected for entry in stored):
            raise ValueError("the saved preset does not hold the measured Dmin")
        os.replace(tmp, output_path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return stored[-1]
