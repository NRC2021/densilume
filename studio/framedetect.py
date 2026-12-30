"""Multi-frame strip auto-detection (GitHub issues #5, #53 and #63).

Pure stdlib + PIL — no GTK, no numpy — so the module stays
headless-testable exactly like ``studio/icc.py`` and
``studio/settings.py``.

``detect_frames`` finds the INDIVIDUAL PHOTOS inside one or more
film strips on a full-platen scan (detection v3, issue #63 — it fixes
the v2 failure the owner hit on 2026-11-30: one garbage box on the
empty holder slot and one giant box spanning a whole 4-photo strip):

1. The scan is converted to grayscale and downsampled to about
   ``ANALYSIS_WIDTH`` pixels wide, so the per-line statistics below
   run on a small thumbnail regardless of the scan size.
2. Every 1-pixel line across the scan is summarised with
   EXTREME-TRIMMED moments (``_line_stats``): the darkest and
   lightest ``LINE_TRIM`` of each line's value histogram are dropped
   before the mean/stddev are computed. Dust, scratches and the film
   edge markings ("KODAK SAFETY FILM", frame numbers) are extreme
   pixels; trimming them stops them from hiding the inter-frame gaps
   (v2's failure mode — textured margins made every line look busy).
3. STRIP BANDS are found on both axes: runs of content separated by
   flat runs at least ``min_gap`` long. Photo splitting then runs on
   BOTH band orientations and the orientation whose result carries
   more frame-sized boxes wins (``_detect_axis`` per orientation,
   scored in ``_detect``). The black holder-mask rails crossing every
   row of a TPU scan can therefore no longer force the wrong
   orientation (v2's other failure mode).
4. Each band is analysed along the other axis — restricted to the
   band and with its side margins trimmed (``BAND_MARGIN_TRIM``) —
   and split into PHOTO extents by ``_photos_in_band``, which
   classifies every line by tone and flatness: out-of-film (holder
   mask, bare platen), light-flat (film base, flat canvas) and
   content. Only light-flat/out-of-film runs split photos — uniform
   dark matte/torso rows are photo interior and never split — and
   each light-flat part lands on the photo BELOW (it is inter-frame
   base or that photo's canvas), so a photo's flat canvas is never
   clipped into its neighbour (v2's region-between-gaps design did
   exactly that) and cut-adjacent frames split at the canvas change.
   Blank (near-flat) photos and blank bands contribute zero photos
   ("one of them's not even there").
5. Filters: boxes with either side below the frame floor are dropped
   (a minimum physical size — this kills degenerate slivers such as
   the 0.0x2.2 mm box on the owner's 2026-11-29 scan); results are
   capped at ``max_frames`` keeping the largest boxes, restored to
   reading order.

Gaps and minimum sizes are computed in millimetres when the caller
supplies ``dpi`` (the honest way), otherwise as ratios of the scan
size. ``sensitivity`` (0..100) moves the flat threshold and the
gap/frame floors together (this unparks backlog item OFR-002);
explicit legacy option keys override the mapped values.

Known limitation (documented, not hidden): when two adjacent photos
both have flat light tops and are separated only by base, the merged
flat run cannot reveal the boundary from tone alone; the run lands on
the photo below (which keeps its canvas) and the photo above keeps
its content. Fine-tuning boxes in the preview window covers the rest.

``extract_frame`` crops one detected box out of the ORIGINAL scan
and writes it as a TIFF. The source file is only ever read — the
project rule that original scans are never modified holds by
construction. ``claim_frame_path`` picks that TIFF's name: the frame's
own number (``frame_03.tif`` for Frame 3), and a new name
(``frame_03-2.tif``, …) when an earlier crop or its results are there,
so a frame is never written over another (issue #214).

``mm_box_to_px`` maps a millimetre box to pixel coordinates inside one
capture (``px = mm * dpi / 25.4``, offset by the capture origin) — the
pure geometry helper behind "scan once, split into exposures"
(issue #107): ONE capture over the union of the ticked exposures, then
an ``extract_frame`` crop per exposure.

Issues: https://github.com/NRC2021/densilume/issues/5
        https://github.com/NRC2021/densilume/issues/53
        https://github.com/NRC2021/densilume/issues/63
        https://github.com/NRC2021/densilume/issues/107
        https://github.com/NRC2021/densilume/issues/214

Run from the repo root:

    python3 -m unittest tests.test_framedetect -v
"""

import os

from PIL import Image

from .depth import narrow_to_8bit, recorded_dpi

#: Hard cap on detected frames (one 36-exposure roll, worst case).
MAX_FRAMES = 36

#: Thumbnail width for the per-line statistics pass.
ANALYSIS_WIDTH = 1000

#: Detected boxes are expanded by this fraction of the box size on
#: each side, clamped to the image bounds.
BOX_MARGIN_RATIO = 0.02

#: Fraction of each line's value histogram dropped at BOTH tails
#: before its moments are computed (detection v3).
LINE_TRIM = 0.10

#: Fraction of a band's cross extent trimmed from each side before
#: the photo-splitting statistics run (detection v3). Film edge
#: markings live at the strip's edges and would otherwise texture
#: every line and hide the inter-frame gaps.
BAND_MARGIN_TRIM = 0.15

#: Default detection sensitivity (0..100); 50 maps to the classic
#: flat threshold with much tighter gap/frame floors than v1.
DEFAULT_SENSITIVITY = 50

#: Minimum inter-frame gap in millimetres (used with ``dpi``).
DEFAULT_MIN_GAP_MM = 0.8

#: Minimum photo size in millimetres (used with ``dpi``).
DEFAULT_MIN_FRAME_MM = 10.0

#: Maximum merged photo span in millimetres (used with ``dpi``): a
#: sub-frame fragment may join a neighbour only while the combined
#: span still fits one frame (35 mm frames are 36 mm long).
DEFAULT_MAX_FRAME_MM = 45.0

#: A band or photo region is blank/unexposed film when its mean line
#: stddev is below this fraction of the axis's global mean line stddev.
#: (Tuned for the extreme-trimmed line statistics: trimming compresses
#: dense photo noise more than sparse blank noise, so the ratio runs a
#: little higher than v2's 0.15 on the same scans. Real photos sit far
#: above it — the owner's strip measures 4.4x.)
BLANK_BAND_RATIO = 0.20

#: A box whose split-axis span exceeds this factor of the maximum
#: frame size is a strip-sized region (a whole unsplit strip, holder
#: printing) rather than one photo.
OVERSIZE_FACTOR = 1.5

#: A line whose trimmed mean sits at or below this (or at or above
#: ``OUT_LIGHT_MEAN``) is not film at all: holder mask, bare platen,
#: a light-bleed line at the scan edge. Out-of-film lines neither
#: split photos nor belong to one.
OUT_DARK_MEAN = 20.0
OUT_LIGHT_MEAN = 248.0

#: A light-flat run at most this many gap floors long, sandwiched
#: between two photos, is pure inter-frame base and splits at its
#: middle (each photo keeps its half). Longer runs are photo canvas
#: and land on the photo below.
GAP_SPLIT_FACTOR = 3.0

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

#: Honest note returned when every candidate was strip-sized (a whole
#: unsplit strip or holder printing) rather than one frame.
TOO_LARGE_NOTE = "detected regions exceeded the maximum frame size"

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
    - ``max_frame_mm`` (default 45.0) — merged-photo span cap, used
      when ``dpi`` is given (see ``_photos_in_band``).
    - Legacy keys honored (they override the sensitivity mapping):
      ``min_gap_ratio``, ``min_frame_ratio``, ``flat_threshold``,
      ``max_frames`` (default 36, hard-capped at ``MAX_FRAMES``).
    """
    try:
        with Image.open(image_path) as im:
            width, height = im.size
            # 16-bit grey is scaled to 8-bit, never clipped (#196).
            gray = narrow_to_8bit(im).convert("L")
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

    Issue #334: the crop records the dpi the scan file records
    (:func:`studio.depth.recorded_dpi`, the reader #283 uses), so the
    crop's adjusted file and its 16/48/64-bit outputs carry it on. A
    scan that records no resolution gives a crop that records none —
    no dpi is invented. Only the tags change, never the pixels.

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
            dpi = recorded_dpi(image_path)
            extra = {"dpi": dpi} if dpi else {}
            crop.save(output_path, format="TIFF", **extra)
        return {"success": True, "error": None, "path": str(output_path)}
    except Exception as e:
        return {"success": False, "error": str(e), "path": None}


def claim_frame_path(frames_dir, number):
    """Claim a new, empty TIFF name for frame ``number``; return its path.

    Issue #214: the name carries the frame's OWN number, never its
    position among the ticked frames — ``frame_03.tif`` for Frame 3.
    When that name is taken, the next free copy is used:
    ``frame_03-2.tif``, ``frame_03-3.tif``, … A name is taken when the
    ``.tif`` exists or when its ``<stem>_converted`` results folder
    does (``os.path.lexists``: a dangling symlink counts too), so an
    earlier frame's crop and its conversions are never written over.

    The free name is claimed with an exclusive create (``open(path,
    "xb")``), so two runs never share it; the claimed file is empty
    and ``extract_frame`` writes the crop into it. A caller whose
    extraction fails should remove it.

    ``frames_dir`` must already exist. Raises ``ValueError`` when
    ``frames_dir`` is not a non-empty path or ``number`` is not an int
    >= 1. An ``OSError`` other than a taken name (missing folder, no
    permission) propagates.
    """
    try:
        folder = os.fspath(frames_dir)
    except TypeError:
        folder = None
    if not isinstance(folder, str) or not folder:
        raise ValueError(f"frames_dir must be a folder path, got {frames_dir!r}")
    if isinstance(number, bool) or not isinstance(number, int) or number < 1:
        raise ValueError(f"frame number must be an int >= 1, got {number!r}")

    base = f"frame_{number:02d}"
    copy = 1
    while True:
        stem = base if copy == 1 else f"{base}-{copy}"
        copy += 1
        path = os.path.join(folder, f"{stem}.tif")
        if os.path.lexists(path) or os.path.lexists(
            os.path.join(folder, f"{stem}_converted")
        ):
            continue
        try:
            with open(path, "xb"):
                pass
        except FileExistsError:
            continue  # created since the check: take the next copy
        return path


def mm_box_to_px(mm_box, origin_mm, dpi):
    """Map an mm box to pixel coordinates inside one capture (#107).

    ``mm_box`` is ``(left, top, width, height)`` in millimetres — the
    exact shape ``acquire.scan_frame`` takes as ``area_mm``, so the
    mapping matches the capture geometry the scanner was asked for.
    ``origin_mm`` is ``(left, top)`` in millimetres: where the
    capture's pixel (0, 0) sits on the platen (the capture's own scan
    area origin). ``dpi`` is the capture resolution:

        px = mm * dpi / 25.4

    The right/bottom edges come from ``left + width`` /
    ``top + height``; every value is offset by the origin and rounded
    to the nearest pixel. Returns ``(x0, y0, x1, y1)`` as ints, ready
    for ``extract_frame``'s pixel box. No clipping happens here — the
    caller clips to the capture's image bounds.

    Raises ``ValueError`` on bad parameters: non-numeric mm or dpi
    values, a malformed box or origin, ``dpi`` non-numeric or
    <= 0, or an inverted/degenerate box (non-positive extent).
    """
    try:
        left, top, width, height = mm_box
    except (TypeError, ValueError):
        raise ValueError(
            f"mm_box must be a 4-tuple (left, top, width, height) in mm, "
            f"got {mm_box!r}"
        )
    try:
        origin_left, origin_top = origin_mm
    except (TypeError, ValueError):
        raise ValueError(
            f"origin_mm must be a (left, top) pair in mm, got {origin_mm!r}"
        )
    for value in (left, top, width, height, origin_left, origin_top):
        if not isinstance(value, (int, float)):
            raise ValueError(f"mm values must be numeric, got {value!r}")
    if not isinstance(dpi, (int, float)):
        raise ValueError(f"dpi must be numeric, got {dpi!r}")
    if dpi <= 0:
        raise ValueError(f"dpi must be positive, got {dpi!r}")
    if width <= 0 or height <= 0:
        raise ValueError(
            f"mm_box is inverted or degenerate (non-positive extent): "
            f"{mm_box!r}"
        )
    scale = float(dpi) / 25.4
    x0 = round((float(left) - float(origin_left)) * scale)
    y0 = round((float(top) - float(origin_top)) * scale)
    x1 = round((float(left) + float(width) - float(origin_left)) * scale)
    y1 = round((float(top) + float(height) - float(origin_top)) * scale)
    return (x0, y0, x1, y1)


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
    """Two-level strip -> photo detection on a grayscale image.

    Detection v3 runs the full per-orientation pipeline twice (see
    ``_detect_axis``) and keeps the better result: more frame-sized
    boxes wins, then more candidates, then fewer strip bands, then
    v2's tie-break (vertical bands). This is what keeps a TPU scan's
    holder-mask rails or printed labels from hijacking the
    orientation.
    """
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
    max_frame_mm = float(options.get("max_frame_mm", DEFAULT_MAX_FRAME_MM))

    thumb, scale = _thumbnail(gray, width, height)
    thumb_w, thumb_h = thumb.size

    # Floors per axis. Millimetres win when dpi is known ("the honest
    # way"); otherwise the (sensitivity-mapped or legacy) ratios. The
    # fragment-merge cap is only meaningful in millimetres, so it is
    # disabled entirely without dpi.
    if dpi is not None:
        gap_x = max(1, round(min_gap_mm * dpi[0] / 25.4 * scale))
        gap_y = max(1, round(min_gap_mm * dpi[1] / 25.4 * scale))
        frame_x = max(1, round(min_frame_mm * dpi[0] / 25.4 * scale))
        frame_y = max(1, round(min_frame_mm * dpi[1] / 25.4 * scale))
        frame_x_px = min_frame_mm * dpi[0] / 25.4
        frame_y_px = min_frame_mm * dpi[1] / 25.4
        merge_x = max(frame_x, round(max_frame_mm * dpi[0] / 25.4 * scale))
        merge_y = max(frame_y, round(max_frame_mm * dpi[1] / 25.4 * scale))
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
        merge_x = merge_y = None
        floor_raised = "min_frame_ratio" in options and min_frame_ratio > frame_default

    stats_x = _line_stats(thumb, "horizontal")
    stats_y = _line_stats(thumb, "vertical")

    outcomes = [
        _detect_axis(
            band_axis,
            thumb,
            stats_x,
            stats_y,
            flat_threshold,
            gap_x,
            gap_y,
            frame_x,
            frame_y,
            frame_x_px,
            frame_y_px,
            merge_x,
            merge_y,
            floor_raised,
            scale,
        )
        for band_axis in ("horizontal", "vertical")
    ]

    # Score: more frame-sized photos, then more candidates (an axis
    # whose only candidate was a sliver beats an axis with nothing),
    # then fewer strip bands, then v2's tie-break (vertical bands).
    best = max(
        outcomes,
        key=lambda o: (
            len(o["kept"]),
            o["candidates"],
            -o["strips"],
            1 if o["band_axis"] == "vertical" else 0,
        ),
    )

    kept = best["kept"]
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
        "axis": best["axis"],
        "width": width,
        "height": height,
        "count": len(frames),
        "error": None,
        "note": best["note"],
        "strips": best["strips"],
    }


def _detect_axis(
    band_axis,
    thumb,
    stats_x,
    stats_y,
    flat_threshold,
    gap_x,
    gap_y,
    frame_x,
    frame_y,
    frame_x_px,
    frame_y_px,
    merge_x,
    merge_y,
    floor_raised,
    scale,
):
    """Full pipeline for one band orientation (v3: tried on both).

    ``band_axis`` is ``"horizontal"`` (bands are column runs —
    vertical strips) or ``"vertical"`` (bands are row runs —
    horizontal strips). Returns the outcome dict consumed by
    ``_detect``'s scoring: kept thumb-space boxes, the honest note,
    the band count and the candidate count.
    """
    if band_axis == "horizontal":
        band_stds = [s for _, s in stats_x]
        bands = _bands(band_stds, flat_threshold, gap_x)
        split_axis, split_gap = "vertical", gap_y
        split_frame, split_merge = frame_y, merge_y
        axis = "vertical"
    else:
        band_stds = [s for _, s in stats_y]
        bands = _bands(band_stds, flat_threshold, gap_y)
        split_axis, split_gap = "horizontal", gap_x
        split_frame, split_merge = frame_x, merge_x
        axis = "horizontal"

    thumb_w, thumb_h = thumb.size
    global_std = sum(band_stds) / len(band_stds) if band_stds else 0.0

    candidates = []  # (box_thumb, is_blank)
    blank_dropped = False
    for start, end in bands:
        band_mean = (
            sum(band_stds[start:end]) / (end - start) if end > start else 0.0
        )
        is_blank = band_mean < BLANK_BAND_RATIO * global_std
        if band_axis == "horizontal":
            sub = thumb.crop((start, 0, end, thumb_h))
        else:
            sub = thumb.crop((0, start, thumb_w, end))
        photos = _photos_in_band(
            sub, split_axis, flat_threshold, split_gap, split_frame, split_merge
        )
        if photos["blank_dropped"]:
            blank_dropped = True
        for reg0, reg1 in photos["photos"]:
            if band_axis == "horizontal":
                box = (start, reg0, end, reg1)
            else:
                box = (reg0, start, reg1, end)
            candidates.append((box, is_blank))

    kept = []
    small_dropped = False
    over_dropped = False
    dropped = []  # non-blank boxes rejected by the frame floor
    for box, is_blank in candidates:
        if is_blank:
            blank_dropped = True
            continue
        x0, y0, x1, y1 = box
        # A box larger than one frame (on either axis) is not a photo:
        # it is a strip-sized region — holder printing, a whole unsplit
        # strip. Without dpi there is no physical frame size to compare
        # against and the check stays off.
        if merge_x is not None and (
            (y1 - y0) > OVERSIZE_FACTOR * merge_y
            or (x1 - x0) > OVERSIZE_FACTOR * merge_x
        ):
            over_dropped = True
            continue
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
        elif over_dropped:
            note = TOO_LARGE_NOTE
        else:
            note = NO_GAPS_NOTE

    return {
        "band_axis": band_axis,
        "axis": axis,
        "strips": len(bands),
        "candidates": len(candidates),
        "kept": kept,
        "note": note,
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


def _hist_moments(hist, trim):
    """Trimmed (mean, stddev) of a 256-bin value histogram.

    The darkest and lightest ``trim`` fraction of the samples are
    dropped before the moments are computed (fractional bins are
    weighted at the cut). This is what makes the line statistics
    immune to dust, scratches and film edge markings.
    """
    total = 0
    for n in hist:
        total += n
    if total == 0:
        return 0.0, 0.0
    lo = total * trim
    hi = total * (1.0 - trim)
    cum = 0.0
    sum1 = sum2 = count = 0.0
    for value, n in enumerate(hist):
        if n == 0:
            continue
        start, end = cum, cum + n
        keep = min(end, hi) - max(start, lo)
        if keep > 0.0:
            sum1 += value * keep
            sum2 += value * value * keep
            count += keep
        cum = end
    if count <= 0.0:
        return 0.0, 0.0
    mean = sum1 / count
    var = sum2 / count - mean * mean
    return mean, (var ** 0.5) if var > 0.0 else 0.0


def _line_stats(img, axis, trim=LINE_TRIM):
    """Per-line extreme-trimmed (mean, stddev) along one axis.

    ``axis`` is ``"horizontal"`` (lines are 1-px-wide columns) or
    ``"vertical"`` (lines are 1-px-high rows) — the same convention
    as v1/v2's ``_line_stds``.
    """
    img_w, img_h = img.size
    stats = []
    if axis == "vertical":
        for y in range(img_h):
            line = img.crop((0, y, img_w, y + 1))
            stats.append(_hist_moments(line.histogram(), trim))
    else:
        for x in range(img_w):
            line = img.crop((x, 0, x + 1, img_h))
            stats.append(_hist_moments(line.histogram(), trim))
    return stats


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


def _merge_runs(runs, max_hole):
    """Join runs separated by holes shorter than ``max_hole``.

    The dual of v2's "short flat runs stay inside a band": a dust-row
    blip of content inside a canvas must not shatter the flat run it
    sits in (detection v3).
    """
    merged = []
    for start, end in runs:
        if merged and start - merged[-1][1] < max_hole:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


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


def _photos_in_band(sub, axis, flat_threshold, min_gap, min_frame, max_frame=None):
    """Split one strip band into photo extents along ``axis``.

    ``axis`` is the axis being split (``"vertical"`` for a vertical
    band, ``"horizontal"`` for a horizontal one); the analysis is
    restricted to ``sub`` (the band's cross extent) with its side
    margins trimmed (``BAND_MARGIN_TRIM``) so the film edge markings
    cannot hide the gaps. ``min_frame`` is the split axis' frame floor
    in the same coordinates; ``max_frame`` (optional) caps a merged
    photo's span — when absent, fragment merging is disabled.

    Detection v3's run-assignment rules replace v2's "regions between
    gaps", which clipped the flat canvas at every photo's top:

    - Lines are extreme-trimmed (``_line_stats``), so dust and
      scratches cannot masquerade as content and thin rope-like
      scene lines cannot hide a genuinely flat canvas.
    - Sub-frame content runs touching the band's ends are edge
      leaks/slivers and are dropped before anything else, so the flat
      runs around them cannot attach platen or holder-mask rows to a
      real photo.
    - Lines are classified by TONE and flatness: out-of-film
      (``OUT_DARK_MEAN``/``OUT_LIGHT_MEAN`` — holder mask, bare
      platen, bleed lines), light-flat (film base and flat canvas)
      and content. Only light-flat/out-of-film runs split photos:
      uniform DARK runs (mattes, torsos) are photo interior and never
      split, however flat they are. Each light-flat part of a split
      run is inter-frame base or a photo's canvas and lands on the
      photo BELOW (or the photo behind when the run trails the last
      one); out-of-film parts land in no box at all.
    - A photo smaller than ``min_frame`` is a fragment of a larger
      photo torn apart by an interior flat area (a bright smooth
      sky); it merges into its smaller neighbour while the
      combined span fits ``max_frame``. Photos that are each large
      enough are never merged.
    - Photo regions whose mean line stddev is near zero are blank
      film and are dropped (counted in ``blank_dropped``) exactly
      like blank bands.

    Returns ``{"photos": [(start, end), ...], "blank_dropped": bool}``
    in ``sub`` coordinates, reading order. Never raises.
    """
    # Trim the band's side margins (the lines' cross extent) so the
    # film edge markings cannot texture the lines and hide the gaps.
    # The extents returned stay in ``sub`` coordinates: the trim runs
    # across the split axis, never along it.
    sub_w, sub_h = sub.size
    if axis == "vertical":
        cut = int(sub_w * BAND_MARGIN_TRIM)
        if sub_w - 2 * cut >= 2:
            sub = sub.crop((cut, 0, sub_w - cut, sub_h))
    else:
        cut = int(sub_h * BAND_MARGIN_TRIM)
        if sub_h - 2 * cut >= 2:
            sub = sub.crop((0, cut, sub_w, sub_h - cut))

    stats = _line_stats(sub, axis)
    length = len(stats)
    if length < 2:
        return {"photos": [], "blank_dropped": False}

    means = [m for m, _ in stats]
    stds = [s for _, s in stats]

    # Line classes (detection v3): out-of-film (holder mask, bare
    # platen, light-bleed lines), light-flat (film base and flat
    # canvas — the material photo boundaries are made of) and content
    # (subjects; uniform dark mattes/torsos are photo interior and
    # stay content by TONE however flat they are).
    out = [m <= OUT_DARK_MEAN or m >= OUT_LIGHT_MEAN for m in means]
    film_means = [m for m, is_out in zip(means, out) if not is_out]
    band_mid = (min(film_means) + max(film_means)) / 2.0 if film_means else 0.0

    # The flat threshold is relative to the mean stddev of the FILM
    # lines: empty platen/mask lines have near-zero stddev and would
    # otherwise drag the threshold below the noise floor of genuinely
    # flat film (canvas, matte, inter-frame base). A relative
    # threshold also survives thumbnail resampling, which softens
    # every stddev by the same factor (an absolute floor does not).
    film_stds = [s for s, is_out in zip(stds, out) if not is_out]
    global_std = sum(film_stds) / len(film_stds) if film_stds else 0.0
    threshold = flat_threshold * global_std

    light_flat = [
        (not is_out) and s < threshold and m >= band_mid
        for m, s, is_out in zip(means, stds, out)
    ]
    split = [is_out or is_light for is_out, is_light in zip(out, light_flat)]

    # Content runs: everything outside qualifying split runs (short
    # light-flat/out stretches stay inside a photo, exactly like v2's
    # short flat runs did; short content blips stay inside the split
    # material the same way, or a dust row would shatter a canvas).
    split_runs = _merge_runs(_flat_runs(split, min_gap), min_gap)
    all_content = []
    prev_end = 0
    for start, end in split_runs:
        if start > prev_end:
            all_content.append((prev_end, start))
        prev_end = end
    if prev_end < length:
        all_content.append((prev_end, length))
    all_content = [
        c for c in all_content if any(not split[i] for i in range(c[0], c[1]))
    ]
    if not all_content:
        return {"photos": [], "blank_dropped": False}

    # Edge fragments: sub-frame content runs touching the band's ends
    # (separated from the edge only by flat film and other dropped
    # edge fragments) are leaks, slivers and light-bleed lines around
    # the film — dropping them first keeps the flat runs around them
    # from attaching platen/mask rows to a real photo. When the caller
    # raised the floor above everything, fall back to the unfiltered
    # runs so the documented best-effort rescue can still fire.
    content = list(all_content)
    while content and content[0][1] - content[0][0] < min_frame:
        content.pop(0)
    while content and content[-1][1] - content[-1][0] < min_frame:
        content.pop()
    if not content:
        content = list(all_content)

    photos = [[start, end] for start, end in content]
    # Adjacency lookups use the ORIGINAL content extents (anchors):
    # photos grow into their runs as assignments land, and a run
    # inside a grown photo must still resolve to that photo — never
    # to the next one over (which produced overlapping boxes).
    anchors = [(start, end) for start, end in content]
    for run_start, run_end in split_runs:
        before = max(
            (i for i, (a0, a1) in enumerate(anchors) if a1 <= run_start), default=None
        )
        after = min(
            (i for i, (a0, a1) in enumerate(anchors) if a0 >= run_end), default=None
        )
        # Sub-runs of the split run by class. A light-flat part is a
        # photo's canvas or inter-frame base -> photo BELOW (or the
        # photo behind when the run trails the last one). A short
        # light run sandwiched between two photos is pure inter-frame
        # base and splits at its middle, so each photo keeps its own
        # half of the gap. An out-of-film part (mask/platen) belongs
        # to no photo and is simply left out of every box. Sub-runs
        # shorter than the gap floor are transition noise between
        # classes and are ignored.
        i = run_start
        while i < run_end:
            is_light = light_flat[i]
            j = i
            while j < run_end and light_flat[j] == is_light:
                j += 1
            if is_light and j - i >= min_gap:
                # A part inside a photo's already-grown extent is that
                # photo's own interior (a canvas tail after the canvas
                # proper has been absorbed): leave it alone rather
                # than let it cross into a neighbour.
                owner = next(
                    (k for k, p in enumerate(photos) if p[0] <= i < p[1]), None
                )
                if owner is None:
                    if (
                        before is not None
                        and after is not None
                        and j - i <= GAP_SPLIT_FACTOR * min_gap
                    ):
                        mid = (i + j) // 2
                        photos[before][1] = max(photos[before][1], mid)
                        photos[after][0] = min(photos[after][0], mid)
                    else:
                        target = after if after is not None else before
                        if target is not None:
                            photos[target][0] = min(photos[target][0], i)
                            photos[target][1] = max(photos[target][1], j)
            i = j

    # Fragment merge: a sub-frame photo torn out of a bigger one by an
    # interior flat area joins its smaller neighbour while the
    # combined span still looks like one frame.
    if max_frame is not None:
        changed = True
        while changed and len(photos) > 1:
            changed = False
            for i, photo in enumerate(photos):
                if photo[1] - photo[0] >= min_frame:
                    continue
                neighbours = []
                if i > 0:
                    n = photos[i - 1]
                    neighbours.append((n[1] - n[0], n))
                if i + 1 < len(photos):
                    n = photos[i + 1]
                    neighbours.append((n[1] - n[0], n))
                if not neighbours:
                    continue
                neighbours.sort(key=lambda t: t[0])
                target = neighbours[0][1]
                if (photo[1] - photo[0]) + (target[1] - target[0]) > max_frame:
                    continue
                target[0] = min(target[0], photo[0])
                target[1] = max(target[1], photo[1])
                photos.pop(i)
                changed = True
                break

    kept = []
    blank_dropped = False
    for start, end in photos:
        span = max(1, end - start)
        if sum(stds[start:end]) / span < BLANK_BAND_RATIO * global_std:
            blank_dropped = True
            continue
        kept.append((start, end))
    return {"photos": kept, "blank_dropped": blank_dropped}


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
