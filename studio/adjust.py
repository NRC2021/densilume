"""Image adjustment engine (GitHub issue #52).

Pure image-processing primitives behind the pro-adjustment round:
histogram, levels, sharpening, grain reduction, software defect
repair and white balance. Every function takes a ``PIL.Image`` and
returns a NEW ``PIL.Image``; inputs are never mutated or closed —
originals are sacred (AGENTS.md hard constraint, asserted by
``tests/test_adjust.py``).

Honesty note (ADR-0006): :func:`smart_heal` is SOFTWARE dust and
scratch detection + repair. The V550 exposes no infrared channel via
SANE, so nothing here reads hardware defect data — the name describes
what the code does with pixels and nothing more. Film stock profiles
that build on this module (``studio/filmprofiles.py``) are inspired by
stock characteristics and are not manufacturer data.

Import-light like ``studio/icc.py``: stdlib + PIL only, no GTK, so the
whole module is headless-testable and never imports numpy/cv2 (the
filmscan venv stays subprocess-only elsewhere).

Mode policy: "L" and "RGB" images keep their mode (per-channel
operations act on the single channel for "L"); any other mode is
converted to "RGB" first. The returned image is always new.

Issue: https://github.com/NRC2021/densilume/issues/52
"""

import math

from PIL import Image, ImageChops, ImageFilter

#: Rec.601 luma as integer weights over 256: luma = (77r + 150g + 29b) >> 8.
_LUMA_R = 77
_LUMA_G = 150
_LUMA_B = 29

#: Work modes kept as-is; anything else converts to "RGB".
_WORK_MODES = ("L", "RGB")

#: Median background kernel for defect detection (top-hat scale).
_DEFECT_BACKGROUND_SIZE = 9

#: Rows per median-filter strip (issue #298). Pillow holds Python's
#: global lock for the whole of one ``MedianFilter`` call, so a single
#: call on a full-size scan froze the window for seconds even from a
#: worker thread. With 64-row strips the longest freeze measured on a
#: 3600×5400 scan was 0.15 s (#337 review). See :func:`_median_filter`.
_MEDIAN_STRIP_ROWS = 64

#: Contract cap on returned defect boxes.
_MAX_DEFECT_BOXES = 500

#: How far around a defect box the healing ring is taken from.
_HEAL_RING = 2

#: Floor for the detection contrast threshold. Real scanned-film
#: defects live in a low-contrast band (32..63 levels measured on the
#: owner's scans, issue #68) and the slider must reach that band at
#: the default; the floor keeps sensitivity 100 from flooding.
_DEFECT_MIN_THRESHOLD = 20

#: Sensitivity maps to the contrast threshold as
#: ``20 + 235 * ((100 - sens) / 100) ** _DEFECT_CURVE_EXP`` — t(0)=255,
#: t(25)=94, t(50)=35, t(75)=21, t(100)=20 (issue #68 recalibration of
#: the curve for real film). Sensitivity 0 never reaches the threshold:
#: it is off (issue #209).
_DEFECT_CURVE_EXP = 4

#: Real dust is sparse. When the thresholded mask covers more of the
#: image than this, the scene is texture rather than dust and the
#: threshold escalates until the result is sparse (issue #66). The
#: budget sits just above a genuine dust storm (1.44% measured), which
#: must keep its 500-box contract.
_DEFECT_MAX_COVER_FRACTION = 0.015

#: Threshold multiplier per sparsity escalation. Gentle, so the
#: escalation steps through real defect bands instead of over them.
_DEFECT_ESCALATION_STEP = 1.5

#: How many sparsity escalations may be applied.
_DEFECT_ESCALATIONS = 5

#: A defect is never a tenth of the image — anything that big is a
#: detection-flood artifact and is dropped (issues #66/#68).
_DEFECT_MAX_BOX_FRACTION = 0.10

#: Substantial repair masks get content-aware inpainting via the
#: filmscan venv (``studio/inpaint.py``); tiny speck sets are repaired
#: in-process instead — faster, and identical quality for specks.
_INPAINT_MIN_MASK_PIXELS = 48
_INPAINT_MIN_BOXES = 12

#: Mid (gamma) limits of :func:`levels`, used by :func:`clamp_levels`.
_LEVELS_MID_MIN = 0.1
_LEVELS_MID_MAX = 10.0


def _number(value, name, lo, hi):
    """Validate a numeric parameter in [lo, hi]; return it as float.

    Bools are not numbers here; non-finite values are rejected, and so
    is an int too large for a float (a damaged recipe, issue #200).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number, got {value!r}")
    try:
        result = float(value)
    except OverflowError:
        raise ValueError(f"{name} must be between {lo} and {hi}, got {value!r}") from None
    if not math.isfinite(result) or result < lo or result > hi:
        raise ValueError(f"{name} must be between {lo} and {hi}, got {value!r}")
    return result


def _integer(value, name, lo, hi):
    """Like :func:`_number` but the value must also be whole."""
    result = _number(value, name, lo, hi)
    if result != int(result):
        raise ValueError(f"{name} must be a whole number, got {value!r}")
    return int(result)


def _work_copy(image):
    """A private pixel copy in a work mode ("L" or "RGB").

    The input is never mutated or closed; modes outside the work
    policy convert to "RGB" (alpha is dropped).
    """
    if image.mode in _WORK_MODES:
        return image.copy()
    return image.convert("RGB")


def _gain_lut(gain):
    """256-entry per-channel multiply LUT, clamped 0..255."""
    return [min(255, max(0, int(round(v * gain)))) for v in range(256)]


def _median(values):
    """Median of a non-empty int list (lower middle on even counts)."""
    values.sort()
    return values[len(values) // 2]


def _mask_boxes(mask):
    """Connected components of a 0/255 "L" mask as overlapping-safe boxes.

    Run-length labeling + union-find across adjacent rows (C-speed
    row scans via ``bytes.find``), then the boxes are sorted largest
    first and greedily thinned so no two returned boxes overlap by
    more than 50% of the smaller one.
    """
    w, h = mask.size
    data = mask.tobytes()
    parent = []
    boxes = []

    def find(i):
        root = i
        while parent[root] != root:
            root = parent[root]
        while parent[i] != root:
            parent[i], i = root, parent[i]
        return root

    prev = []
    for y in range(h):
        row = data[y * w:(y + 1) * w]
        cur = []
        start = 0
        while True:
            i = row.find(255, start)
            if i < 0:
                break
            j = i + 1
            while j < w and row[j] == 255:
                j += 1
            label = len(parent)
            parent.append(label)
            boxes.append([i, y, j, y + 1])
            cur.append((label, i, j))
            start = j
        p = 0
        for label, x0, x1 in cur:
            while p < len(prev) and prev[p][2] <= x0:
                p += 1
            k = p
            while k < len(prev) and prev[k][1] < x1:
                if prev[k][2] > x0:
                    a = find(prev[k][0])
                    b = find(label)
                    if a != b:
                        parent[b] = a
                k += 1
        prev = cur

    merged = {}
    for label in range(len(boxes)):
        root = find(label)
        x0, y0, x1, y1 = boxes[label]
        box = merged.get(root)
        if box is None:
            merged[root] = [x0, y0, x1, y1]
        else:
            box[0] = min(box[0], x0)
            box[1] = min(box[1], y0)
            box[2] = max(box[2], x1)
            box[3] = max(box[3], y1)

    candidates = sorted(
        merged.values(),
        key=lambda b: (-((b[2] - b[0]) * (b[3] - b[1])), b[1], b[0]),
    )
    kept = []
    for box in candidates:
        area = (box[2] - box[0]) * (box[3] - box[1])
        overlapping = False
        for other in kept:
            ix = min(box[2], other[2]) - max(box[0], other[0])
            iy = min(box[3], other[3]) - max(box[1], other[1])
            if ix > 0 and iy > 0:
                other_area = (other[2] - other[0]) * (other[3] - other[1])
                if 2 * ix * iy > min(area, other_area):
                    overlapping = True
                    break
        if not overlapping:
            kept.append(box)
            if len(kept) >= _MAX_DEFECT_BOXES:
                break
    return [
        {"x": b[0], "y": b[1], "w": b[2] - b[0], "h": b[3] - b[1]}
        for b in kept
    ]


def channel_histogram(image) -> dict:
    """Per-bucket channel counts: keys red, green, blue (issue #352).

    The same red, green and blue lists :func:`histogram` returns,
    without its per-pixel luma pass, for a caller that draws only the
    three channels (the Curves editor). The input is untouched.
    """
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    hist = rgb.histogram()
    return {"red": hist[0:256], "green": hist[256:512], "blue": hist[512:768]}


def histogram(image) -> dict:
    """Per-bucket channel and luma counts: keys red, green, blue, luma.

    Each value is a list of 256 counts; luma uses the Rec.601 integer
    approximation ``(77r + 150g + 29b) >> 8``. The input is untouched.
    """
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    counts = channel_histogram(rgb)
    luma = [0] * 256
    luma_r, luma_g, luma_b = _LUMA_R, _LUMA_G, _LUMA_B
    for r, g, b in rgb.getdata():
        luma[(luma_r * r + luma_g * g + luma_b * b) >> 8] += 1
    counts["luma"] = luma
    return counts


def levels(image, black=0, mid=1.0, white=255) -> Image:
    """Per-channel levels LUT: out = 255 * ((in-black)/(white-black)) ** (1/mid).

    ``black``/``white`` are ints in 0..255 with ``black < white``;
    ``mid`` is the gamma in 0.1..10.0 (mid > 1 brightens mid-grays,
    mid < 1 darkens them). Values outside the endpoints clamp to 0
    and 255. Raises ValueError on invalid parameters.
    """
    black_i = _integer(black, "black", 0, 255)
    white_i = _integer(white, "white", 0, 255)
    if black_i >= white_i:
        raise ValueError(
            f"black must be less than white, got {black!r} >= {white!r}"
        )
    mid_v = _number(mid, "mid", 0.1, 10.0)
    span = white_i - black_i
    lut = []
    for v in range(256):
        x = (v - black_i) / span
        if x <= 0.0:
            out = 0
        elif x >= 1.0:
            out = 255
        else:
            out = int(round(255.0 * (x ** (1.0 / mid_v))))
        lut.append(min(255, max(0, out)))
    if image.mode == "L":
        return image.point(lut)
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    r, g, b = rgb.split()
    return Image.merge("RGB", (r.point(lut), g.point(lut), b.point(lut)))


def clamp_levels(black, mid, white):
    """Clamp levels to the :func:`levels` input contract.

    Returns ``(black, mid, white)`` as ``(int, float, int)`` with
    black/white ints in 0..255 and ``black < white``, and the mid
    gamma in 0.1..10.0. Out-of-range values clamp: black into 0..254,
    white into 1..255 (pulled to ``black + 1`` when it would not stay
    above black), mid into 0.1..10.0. Raises ValueError on
    non-numeric or non-finite input.

    Moved here from ``studio/ui/histogram_widget.py`` (issue #71) so
    headless code (``studio/recipe.py``) can use it without GTK.
    """
    try:
        black_f = float(black)
        mid_f = float(mid)
        white_f = float(white)
    except (TypeError, ValueError):
        raise ValueError(
            f"levels must be numeric, got ({black!r}, {mid!r}, {white!r})"
        ) from None
    for name, value in (("black", black_f), ("mid", mid_f), ("white", white_f)):
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite, got {value!r}")

    black_i = min(max(int(round(black_f)), 0), 254)
    white_i = min(max(int(round(white_f)), 1), 255)
    if white_i <= black_i:
        white_i = black_i + 1
    mid_v = min(max(mid_f, _LEVELS_MID_MIN), _LEVELS_MID_MAX)
    return (black_i, mid_v, white_i)


def unsharp_mask(image, radius=2.0, amount=1.0, threshold=3) -> Image:
    """PIL ``ImageFilter.UnsharpMask`` wrapper on a NEW image.

    ``radius`` 0.1..100, ``amount`` 0..10 (1.0 = 100% sharpening),
    ``threshold`` 0..255 (minimum contrast that gets sharpened).
    Raises ValueError on invalid parameters.
    """
    radius_v = _number(radius, "radius", 0.1, 100.0)
    amount_v = _number(amount, "amount", 0.0, 10.0)
    threshold_i = _integer(threshold, "threshold", 0, 255)
    work = _work_copy(image)
    return work.filter(
        ImageFilter.UnsharpMask(
            radius=radius_v,
            # PIL takes percent as an integer (1% steps).
            percent=int(round(amount_v * 100.0)),
            threshold=threshold_i,
        )
    )


def unsharp_mask_luminance(image, radius=2.0, amount=1.0, threshold=3) -> Image:
    """Unsharp mask on brightness only, on a NEW image (issue #98).

    The brightness (ITU-R 601 luma, PIL's ``"L"``) is sharpened with
    :func:`unsharp_mask`'s filter, and the change at each pixel is added
    equally to R, G and B. An equal shift moves luma by exactly that
    amount and leaves the colour-difference channels where they were,
    so sharpening adds no colour fringes; pixels the filter leaves alone
    are returned unchanged. Only where the shift would push a channel
    past 0 or 255 does the clip change that pixel's colour. A greyscale
    work copy is sharpened as it is. Parameters and errors as
    :func:`unsharp_mask`.
    """
    radius_v = _number(radius, "radius", 0.1, 100.0)
    amount_v = _number(amount, "amount", 0.0, 10.0)
    threshold_i = _integer(threshold, "threshold", 0, 255)
    work = _work_copy(image)
    usm = ImageFilter.UnsharpMask(
        radius=radius_v, percent=int(round(amount_v * 100.0)), threshold=threshold_i
    )
    if work.mode == "L":
        return work.filter(usm)
    luma = work.convert("L")
    sharpened = luma.filter(usm)
    # (sharpened - luma) as two non-negative halves, so no offset clips.
    gain = ImageChops.subtract(sharpened, luma)
    loss = ImageChops.subtract(luma, sharpened)
    channels = [
        ImageChops.subtract(ImageChops.add(band, gain), loss) for band in work.split()
    ]
    return Image.merge(work.mode, channels)


def reduce_grain(image, strength=3) -> Image:
    """Median filter grain reduction; ``strength`` 0..7.

    The kernel size is ``strength`` forced odd (PIL requires odd
    kernels) with a floor of 3 — PIL's rank filter aborts on kernel
    size 1, and strength 1..3 all mean "lightest". ``strength`` 0
    returns an untouched copy in the same work mode as every other
    strength ("L" and "RGB" keep their mode, anything else converts to
    "RGB"; issue #209). Raises ValueError on invalid parameters.
    """
    strength_i = _integer(strength, "strength", 0, 7)
    if strength_i == 0:
        return _work_copy(image)
    kernel = max(3, strength_i | 1)
    work = _work_copy(image)
    return _median_filter(work, kernel)


def _median_filter(image, size):
    """``image.filter(ImageFilter.MedianFilter(size))`` run in row strips.

    Returns a NEW image with the same bytes, mode and ``info`` as one
    whole-image call. Pillow holds Python's global lock for all of one
    median-filter call, so on a full-size scan one call kept the window
    from responding for seconds, even from a worker thread (issue #298).
    Here each strip of :data:`_MEDIAN_STRIP_ROWS` rows is filtered with
    the ``size // 2`` rows above and below it, and only its own rows
    are kept. Every kept pixel sees the same neighbours as in a
    whole-image call, because at the top and bottom of the image
    Pillow repeats the edge row in both cases, so the bytes match.
    """
    width, height = image.size
    if height <= _MEDIAN_STRIP_ROWS:
        return image.filter(ImageFilter.MedianFilter(size=size))
    margin = size // 2
    out = Image.new(image.mode, image.size)
    out.info = image.info.copy()  # as Image.filter keeps it
    for top in range(0, height, _MEDIAN_STRIP_ROWS):
        bottom = min(top + _MEDIAN_STRIP_ROWS, height)
        above = min(margin, top)
        below = min(margin, height - bottom)
        strip = image.crop((0, top - above, width, bottom + below))
        filtered = strip.filter(ImageFilter.MedianFilter(size=size))
        out.paste(filtered.crop((0, above, width, above + bottom - top)), (0, top))
    return out


def _detect_defects_mask(image, sensitivity):
    """Internal: ``(kept_boxes, repair_mask)`` for detection + repair.

    ``repair_mask`` is an "L" image, 255 exactly on the pixels that
    belong to a kept box AND beat the contrast threshold — the only
    pixels :func:`smart_heal` may repaint. Everything else in the
    image stays untouched (issue #68: repairs are pixel-scoped, never
    flat blocks).

    Sensitivity 0 is off and returns ``([], None)`` before any work
    (issue #209): its threshold of 255 alone would still catch a
    pure-white speck on pure black.
    """
    sens = _number(sensitivity, "sensitivity", 0.0, 100.0)
    if sens == 0.0:
        return [], None
    gray = image if image.mode == "L" else image.convert("L")
    w, h = gray.size
    if w == 0 or h == 0:
        return [], None
    kernel = max(3, min(_DEFECT_BACKGROUND_SIZE, min(w, h)) | 1)
    background = _median_filter(gray, kernel)
    diff = ImageChops.difference(gray, background)
    threshold = min(
        255,
        _DEFECT_MIN_THRESHOLD
        + int(round((255.0 - _DEFECT_MIN_THRESHOLD) * ((100.0 - sens) / 100.0) ** _DEFECT_CURVE_EXP)),
    )
    max_cover = max(1, int(w * h * _DEFECT_MAX_COVER_FRACTION))
    for _ in range(_DEFECT_ESCALATIONS + 1):
        mask = diff.point([255 if v >= threshold else 0 for v in range(256)])
        if mask.histogram()[255] <= max_cover:
            break
        threshold = min(255, int(threshold * _DEFECT_ESCALATION_STEP))
    max_box_area = max(1, int(w * h * _DEFECT_MAX_BOX_FRACTION))
    boxes = [
        box
        for box in _mask_boxes(mask)
        if box["w"] * box["h"] <= max_box_area
    ]
    if not boxes:
        return [], None
    repair = Image.new("L", (w, h), 0)
    rp = repair.load()
    mp = mask.load()
    for box in boxes:
        for y in range(box["y"], box["y"] + box["h"]):
            for x in range(box["x"], box["x"] + box["w"]):
                if mp[x, y]:
                    rp[x, y] = 255
    return boxes, repair


def detect_defects(image, sensitivity=50) -> list[dict]:
    """Find bright/dark specks (dust, small scratches) as pixel boxes.

    Software top-hat detection: defects survive a median background
    subtraction of the luma channel (no hardware assist — the V550
    exposes no infrared channel, ADR-0006). ``sensitivity`` 0..100
    (50 default) maps to the contrast threshold a speck must beat;
    0 finds nothing and higher finds more. The curve is calibrated
    for real scanned film (issue #68): the default reaches the
    low-contrast band (32..63 levels) where film dust actually lives.

    Two guards keep detection honest on real scans (issue #66): when
    the thresholded mask covers more than 1.5% of the image (texture,
    not dust) the threshold escalates gently until the result is
    sparse, and no single box may exceed 10% of the image.

    Returns ``[{"x", "y", "w", "h"}...]`` in image pixels, largest
    first, at most 500 boxes, never overlapping by more than 50% of
    the smaller box. Raises ValueError on invalid parameters.
    """
    boxes, _mask = _detect_defects_mask(image, sensitivity)
    return boxes


def _fill_box_from_ring(work, mask, box):
    """Replace one box's masked pixels with its ring median (in place).

    The ring is the ``_HEAL_RING``-wide frame just outside ``box``,
    clipped to the image; the fill is the per-channel median of that
    frame, read from ``work`` as it stands when this runs (earlier
    fills count). An empty ring fills nothing. Both ``work`` and
    ``mask`` must be pixel-accessible images of the same size.
    """
    px = work.load()
    mp = mask.load()
    w, h = work.size
    x0 = box["x"]
    y0 = box["y"]
    x1 = x0 + box["w"]
    y1 = y0 + box["h"]
    rx0 = max(0, x0 - _HEAL_RING)
    ry0 = max(0, y0 - _HEAL_RING)
    rx1 = min(w, x1 + _HEAL_RING)
    ry1 = min(h, y1 + _HEAL_RING)
    if work.mode == "RGB":
        reds, greens, blues = [], [], []
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                if x0 <= x < x1 and y0 <= y < y1:
                    continue
                r, g, b = px[x, y]
                reds.append(r)
                greens.append(g)
                blues.append(b)
        if not reds:
            return
        fill = (_median(reds), _median(greens), _median(blues))
    else:
        values = []
        for y in range(ry0, ry1):
            for x in range(rx0, rx1):
                if x0 <= x < x1 and y0 <= y < y1:
                    continue
                values.append(px[x, y])
        if not values:
            return
        fill = _median(values)
    for y in range(y0, y1):
        for x in range(x0, x1):
            if mp[x, y]:
                px[x, y] = fill


def ring_median_fill(image, mask) -> Image:
    """Fill the masked pixels with the ring median around each region.

    Deterministic in-process repair shared by :func:`smart_heal` and
    the ``retouch`` edit op's heal mode (issue #96). The pixels where
    ``mask`` is non-zero are grouped into regions the same way
    :func:`_mask_boxes` groups defects; every masked pixel inside a
    region's bounding box is replaced by the per-channel median of the
    ring of pixels just outside that box. A pixel where the mask is 0
    is copied unchanged, and so is a masked pixel whose region was
    dropped by the overlap thinning (see :func:`_mask_boxes`).

    ``mask`` must be an "L" image the size of ``image``; any non-zero
    value marks a pixel. Returns a NEW image in a work mode ("L" and
    "RGB" keep their mode, anything else converts to "RGB"); the
    inputs are never mutated or closed. Raises ValueError on a bad
    image or mask.
    """
    if not isinstance(image, Image.Image):
        raise ValueError(f"ring_median_fill needs a PIL image, got {image!r}")
    if not isinstance(mask, Image.Image) or mask.mode != "L":
        raise ValueError(f"ring_median_fill needs an 'L' mask, got {mask!r}")
    if mask.size != image.size:
        raise ValueError(
            f"mask size {mask.size} does not match image size {image.size}"
        )
    work = _work_copy(image)
    binary = mask.point([255 if v else 0 for v in range(256)])
    for box in _mask_boxes(binary):
        _fill_box_from_ring(work, binary, box)
    return work


def smart_heal(image, sensitivity=50) -> Image:
    """Detect defects and repair exactly those pixels.

    Pixel-scoped repair (issue #68): only the detected outlier pixels
    are ever replaced — surrounding texture is never repainted, so no
    flat blocks can appear. Substantial damage (scratches, streaks,
    stains) is repaired content-aware via OpenCV Telea inpainting in
    the sanctioned filmscan venv (``studio/inpaint.py``, subprocess
    only); tiny speck sets, and any environment without that venv,
    get the in-process fallback: each defect pixel is replaced by the
    per-channel median of the ring of pixels just outside its box
    (:func:`ring_median_fill`, one solid box region at a time so the
    boxes and their order stay exactly those detection returned).

    This is SOFTWARE defect detection + repair only (ADR-0006: no
    infrared channel on the V550). Returns a new image; the input is
    never mutated or closed. Never raises on repair failure.
    """
    boxes, repair_mask = _detect_defects_mask(image, sensitivity)
    work = _work_copy(image)
    if not boxes or repair_mask is None:
        return work
    if (
        repair_mask.histogram()[255] >= _INPAINT_MIN_MASK_PIXELS
        or len(boxes) >= _INPAINT_MIN_BOXES
    ):
        healed = None
        try:
            from studio import inpaint

            healed = inpaint.heal(work, repair_mask)
        except Exception:
            healed = None
        if healed is not None:
            return healed
    rp = repair_mask.load()
    w, h = work.size
    for box in boxes:
        x0 = box["x"]
        y0 = box["y"]
        x1 = x0 + box["w"]
        y1 = y0 + box["h"]
        box_mask = Image.new("L", (w, h), 0)
        box_mask.paste(255, (x0, y0, x1, y1))
        filled = ring_median_fill(work, box_mask)
        px = work.load()
        fx = filled.load()
        for y in range(y0, y1):
            for x in range(x0, x1):
                if rp[x, y]:
                    px[x, y] = fx[x, y]
    return work


def white_balance_gains(sample_rgb) -> tuple:
    """(r, g, b) float gains neutralizing ``sample_rgb`` to its luma.

    gain_c = luma / max(sample_c, 1) with Rec.601 float luma, so
    applying the gains maps the sample to neutral gray. Raises
    ValueError on an empty/wrong-length sample, non-numeric or
    negative values, or an all-zero sample.
    """
    try:
        values = tuple(sample_rgb)
    except TypeError:
        raise ValueError(
            f"sample_rgb must be a 3-sequence of numbers, got {sample_rgb!r}"
        ) from None
    if len(values) != 3:
        raise ValueError(
            f"sample_rgb must hold exactly 3 values, got {len(values)}"
        )
    nums = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(
                f"sample_rgb values must be numbers, got {sample_rgb!r}"
            )
        num = float(value)
        if not math.isfinite(num) or num < 0.0:
            raise ValueError(
                f"sample_rgb values must be finite and >= 0, got {sample_rgb!r}"
            )
        nums.append(num)
    r, g, b = nums
    if r == 0.0 and g == 0.0 and b == 0.0:
        raise ValueError("sample_rgb must not be all zeros")
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    return (luma / max(r, 1.0), luma / max(g, 1.0), luma / max(b, 1.0))


#: The most neutral points :func:`neutral_point_gains` accepts (issue #80).
MAX_NEUTRAL_POINTS = 4


def neutral_point_gains(samples) -> tuple:
    """(r, g, b) gains neutralising 1..4 sampled colours at once (issue #80).

    Each sample ``s_i`` has the target :func:`white_balance_gains` uses
    for one point: its own Rec.601 luma ``t_i``. Per channel ``c`` the
    gain minimises the squared error ``sum_i (gain_c * s'_ic - t_i)^2``
    with ``s'_ic = max(s_ic, 1)`` (the same floor ``white_balance_gains``
    divides by). Setting the derivative to zero gives

        gain_c = sum_i s'_ic * t_i / sum_i s'_ic ** 2
               = sum_i w_ic * (t_i / s'_ic) / sum_i w_ic,   w_ic = s'_ic ** 2

    i.e. a weighted mean of the one-point gains ``t_i / s'_ic``. With one
    sample the weights cancel and the gain IS ``t / max(s_c, 1)`` —
    exactly :func:`white_balance_gains`. That branch is taken literally
    (the function returns ``white_balance_gains(sample)``) so the
    one-point result is bit-identical, not merely equal up to rounding.
    Because each one-point gain lies in 0..255 (``t <= 255``,
    ``s' >= 1``), so does their weighted mean: the result always fits
    the ``neutral`` op's 0..255 bounds. When every sample carries the
    same per-channel cast (``s_ic = k_c * v_i``) all one-point gains
    agree and every sample renders exactly neutral.

    Raises ValueError on a non-sequence, a count outside 1..4, or any
    sample :func:`white_balance_gains` itself would reject (wrong
    length, non-numeric, negative, non-finite or all-zero).
    """
    try:
        items = list(samples)
    except TypeError:
        raise ValueError(
            f"samples must be a sequence of RGB samples, got {samples!r}"
        ) from None
    if not 1 <= len(items) <= MAX_NEUTRAL_POINTS:
        raise ValueError(
            f"samples must hold 1..{MAX_NEUTRAL_POINTS} RGB samples, got {len(items)}"
        )
    for item in items:
        white_balance_gains(item)  # the same validation, per sample
    items = [tuple(item) for item in items]
    if len(items) == 1:
        return white_balance_gains(items[0])
    gains = []
    for channel in range(3):
        numerator = 0.0
        denominator = 0.0
        for item in items:
            r, g, b = (float(value) for value in item)
            luma = 0.299 * r + 0.587 * g + 0.114 * b
            floored = max(float(item[channel]), 1.0)
            numerator += floored * luma
            denominator += floored * floored
        gains.append(min(255.0, max(0.0, numerator / denominator)))
    return tuple(gains)


def apply_white_balance(image, gains) -> Image:
    """Per-channel multiply by ``gains`` = (r, g, b) floats, clamped.

    Returns a new image; the input is never mutated or closed. On "L"
    input the luma-weighted gain is applied to the single channel.
    Raises ValueError on wrong-length, negative or non-numeric gains.
    """
    try:
        values = tuple(gains)
    except TypeError:
        raise ValueError(
            f"gains must be a 3-sequence of numbers, got {gains!r}"
        ) from None
    if len(values) != 3:
        raise ValueError(f"gains must hold exactly 3 values, got {len(values)}")
    nums = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"gains values must be numbers, got {gains!r}")
        num = float(value)
        if not math.isfinite(num) or num < 0.0:
            raise ValueError(
                f"gains values must be finite and >= 0, got {gains!r}"
            )
        nums.append(num)
    gain_r, gain_g, gain_b = nums
    if image.mode == "L":
        gain = 0.299 * gain_r + 0.587 * gain_g + 0.114 * gain_b
        return image.point(_gain_lut(gain))
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    r, g, b = rgb.split()
    return Image.merge(
        "RGB",
        (r.point(_gain_lut(gain_r)), g.point(_gain_lut(gain_g)), b.point(_gain_lut(gain_b))),
    )
