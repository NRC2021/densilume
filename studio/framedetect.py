"""Multi-frame strip auto-detection (GitHub issues #5 and #53).

Pure stdlib + PIL — no GTK, no numpy — so the module stays
headless-testable exactly like ``studio/icc.py`` and
``studio/settings.py``.

``detect_frames`` finds the INDIVIDUAL PHOTOS inside one or more film
strips on a full-platen scan (detection v2, issue #53 — it replaces
v1's whole-strip boxes):

1. The scan is converted to grayscale and downsampled to about
   ``ANALYSIS_WIDTH`` pixels wide, so the per-line statistics below
   run on a small thumbnail regardless of the scan size.
2. For BOTH candidate axes, every 1-pixel line across the scan is
   summarised (mean + population stddev via ``ImageStat.Stat``).
   Real photo content is texturally busy, so its lines have a high
   stddev; unexposed film, inter-frame gaps and the platen margin are
   "flat" — a stddev far below the axis average.
3. STRIP BANDS are found on both axes: runs of content separated by
   flat runs at least ``min_gap`` long. The axis with FEWER bands is
   the band axis (strips are fewer than photos; ties go to vertical);
   its bands are the strips. ``strips`` reports how many were found
   and ``axis`` reports the strips' long axis ("vertical" = strips
   run up-down, photos stacked).
4. Each band is analysed along the OTHER axis (restricted to the
   band) with the same flat/gap pass, giving the PHOTO regions; a
   box is band x region.
5. Filters: boxes with either side below the frame floor are dropped
   (a minimum physical size — this kills degenerate slivers such as
   the 0.0x2.2 mm box on the owner's 2026-11-29 scan); bands whose
   mean line stddev is below ``0.15 x`` the axis mean are
   blank/unexposed film and contribute zero photos ("one of them's
   not even there"); results are capped at ``max_frames`` keeping the
   largest boxes, restored to reading order.

Gaps and minimum sizes are computed in millimetres when the caller
supplies ``dpi`` (the honest way), otherwise as ratios of the scan
size. ``sensitivity`` (0..100) moves the flat threshold and the
gap/frame floors together (this unparks backlog item OFR-002);
explicit legacy option keys override the mapped values.

``extract_frame`` crops one detected box out of the ORIGINAL scan
and writes it as a TIFF. The source file is only ever read — the
project rule that original scans are never modified holds by
construction.

Issues: https://github.com/NRC2021/pickle-negatives/issues/5
        https://github.com/NRC2021/pickle-negatives/issues/53

Run from the repo root:

    python3 -m unittest tests.test_framedetect -v
"""

import os

from PIL import Image, ImageStat

#: Hard cap on detected frames (one 36-exposure roll, worst case).
MAX_FRAMES = 36

#: Thumbnail width for the per-line statistics pass.
ANALYSIS_WIDTH = 1000

#: Detected boxes are expanded by this fraction of the box size on
#: each side, clamped to the image bounds.
BOX_MARGIN_RATIO = 0.02

#: Default detection sensitivity (0..100); 50 maps to the classic
#: flat threshold with much tighter gap/frame floors than v1.
DEFAULT_SENSITIVITY = 50

#: Minimum inter-frame gap in millimetres (used with ``dpi``).
DEFAULT_MIN_GAP_MM = 0.8

#: Minimum photo size in millimetres (used with ``dpi``).
DEFAULT_MIN_FRAME_MM = 10.0

#: A band is blank/unexposed film when its mean line stddev is below
#: this fraction of the axis's global mean line stddev.
BLANK_BAND_RATIO = 0.15

#: sensitivity -> (flat_threshold, min_gap_ratio, min_frame_ratio),
#: piecewise-linearly interpolated between the anchor rows.
SENSITIVITY_TABLE = (
    (0.0, 0.50, 0.030, 0.120),
    (50.0, 0.35, 0.004, 0.040),
    (100.0, 0.22, 0.0015, 0.020),
)

#: Honest note returned when the scan shows no inter-frame gaps.
NO_GAPS_NOTE = "no inter-frame gaps found"

#: Honest note returned when candidates existed but every box was
#: below the minimum frame size (slivers, fragments).
TOO_SMALL_NOTE = "detected regions were below the minimum frame size"

#: Honest note returned when the only detected bands were blank or
#: unexposed film.
BLANK_NOTE = "detected strips were blank or unexposed"

#: Honest note for the best-effort box kept when the caller raises
#: the frame floor above every candidate (v1's documented behavior).
BEST_EFFORT_NOTE = (
    "best-effort frame: every candidate was below the raised minimum size"
)


def detect_frames(image_path, options=None):
    """Detect individual photo frames in one or more strip scans.

    Never raises: any failure returns ``{"frames": [], "error": str,
    "width": None, "height": None, "axis": None, "count": 0,
    "note": None, "strips": 0}``.

    Returns a dict with:

    - ``frames``: list of ``{"x0", "y0", "x1", "y1"}`` boxes in
      ORIGINAL image pixels, x1/y1 exclusive, each with a small
      margin, in reading order. One box per PHOTO (not per strip).
    - ``axis``: the strips' long axis — ``"vertical"`` (strips run
      up-down, photos stacked) or ``"horizontal"`` (strips run
      left-right, photos side by side).
    - ``strips``: number of strip bands found on the chosen
      orientation.
    - ``width``/``height``: the original scan dimensions.
    - ``count``: number of frames (always ``len(frames)``).
    - ``error``: ``None`` on success, a description on failure.
    - ``note``: optional human-readable hint (e.g. when the scan has
      no inter-frame gaps).

    Options (all optional):

    - ``sensitivity``: int 0..100 (default 50) — detection
      aggressiveness; maps to the flat threshold and the gap/frame
      floors.
    - ``dpi``: ``(xdpi, ydpi)`` floats — when given, gaps and minimum
      sizes are computed in millimetres.
    - ``min_gap_mm`` (default 0.8), ``min_frame_mm`` (default 10.0) —
      physical floors, used when ``dpi`` is given.
    - Legacy keys honored (they override the sensitivity mapping):
      ``min_gap_ratio``, ``min_frame_ratio``, ``flat_threshold``,
      ``max_frames`` (default 36, hard-capped at ``MAX_FRAMES``).
    """
    try:
        with Image.open(image_path) as im:
            width, height = im.size
            gray = im.convert("L")
    except Exception as e:
        return _error_result(str(e))

    try:
        return _detect(gray, width, height, dict(options or {}))
    except Exception as e:
        # Belt and braces: the algorithm above is pure arithmetic,
        # but a never-raises contract must hold even on odd inputs.
        return _error_result(str(e))


def extract_frame(image_path, box, output_path):
    """Crop one frame box out of the original scan into a TIFF.

    The source file is opened read-only and never written to (the
    project's "originals are sacred" rule). Parent directories of
    ``output_path`` are created as needed.

    Never raises. Returns ``{"success": bool, "error": None|str,
    "path": str|None}``.
    """
    try:
        with Image.open(image_path) as im:
            im.load()
            width, height = im.size
            x0 = max(0, min(int(box["x0"]), width))
            y0 = max(0, min(int(box["y0"]), height))
            x1 = max(0, min(int(box["x1"]), width))
            y1 = max(0, min(int(box["y1"]), height))
            if x1 <= x0 or y1 <= y0:
                raise ValueError("degenerate crop box")
            crop = im.crop((x0, y0, x1, y1))
            parent = os.path.dirname(os.path.abspath(output_path))
            if parent:
                os.makedirs(parent, exist_ok=True)
            crop.save(output_path, format="TIFF")
        return {"success": True, "error": None, "path": str(output_path)}
    except Exception as e:
        return {"success": False, "error": str(e), "path": None}


# --- internals ---------------------------------------------------------


def _error_result(message):
    """The never-raises failure shape (count == len(frames) holds)."""
    return {
        "frames": [],
        "axis": None,
        "width": None,
        "height": None,
        "count": 0,
        "error": message,
        "note": None,
        "strips": 0,
    }


def _sensitivity_params(sensitivity):
    """Map sensitivity 0..100 to (flat, gap_ratio, frame_ratio).

    Piecewise-linear interpolation through ``SENSITIVITY_TABLE``.
    """
    s = max(0.0, min(100.0, float(sensitivity)))
    if s <= 50.0:
        low, high, t = SENSITIVITY_TABLE[0], SENSITIVITY_TABLE[1], s / 50.0
    else:
        low, high, t = SENSITIVITY_TABLE[1], SENSITIVITY_TABLE[2], (s - 50.0) / 50.0
    return tuple(low[i] + (high[i] - low[i]) * t for i in (1, 2, 3))


def _parse_dpi(value):
    """Validate the ``dpi`` option; None when absent.

    Raises ValueError on a malformed pair (surfaced through the
    never-raises error dict by ``detect_frames``).
    """
    if value is None:
        return None
    try:
        xdpi, ydpi = (float(v) for v in value)
    except Exception as e:
        raise ValueError(f"invalid dpi option: {value!r}") from e
    if not (xdpi > 0 and ydpi > 0):
        raise ValueError(f"invalid dpi option: {value!r}")
    return (xdpi, ydpi)


def _detect(gray, width, height, options):
    """Two-level strip -> photo detection on a grayscale image."""
    sensitivity = options.get("sensitivity", DEFAULT_SENSITIVITY)
    sensitivity = DEFAULT_SENSITIVITY if sensitivity is None else float(sensitivity)
    flat_default, gap_default, frame_default = _sensitivity_params(sensitivity)

    flat_threshold = float(options.get("flat_threshold", flat_default))
    min_gap_ratio = float(options.get("min_gap_ratio", gap_default))
    min_frame_ratio = float(options.get("min_frame_ratio", frame_default))
    max_frames = max(1, min(int(options.get("max_frames", MAX_FRAMES)), MAX_FRAMES))

    dpi = _parse_dpi(options.get("dpi"))
    min_gap_mm = float(options.get("min_gap_mm", DEFAULT_MIN_GAP_MM))
    min_frame_mm = float(options.get("min_frame_mm", DEFAULT_MIN_FRAME_MM))

    thumb, scale = _thumbnail(gray, width, height)
    thumb_w, thumb_h = thumb.size

    # Floors per axis. Millimetres win when dpi is known ("the honest
    # way"); otherwise the (sensitivity-mapped or legacy) ratios.
    if dpi is not None:
        gap_x = max(1, round(min_gap_mm * dpi[0] / 25.4 * scale))
        gap_y = max(1, round(min_gap_mm * dpi[1] / 25.4 * scale))
        frame_x = max(1, round(min_frame_mm * dpi[0] / 25.4 * scale))
        frame_y = max(1, round(min_frame_mm * dpi[1] / 25.4 * scale))
        frame_x_px = min_frame_mm * dpi[0] / 25.4
        frame_y_px = min_frame_mm * dpi[1] / 25.4
        # v1's documented best-effort rescue applies to an over-large
        # *caller-raised* floor only (its code comment names
        # min_frame_ratio); the mm floors stay strict.
        floor_raised = (
            "min_frame_mm" in options and min_frame_mm > DEFAULT_MIN_FRAME_MM
        )
    else:
        gap_x = max(1, round(min_gap_ratio * thumb_w))
        gap_y = max(1, round(min_gap_ratio * thumb_h))
        frame_x = max(1, round(min_frame_ratio * thumb_w))
        frame_y = max(1, round(min_frame_ratio * thumb_h))
        frame_x_px = min_frame_ratio * width
        frame_y_px = min_frame_ratio * height
        floor_raised = "min_frame_ratio" in options and min_frame_ratio > frame_default

    stds_x = _line_stds(thumb, "horizontal")
    stds_y = _line_stds(thumb, "vertical")
    global_x = sum(stds_x) / len(stds_x) if stds_x else 0.0
    global_y = sum(stds_y) / len(stds_y) if stds_y else 0.0

    bands_x = _bands(stds_x, flat_threshold, gap_x)
    bands_y = _bands(stds_y, flat_threshold, gap_y)

    # The axis with fewer bands carries the strips (strips are fewer
    # than photos); ties go to vertical. ``axis`` reports the strips'
    # long axis = the other one.
    if len(bands_x) < len(bands_y):
        band_axis = "horizontal"
        band_stds, band_global, bands = stds_x, global_x, bands_x
        split_axis, split_gap, split_frame = "vertical", gap_y, frame_y
        axis = "vertical"
    else:
        band_axis = "vertical"
        band_stds, band_global, bands = stds_y, global_y, bands_y
        split_axis, split_gap, split_frame = "horizontal", gap_x, frame_x
        axis = "horizontal"

    candidates = []  # (box_thumb, is_blank)
    blank_dropped = False
    for start, end in bands:
        band_mean = (
            sum(band_stds[start:end]) / (end - start) if end > start else 0.0
        )
        is_blank = band_mean < BLANK_BAND_RATIO * band_global
        if band_axis == "horizontal":
            sub = thumb.crop((start, 0, end, thumb_h))
        else:
            sub = thumb.crop((0, start, thumb_w, end))
        for reg0, reg1 in _regions(sub, split_axis, flat_threshold, split_gap, split_frame):
            if band_axis == "horizontal":
                box = (start, reg0, end, reg1)
            else:
                box = (reg0, start, reg1, end)
            candidates.append((box, is_blank))

    kept = []
    small_dropped = False
    dropped = []  # non-blank boxes rejected by the frame floor
    for box, is_blank in candidates:
        if is_blank:
            blank_dropped = True
            continue
        x0, y0, x1, y1 = box
        if (x1 - x0) / scale < frame_x_px or (y1 - y0) / scale < frame_y_px:
            small_dropped = True
            dropped.append(box)
            continue
        kept.append(box)

    note = None
    if not kept:
        if dropped and floor_raised:
            # v1's documented behavior: an over-large caller-raised
            # min_frame_ratio must still yield an honest, selectable
            # best-effort frame instead of a false "no gaps".
            kept = [max(dropped, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]))]
            note = BEST_EFFORT_NOTE
        elif small_dropped:
            note = TOO_SMALL_NOTE
        elif blank_dropped:
            note = BLANK_NOTE
        else:
            note = NO_GAPS_NOTE

    if len(kept) > max_frames:
        # Keep the largest candidates by area, then restore reading
        # order for stable numbering.
        kept = sorted(
            kept, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True
        )[:max_frames]
    kept.sort(key=lambda b: (b[1], b[0]))

    frames = [_box(raw, scale, width, height) for raw in kept]
    return {
        "frames": frames,
        "axis": axis,
        "width": width,
        "height": height,
        "count": len(frames),
        "error": None,
        "note": note,
        "strips": len(bands),
    }


def _thumbnail(gray, width, height):
    """Downsample to ~ANALYSIS_WIDTH pixels wide; return (thumb, scale).

    ``scale`` maps thumbnail coordinates back to original pixels:
    original = thumbnail / scale. Narrow scans (width <=
    ANALYSIS_WIDTH) are analysed at full width.
    """
    if width <= ANALYSIS_WIDTH:
        return gray, 1.0
    scale = ANALYSIS_WIDTH / width
    thumb_w = ANALYSIS_WIDTH
    thumb_h = max(1, round(height * scale))
    return gray.resize((thumb_w, thumb_h), Image.LANCZOS), scale


def _line_stds(thumb, axis):
    """Per-line population stddev along one axis (v1's per-line pass).

    ``axis`` is ``"horizontal"`` (lines are 1-px-wide columns) or
    ``"vertical"`` (lines are 1-px-high rows).
    """
    thumb_w, thumb_h = thumb.size
    length = thumb_w if axis == "horizontal" else thumb_h
    stds = []
    for i in range(length):
        if axis == "horizontal":
            line = thumb.crop((i, 0, i + 1, thumb_h))
        else:
            line = thumb.crop((0, i, thumb_w, i + 1))
        stds.append(ImageStat.Stat(line).stddev[0])
    return stds


def _flat_runs(flat, min_gap):
    """Runs of consecutive flat lines at least min_gap long."""
    runs = []
    length = len(flat)
    i = 0
    while i < length:
        if flat[i]:
            j = i
            while j < length and flat[j]:
                j += 1
            if j - i >= min_gap:
                runs.append((i, j))
            i = j
        else:
            i += 1
    return runs


def _bands(stds, flat_threshold, min_gap):
    """Content bands: runs of non-flat lines split at qualifying gaps.

    Bands are the intervals between flat runs >= ``min_gap``; short
    flat runs stay inside a band. A band must contain at least one
    positively busy line (guards the degenerate all-zero axis, where
    the flat threshold collapses to zero and no line is "flat").
    """
    length = len(stds)
    if length < 2:
        return []
    global_std = sum(stds) / length
    threshold = flat_threshold * global_std
    flat = [s < threshold for s in stds]

    bands = []
    prev_end = 0
    for start, end in _flat_runs(flat, min_gap):
        if start > prev_end:
            bands.append((prev_end, start))
        prev_end = end
    if prev_end < length:
        bands.append((prev_end, length))

    return [
        (start, end)
        for start, end in bands
        if any((not flat[i]) and stds[i] > 0 for i in range(start, end))
    ]


def _regions(thumb, axis, flat_threshold, min_gap, min_frame):
    """The flat/gap analysis (v1) on one axis: photo regions.

    ``axis`` is the axis being split; the analysis is restricted to
    ``thumb`` (a band's cross extent). Regions are the runs between
    flat runs >= ``min_gap``, floor-filtered at ``min_frame``, with
    v1's best-effort largest region when the floor rejects all of
    them while gaps clearly exist.
    """
    stds = _line_stds(thumb, axis)
    length = len(stds)
    if length < 2:
        return []

    global_std = sum(stds) / length
    threshold = flat_threshold * global_std
    flat = [s < threshold for s in stds]

    gaps = _flat_runs(flat, min_gap)
    if not gaps:
        return []

    # Regions between gaps — including the strips bounded by an image
    # edge on one side — are the photo candidates.
    regions = []
    prev_end = 0
    for start, end in gaps:
        if start > prev_end:
            regions.append((prev_end, start))
        prev_end = end
    if prev_end < length:
        regions.append((prev_end, length))

    if not regions:
        # Gaps cover the whole axis: nothing frame-like here.
        return []

    kept = [r for r in regions if r[1] - r[0] >= min_frame]
    if not kept:
        # Gaps exist, so the axis clearly carries frames, but every
        # region is smaller than the (caller-raised) frame floor.
        # Report the single largest region rather than nothing; the
        # caller-facing frame floor filters it again afterwards.
        kept = [max(regions, key=lambda r: r[1] - r[0])]
    return kept


def _box(raw, scale, width, height):
    """Map a thumbnail box to an original-pixel box with margin.

    x1/y1 are exclusive; the 2%-of-box margin keeps edge detail
    inside the crop and is clamped to the image bounds.
    """
    x0, y0, x1, y1 = (raw[0] / scale, raw[1] / scale, raw[2] / scale, raw[3] / scale)
    margin_x = (x1 - x0) * BOX_MARGIN_RATIO
    margin_y = (y1 - y0) * BOX_MARGIN_RATIO

    x0 = max(0, int(round(x0 - margin_x)))
    y0 = max(0, int(round(y0 - margin_y)))
    x1 = min(width, int(round(x1 + margin_x)))
    y1 = min(height, int(round(y1 + margin_y)))

    # Degenerate guards (unreachable for real regions, but a box must
    # always contain at least one pixel).
    if x1 <= x0:
        x1 = min(width, x0 + 1)
    if y1 <= y0:
        y1 = min(height, y0 + 1)
    return {"x0": int(x0), "y0": int(y0), "x1": int(x1), "y1": int(y1)}
