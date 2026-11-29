"""Multi-frame strip auto-detection (GitHub issue #5).

Pure stdlib + PIL — no GTK, no numpy — so the module stays
headless-testable exactly like ``studio/icc.py`` and
``studio/settings.py``.

``detect_frames`` finds the frame boundaries of a full-platen strip
scan (frames side by side or stacked) with a row-projection pass:

1. The scan is converted to grayscale and downsampled to about
   ``ANALYSIS_WIDTH`` pixels wide, so the per-line statistics below
   run on a small thumbnail regardless of the scan size.
2. For BOTH candidate axes, every 1-pixel line across the strip is
   summarised (mean + population stddev via ``ImageStat.Stat``).
   Real frame content is texturally busy, so its lines have a high
   stddev; the uniform film between frames (or the platen margin)
   yields "flat" lines with a stddev far below the axis average.
3. Runs of consecutive flat lines longer than ``min_gap`` are gap
   candidates; the regions between gaps longer than ``min_frame``
   are frame candidates. The axis that finds more frames wins
   (ties go to horizontal, the common 35mm strip orientation).
4. Boxes are mapped back to ORIGINAL image pixels (x1/y1 exclusive)
   and given a small margin so no edge detail is lost.

``extract_frame`` crops one detected box out of the ORIGINAL scan
and writes it as a TIFF. The source file is only ever read — the
project rule that original scans are never modified holds by
construction.

Issue: https://github.com/NRC2021/pickle-negatives/issues/5

Run from the repo root:

    python3 -m unittest tests.test_framedetect -v
"""

import os

from PIL import Image, ImageStat

#: Hard cap on detected frames (one 36-exposure roll, worst case).
MAX_FRAMES = 36

#: Thumbnail width for the per-line statistics pass.
ANALYSIS_WIDTH = 1000

#: A line is "flat" (gap-like) when its stddev is below this fraction
#: of the axis's mean stddev.
DEFAULT_FLAT_THRESHOLD = 0.35

#: Gap runs shorter than this fraction of the axis length are noise.
DEFAULT_MIN_GAP_RATIO = 0.015

#: Frame regions shorter than this fraction of the axis length are
#: dropped (sprocket-hole slivers, margins, dust bars).
DEFAULT_MIN_FRAME_RATIO = 0.08

#: Detected boxes are expanded by this fraction of the box size on
#: each side, clamped to the image bounds.
BOX_MARGIN_RATIO = 0.02

#: Honest note returned when neither axis shows inter-frame gaps.
NO_GAPS_NOTE = "no inter-frame gaps found"


def detect_frames(image_path, options=None):
    """Detect frame boundaries in a multi-frame strip scan.

    Never raises: any failure returns ``{"frames": [], "error": str,
    "width": None, "height": None, "axis": None}``.

    Returns a dict with:

    - ``frames``: list of ``{"x0", "y0", "x1", "y1"}`` boxes in
      ORIGINAL image pixels, x1/y1 exclusive, each with a small
      margin, in reading order.
    - ``axis``: ``"horizontal"`` (frames side by side) or
      ``"vertical"`` (frames stacked).
    - ``width``/``height``: the original scan dimensions.
    - ``count``: number of frames.
    - ``error``: ``None`` on success, a description on failure.
    - ``note``: optional human-readable hint (e.g. when the scan has
      no inter-frame gaps).

    Options (all optional): ``min_gap_ratio`` (default 0.015),
    ``min_frame_ratio`` (default 0.08), ``flat_threshold``
    (default 0.35), ``max_frames`` (default 36, hard-capped at
    ``MAX_FRAMES``).
    """
    try:
        with Image.open(image_path) as im:
            width, height = im.size
            gray = im.convert("L")
    except Exception as e:
        return {
            "frames": [],
            "error": str(e),
            "width": None,
            "height": None,
            "axis": None,
        }

    try:
        return _detect(gray, width, height, dict(options or {}))
    except Exception as e:
        # Belt and braces: the algorithm above is pure arithmetic,
        # but a never-raises contract must hold even on odd inputs.
        return {
            "frames": [],
            "error": str(e),
            "width": None,
            "height": None,
            "axis": None,
        }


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


def _detect(gray, width, height, options):
    """Run the two-axis row-projection pass on a grayscale image."""
    flat_threshold = float(options.get("flat_threshold", DEFAULT_FLAT_THRESHOLD))
    min_gap_ratio = float(options.get("min_gap_ratio", DEFAULT_MIN_GAP_RATIO))
    min_frame_ratio = float(options.get("min_frame_ratio", DEFAULT_MIN_FRAME_RATIO))
    max_frames = max(1, min(int(options.get("max_frames", MAX_FRAMES)), MAX_FRAMES))

    thumb, scale = _thumbnail(gray, width, height)

    horizontal = _interpret_axis(thumb, "horizontal", min_gap_ratio, min_frame_ratio, flat_threshold)
    vertical = _interpret_axis(thumb, "vertical", min_gap_ratio, min_frame_ratio, flat_threshold)

    # More frames wins; ties go to horizontal (the common strip
    # orientation, and the safer default for ambiguous scans).
    if len(horizontal) >= len(vertical):
        axis, regions = "horizontal", horizontal
    else:
        axis, regions = "vertical", vertical

    if not regions:
        return {
            "frames": [],
            "axis": "horizontal",
            "width": width,
            "height": height,
            "count": 0,
            "error": None,
            "note": NO_GAPS_NOTE,
        }

    if len(regions) > max_frames:
        # Keep the largest candidates by area (span × full cross-axis
        # extent), then restore reading order for stable numbering.
        regions = sorted(regions, key=lambda r: r[1] - r[0], reverse=True)
        regions = sorted(regions[:max_frames])

    frames = [_box_with_margin(region, axis, scale, width, height) for region in regions]
    return {
        "frames": frames,
        "axis": axis,
        "width": width,
        "height": height,
        "count": len(frames),
        "error": None,
        "note": None,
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


def _interpret_axis(thumb, axis, min_gap_ratio, min_frame_ratio, flat_threshold):
    """Return the frame regions found along one candidate axis.

    ``axis`` is ``"horizontal"`` (frames side by side; lines are
    1-px-wide columns) or ``"vertical"`` (frames stacked; lines are
    1-px-high rows).
    """
    thumb_w, thumb_h = thumb.size
    length = thumb_w if axis == "horizontal" else thumb_h
    if length < 2:
        return []

    stds = []
    for i in range(length):
        if axis == "horizontal":
            band = thumb.crop((i, 0, i + 1, thumb_h))
        else:
            band = thumb.crop((0, i, thumb_w, i + 1))
        stds.append(ImageStat.Stat(band).stddev[0])

    global_std = sum(stds) / len(stds)
    threshold = flat_threshold * global_std
    flat = [s < threshold for s in stds]

    min_gap = max(1, round(min_gap_ratio * length))
    min_frame = max(1, round(min_frame_ratio * length))

    gaps = _flat_runs(flat, min_gap)
    if not gaps:
        return []

    # Regions between gaps — including the strips bounded by an image
    # edge on one side — are the frame candidates.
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
        # Report the single largest region rather than nothing: an
        # over-large min_frame_ratio must still yield an honest,
        # selectable best-effort frame instead of a false "no gaps".
        kept = [max(regions, key=lambda r: r[1] - r[0])]
    return kept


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


def _box_with_margin(region, axis, scale, width, height):
    """Map a thumbnail region to an original-pixel box with margin.

    The cross axis always spans the full image: the projection finds
    boundaries along the strip axis only. x1/y1 are exclusive; the
    2%-of-box margin keeps edge detail inside the crop and is
    clamped to the image bounds.
    """
    start, end = region
    if axis == "horizontal":
        raw = (start / scale, 0.0, end / scale, float(height))
    else:
        raw = (0.0, start / scale, float(width), end / scale)

    x0, y0, x1, y1 = raw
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
