"""Recipe render engine with per-channel LUT fusion (issue #72, PAR-02).

``render`` is the one in-process path for recipes. Consecutive ops that
provide per-channel float LUTs are composed without rounding between ops;
Pillow applies the composed table and rounds only once at the 8-bit output.
Spatial ops and ops without a LUT break a run and use their ``apply_pil``
implementation unchanged.

``render_proxy`` bounds a preview before rendering. ``render_file`` writes an
8-bit TIFF with the recipe's canonical-JSON SHA-256 in ImageDescription. Its
result dictionary follows :func:`studio.depth.convert_depth`: failures are
reported, never raised, and overwriting the source is refused. Deeper render
outputs belong to PAR-06 and fail honestly in this build. Every output records
the dpi its source file records, and none when the source records none
(issue #353, read as #283 does).

The scan path (``studio.jobs.apply_exposure_adjustments``) is a
compatibility exception for an exposure that holds only its six original
settings: it feeds one op at a time through ``render`` so its historically
rounded 8-bit output remains byte-identical to the golden oracle. An
exposure with any other tool (issue #158), and every other multi-op
consumer, gets the fused path by calling ``render`` with the whole recipe.

Issue: https://github.com/NRC2021/densilume/issues/72
"""

import math
import os
import tempfile
from pathlib import Path

from PIL import Image

from . import icc
from . import ops as oplib
from .depth import narrow_to_8bit, recorded_dpi
from .recipe import SCHEMA, Recipe, recipe_hash

#: Single-band conversion used by the existing white-balance operation.
_LUMA_WEIGHTS = (0.299, 0.587, 0.114)


# ``recipe_hash`` is re-exported from ``studio.recipe`` (issue #74 owns the
# canonical definition; issue #72's render metadata uses the same one).


def render(image, recipe, upto=None):
    """Render a recipe in canonical order; return ``(image, step_labels)``.

    ``upto=0`` applies no ops (the before image), while ``upto=N`` applies
    exactly the first N ops. Measurement-only ops (the densitometer,
    issue #81) count towards ``upto`` but never run or report a step. Every op is validated before anything runs. The
    input is never mutated or closed; when no op runs it is returned itself,
    matching ``studio.ops.apply_ops``. Invalid images, recipes, op parameters,
    or ``upto`` values raise ValueError.
    """
    if not isinstance(image, Image.Image):
        raise ValueError(f"render needs a PIL image, got {image!r}")
    if not isinstance(recipe, Recipe):
        raise ValueError(f"render needs a Recipe, got {recipe!r}")
    checked = oplib.validate_ops(recipe.ops)
    if upto is None:
        count = len(checked)
    else:
        if isinstance(upto, bool) or not isinstance(upto, int):
            raise ValueError(f"upto must be an integer or None, got {upto!r}")
        if upto < 0 or upto > len(checked):
            raise ValueError(f"upto must be in 0..{len(checked)}, got {upto!r}")
        count = upto

    current = image
    steps = []
    lut_run = []

    def flush_lut_run():
        nonlocal current
        if not lut_run:
            return
        if len(lut_run) == 1:
            module, params = lut_run[0]
            current = module.apply_pil(current, params)
        else:
            current = _apply_lut_run(current, lut_run)
        lut_run.clear()

    for op in checked[:count]:
        module = oplib.get(op["op"])
        if oplib.is_measurement_only(module.ID):
            # Measurement-only ops (the densitometer, issue #81) never
            # render: no step, no pixels, and no break in a LUT run.
            continue
        params = {key: value for key, value in op.items() if key not in ("op", "v")}
        steps.append(module.LABEL)
        if _has_lut(module, params):
            lut_run.append((module, params))
        else:
            flush_lut_run()
            current = module.apply_pil(current, params)
    flush_lut_run()
    return current, steps


#: The long edge of a live-preview proxy (issue #73). The Edit pane renders
#: the full file instead when it is shown at pixel size (issue #98).
PROXY_MAX_EDGE = 1200


def _has_lut(module, params):
    """True when ``module`` renders ``params`` as per-channel float LUTs.

    An op whose settings are only sometimes 1-D says so with an optional
    ``has_lut(params)``: the black-and-white negative conversion mixes
    the channels to grey first (issue #92), so it runs on its own,
    outside a fused LUT run.
    """
    if not callable(getattr(module, "lut", None)):
        return False
    check = getattr(module, "has_lut", None)
    return bool(check(params)) if callable(check) else True


def render_proxy(image, recipe, max_edge=PROXY_MAX_EDGE):
    """Render a live-preview image bounded to ``max_edge`` pixels.

    The image is only reduced, never enlarged. Reduction happens on a new
    image before the recipe runs, so the source remains untouched.
    """
    return render(proxy_image(image, max_edge), recipe)[0]


def proxy_image(image, max_edge=1200):
    """The unrendered preview-size image :func:`render_proxy` starts from.

    ``image`` itself when it already fits, otherwise a NEW copy reduced
    to ``max_edge`` pixels on its long edge (never enlarged). The
    densitometer (issue #81) reads its "before" values from this, so
    they sit on the same pixel grid as the live render.
    """
    if not isinstance(image, Image.Image):
        raise ValueError(f"render_proxy needs a PIL image, got {image!r}")
    if isinstance(max_edge, bool) or not isinstance(max_edge, int) or max_edge < 1:
        raise ValueError(f"max_edge must be a positive integer, got {max_edge!r}")
    preview = image
    if max(image.size) > max_edge:
        preview = image.copy()
        preview.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
        _scale_dpi(preview, image)
    return preview


def _scale_dpi(reduced, original):
    """Give ``reduced`` the resolution it has as a copy of ``original``.

    A thumbnail keeps the original's ``dpi`` tag, but a 4800 px scan at
    1200 dpi reduced to 1200 px is 300 dpi. An op that works in physical
    units (``descreen``) reads the tag, so the preview must carry the
    scaled value to match the saved file (#99). No tag, no change. A
    resolution that is not a positive, finite number counts as none, so
    ``reduced`` gets no ``dpi``: a 0/0 or 1/0 tag from another program,
    which Pillow reads as NaN or cannot divide, never fails the preview
    (#371).
    """
    dpi = original.info.get("dpi")
    if not dpi or not original.size[0] or not original.size[1]:
        return
    sx = reduced.size[0] / original.size[0]
    sy = reduced.size[1] / original.size[1]
    try:
        if isinstance(dpi, (tuple, list)) and len(dpi) == 2:
            scaled = (float(dpi[0]) * sx, float(dpi[1]) * sy)
        else:
            scaled = (float(dpi) * sx, float(dpi) * sy)
    except (TypeError, ValueError, ZeroDivisionError):
        scaled = None
    if scaled is not None and all(math.isfinite(v) and v > 0 for v in scaled):
        reduced.info["dpi"] = scaled
    else:
        reduced.info.pop("dpi", None)


def _fused_luts(recipe, grey_source=False):
    """Compose every op in ``recipe`` into three unrounded 256-entry float LUTs.

    Only per-channel 1-D ops can be carried this way; a spatial or
    cross-channel op is named in the ValueError rather than silently dropped,
    because a high-bit render must never quietly lose part of the recipe.
    ``grey_source`` (a one-channel source staged as RGB) skips the ops that
    leave a grey image unchanged, as :func:`_lut_ops` explains.
    """
    luts = [module.lut(params) for module, params in _lut_ops(recipe, grey_source)]
    if not luts:
        return [[float(value) for value in range(256)] for _ in range(3)]
    return _compose_luts(luts)


def _fused_single_band_lut(recipe):
    """Compose ``recipe`` into one unrounded 256-entry LUT for an ``L`` source.

    Each op is reduced with the 8-bit engine's own single-band rule
    (:func:`_single_band_luts`), so a deep grey render of a grey source
    agrees with the 8-bit one, and an op whose channel tables disagree is
    refused here exactly as it is there (issue #156).
    """
    single = [
        _single_band_luts(module, params, module.lut(params))
        for module, params in _lut_ops(recipe, grey_source=True)
    ]
    if not single:
        return [float(value) for value in range(256)]
    return _compose_channel(single)


def _lut_ops(recipe, grey_source=False):
    """``(module, params)`` for every op, refusing any op without a LUT.

    With ``grey_source`` (the source is one grey channel), an op that
    declares ``LEAVES_GREY_UNCHANGED`` is skipped instead: the 8-bit engine
    returns an ``L`` image from it unchanged, so leaving it out renders the
    same picture, and it must not force the 8-bit fallback (issue #290).
    Every other op without a LUT is still refused, unless its settings
    change nothing (``is_identity``: a custom selective-colour hue that is
    picked but not used yet, issue #179), when there is nothing to carry.
    The recipe is not changed.
    """
    pairs = []
    for op in oplib.validate_ops(recipe.ops):
        module = oplib.get(op["op"])
        if oplib.is_measurement_only(module.ID):
            continue  # never renders (issue #81), so nothing to carry
        if grey_source and getattr(module, "LEAVES_GREY_UNCHANGED", False) is True:
            continue
        params = {key: value for key, value in op.items() if key not in ("op", "v")}
        if not callable(getattr(module, "lut", None)):
            if module.is_identity(params):
                continue
            raise ValueError(
                f"op {op['op']!r} is not a per-channel 1-D op and cannot be "
                "rendered at depth 16/48 yet; use depth '8' for this recipe"
            )
        pairs.append((module, params))
    return pairs


def _render_high_bit(source, target, recipe, depth, description, dpi=None):
    """Write a 16/48-bit TIFF through the filmscan venv; return a result dict.

    Raises :class:`studio.venv_worker.VenvWorkerError` when the venv is
    unavailable or the request fails, so ``render_file`` can report its PIL
    fallback honestly.

    The worker reads a plain 8-bit TIFF, so the source is normalised through
    a temporary copy first. The original is opened read-only and never
    written.

    Depth "16" is grey, and means what ``studio.depth``'s "16-gray" means: the
    8-bit render, then grey. A colour source is therefore staged as RGB with
    all three tables, and the worker converts to grey only after applying
    them (``grey_output``). Converting first and sending one table would drop
    every per-channel difference in the recipe (issue #156). An ``L`` source
    renders single-band, as the 8-bit engine does.

    ``dpi`` is the source's resolution (issue #353). The staged copy is
    saved with it, and the worker copies the staged copy's resolution into
    the deep file; None stages and writes none, as before.
    """
    from . import venv_worker

    with Image.open(source) as opened:
        # A 16-bit grey source is scaled to 8-bit, never clipped (#196).
        image = narrow_to_8bit(opened)
        one_channel = image.mode == "L"
        grey_source = depth == "16" and one_channel
        if grey_source:
            payload_luts = [_fused_single_band_lut(recipe)]
            mode = "L"
        else:
            # A one-channel source at depth 48 is staged as RGB, but it is
            # still grey: it gets the single-band table in all three
            # channels, as the 8-bit engine and the 16-bit grey save render
            # it, so white balance can't tint it (PR #364 review). Ops that
            # leave grey unchanged are skipped there too (#290).
            payload_luts = (
                [_fused_single_band_lut(recipe)] * 3
                if one_channel
                else _fused_luts(recipe)
            )
            mode = "RGB"
        handle, staging_name = tempfile.mkstemp(
            suffix=".tif", prefix="densilume-render-"
        )
        os.close(handle)
        staging = Path(staging_name)
        try:
            prepared = image if image.mode == mode else image.convert(mode)
            prepared.save(str(staging), format="TIFF", **_dpi_kwargs(dpi))
        except BaseException:
            _unlink_quietly(staging)
            raise
    extra = {"grey_output": True} if depth == "16" and not grey_source else {}
    try:
        return venv_worker.request(
            "render",
            input=str(staging),
            output=str(target),
            depth=depth,
            description=description,
            luts=payload_luts,
            **extra,
        )
    finally:
        _unlink_quietly(staging)


#: Why a grey render is neither converted nor given a profile (River's
#: decision on issue #108: greyscale files stay untagged, as since #205).
GREY_NOT_CONVERTED = (
    "The picture is greyscale: it keeps its grey values and gets no colour profile."
)


#: What ``render_file``'s ``colour`` holds before anything is done.
_EMPTY_REPORT = {
    "source_profile": None,
    "target_profile": None,
    "intent": None,
    "converted": False,
    "skip_reason": None,
}


def _wants_colour(recipe):
    """True when ``recipe`` asks for a working space or an output profile."""
    return recipe.colour["working"] != "srgb" or recipe.output["icc"] is not None


def _finish_colour(rendered, embedded, recipe):
    """``(image, profile bytes or None, report or None)`` for an 8-bit file.

    The last step of :func:`render_file` (issue #108), after every op:
    the numbers are converted to the recipe's ``output.icc``, and the
    file gets the profile that matches them. They are in the recipe's
    working space, or, while that is the default, in the profile the
    source file carries (``embedded``); without one they are sRGB.

    A recipe that asks for neither changes no pixel and has no report;
    the source's own profile then stays with the file whatever ops ran.
    A profile that can't be used is never swapped for another: the
    picture stays as rendered and the report's ``skip_reason`` says why.
    """
    if not icc.cms_available():
        # Nothing can be read or converted: the picture keeps what it has.
        if not _wants_colour(recipe):
            return rendered, embedded, None
        return rendered, embedded, {**_EMPTY_REPORT, "skip_reason": icc.NO_CMS_REASON}
    own = embedded if icc.matches_mode(rendered.mode, embedded) else None
    if not _wants_colour(recipe):
        return rendered, own, None
    working, target = recipe.colour["working"], recipe.output["icc"]
    report = {**_EMPTY_REPORT, "intent": recipe.colour["intent"]}
    if rendered.mode == "L":
        report["skip_reason"] = GREY_NOT_CONVERTED
        return rendered, own, report

    if working == "srgb" and own is not None:
        source, origin = own, "embedded"
    else:
        found = icc.get_profile(working)
        source, origin = found["bytes"], "working" if working != "srgb" else "assumed"
        if source is None:
            report["skip_reason"] = (
                f"{found['label']} was not found on this computer, so the file "
                "has no colour profile and was not converted"
            )
            return rendered, None, report
    report["source_profile"] = {"origin": origin, **icc.describe_profile(source)}
    if target is None:
        return rendered, source, report

    wanted = icc.get_profile(target)
    if wanted["bytes"] is None:
        report["skip_reason"] = (
            f"{wanted['label']} was not found on this computer, so the colours "
            "were not converted to it"
        )
        return rendered, source, report
    if not icc.is_same_profile(wanted["bytes"], source):
        try:
            rendered = icc.convert_image(
                rendered, source, wanted["bytes"], recipe.colour["intent"]
            )
        except ValueError as exc:
            report["skip_reason"] = f"The colours were not converted: {exc}"
            return rendered, source, report
        report["converted"] = True
    report["target_profile"] = {
        "choice": target, **icc.describe_profile(wanted["bytes"])
    }
    return rendered, wanted["bytes"], report


def _dpi_kwargs(dpi):
    """``save`` keywords for ``dpi`` (issue #353); empty for None."""
    return {"dpi": dpi} if dpi else {}


def _unlink_quietly(path):
    try:
        path.unlink()
    except OSError:
        pass


#: Recipe output-depth ids (``studio.depth.OUTPUT_DEPTHS``) this renderer
#: writes, mapped to its own depth names (issue #156).
_RECIPE_DEPTHS = {"16-gray": "16", "48-rgb": "48"}


def render_file(src, recipe, out, depth="8"):
    """Render ``src`` to a new TIFF; return a result dict, never raise.

    The result has the ``studio.depth.convert_depth`` keys plus ``steps`` and
    ``recipe_hash``. ``backend`` is ``"pil"`` for 8-bit output and ``"venv"``
    for 16/48-bit output, which is written by the persistent filmscan-venv
    worker. The source's file metadata is checked before and after, and an
    output naming the same file (including a symlink or resolved path alias)
    is refused before rendering.

    When the venv is unavailable, or a recipe carries an op the high-bit path
    cannot transport, the call falls back to the PIL 8-bit path and says so in
    the result: ``backend`` stays ``"pil"`` and ``error`` names the reason.
    Deeper output is never silently downgraded to 8-bit without a message.

    Deeper files are honest upconversions: capture is 8-bit (ADR-0006), and
    their ImageDescription says so next to the recipe hash.

    Every output, 8-bit, deep or fallback, records the dpi ``src`` records
    (:func:`studio.depth.recorded_dpi`, issue #353), and none when ``src``
    records none. Only the resolution tags depend on it: the pixels and the
    description are the same either way.

    The 8-bit file carries the colour profile its numbers are in (issue
    #108, :func:`_finish_colour`): converted to the recipe's
    ``output.icc`` when it has one. ``colour`` in the result says what
    was done (``source_profile``, ``target_profile``, ``intent``,
    ``converted``, ``skip_reason``), or is None when the recipe asks for
    nothing. A reason other than a grey picture is in ``error`` too. The
    worker can't convert, so a 48-bit render of a recipe that asks for a
    profile falls back to 8 bits and says so.

    ``engines`` is ``{op_id: engine}`` for every op that picked an engine at
    render time (``adaptive_contrast``'s local contrast: ``cv2-clahe`` or
    ``pil-usm``), and ``{}`` when none did. A non-empty one is also written
    into the ImageDescription, so the file itself says which engine made it
    (issue #85 review, option 3).
    """
    before = _snapshot(src)
    try:
        output_repr = str(out)
    except Exception:
        output_repr = "<unprintable output path>"
    result = {
        "success": False,
        "error": None,
        "depth": depth,
        "backend": None,
        "bits_per_sample": None,
        "output_path": output_repr,
        "input_unchanged": True,
        "steps": [],
        "recipe_hash": None,
        "engines": {},
        "colour": None,
    }

    def write_8bit(description, make_grey=False):
        """Render ``source`` at 8 bits to ``target`` and complete ``result``."""
        with Image.open(source) as image:
            embedded = image.info.get("icc_profile")
            rendered, result["steps"], result["engines"] = render_recording(
                narrow_to_8bit(image), recipe
            )
            if make_grey and rendered.mode != "L":
                # Depth 16 is grey: the fallback keeps that meaning,
                # converting after the render, never before it.
                rendered = rendered.convert("L")
            rendered, profile, result["colour"] = _finish_colour(
                rendered, embedded, recipe
            )
            rendered.save(
                str(target),
                format="TIFF",
                description=_with_engines(description, result["engines"]),
                icc_profile=profile,
                **_dpi_kwargs(dpi),
            )
        reason = (result["colour"] or {}).get("skip_reason")
        if reason and reason != GREY_NOT_CONVERTED:
            result["error"] = "; ".join(filter(None, (result["error"], reason)))
        result["success"] = True
        result["backend"] = "pil"
        result["bits_per_sample"] = 8

    try:
        # A recipe's output.depth uses studio.depth.OUTPUT_DEPTHS ids; the
        # two this renderer can write mean exactly its "16" and "48"
        # (issue #156). "64-rgba" has no render path and is refused below;
        # a future depth control must not offer it until one exists.
        depth = _RECIPE_DEPTHS.get(depth, depth)
        if depth not in ("8", "16", "48"):
            result["error"] = (
                f"render depth {result['depth']!r} is not supported; use '8', "
                "'16' / '16-gray' or '48' / '48-rgb'"
            )
            return result
        source = Path(src)
        target = Path(out)
        if not source.is_file():
            result["error"] = f"input file not found: {src}"
            return result
        if _same_file(source, target):
            result["error"] = (
                "output path would overwrite the original scan; "
                "choose a different output file"
            )
            return result

        digest = recipe_hash(recipe)
        result["recipe_hash"] = digest
        # The source's own resolution, or None when it records none (#353).
        dpi = recorded_dpi(source)
        parent = os.path.dirname(os.path.abspath(str(target)))
        if parent:
            os.makedirs(parent, exist_ok=True)

        short = f"Densilume Studio adjusted output; recipe {SCHEMA} sha256:{digest}"
        if depth == "8":
            write_8bit(short)
            return result

        description = (
            f"{short}. Capture is 8-bit; this deeper file is an upconversion."
        )
        try:
            if depth == "48" and _wants_colour(recipe):
                raise ValueError(
                    "a file with a chosen colour profile can only have 8 bits per channel"
                )
            remote = _render_high_bit(source, target, recipe, depth, description, dpi)
        except Exception as exc:
            # An honest fallback, never a silent downgrade: the caller is told
            # exactly why the deeper file was not written.
            result["error"] = (
                f"deep render unavailable ({exc}); writing the 8-bit path instead"
            )
            write_8bit(short, make_grey=depth == "16")
            return result

        result["success"] = True
        result["backend"] = "venv"
        result["bits_per_sample"] = remote.get("bits_per_sample")
        result["steps"] = oplib.step_labels(oplib.validate_ops(recipe.ops))
        return result
    except Exception as exc:
        result["success"] = False
        result["error"] = str(exc) or repr(exc)
        return result
    finally:
        result["input_unchanged"] = _snapshot(src) == before


def render_recording(image, recipe):
    """:func:`render` that also reports engines: ``(image, steps, engines)``.

    ``engines`` is ``{op_id: engine}`` for the ops that picked an engine at
    render time (see ``studio.ops.record_engine``); ``{}`` when none did.
    """
    with oplib.recording_engines() as engines:
        rendered, steps = render(image, recipe)
    return rendered, steps, dict(engines)


def _with_engines(description, engines):
    """``description`` naming ``engines`` when any op recorded one."""
    if not engines:
        return description
    return f"{description}; engines {oplib.describe_engines(engines)}"


# --- LUT composition -----------------------------------------------------


def _sample_lut(lut, value):
    """Linearly sample a 0..255 float LUT without rounding ``value``."""
    if value <= 0.0:
        return float(lut[0])
    if value >= 255.0:
        return float(lut[255])
    lower = int(value)
    fraction = value - lower
    return float(lut[lower]) * (1.0 - fraction) + float(lut[lower + 1]) * fraction


def _compose_channel(luts):
    """Compose one channel's float LUTs, with no intermediate rounding."""
    composed = []
    for value in range(256):
        current = float(value)
        for lut in luts:
            current = _sample_lut(lut, current)
        composed.append(current)
    return composed


def _compose_luts(luts):
    """Compose ``[op][channel][256]`` float LUTs into three 256-entry LUTs."""
    return [
        _compose_channel([op_luts[channel] for op_luts in luts])
        for channel in range(3)
    ]


def _single_band_luts(module, params, luts):
    """Turn one op's RGB tables into its existing single-band equivalent.

    Identical channel tables (levels, for example) need no special case.
    White balance weights the GAINS first and clamps the result, rather than
    weighting three already-clamped channel outputs; those operations differ
    when any channel saturates.
    """
    if len(luts) != 3 or any(len(lut) != 256 for lut in luts):
        raise ValueError("an op LUT must contain three 256-entry channels")
    if module.ID == "neutral":
        gains = params["gains"]
        gain = sum(weight * value for weight, value in zip(_LUMA_WEIGHTS, gains))
        return [min(255.0, max(0.0, value * gain)) for value in range(256)]
    if luts[0] == luts[1] == luts[2]:
        return list(luts[0])
    raise ValueError(f"op {module.ID!r} has no single-band float LUT")


def _rounded_lut(lut):
    """The single quantization at the fused run's 8-bit output."""
    return [min(255, max(0, int(round(value)))) for value in lut]


def _apply_lut_run(image, run):
    """Apply two or more ``(module, params)`` pairs as one Pillow point op."""
    op_luts = [module.lut(params) for module, params in run]
    if image.mode == "L":
        single_luts = [
            _single_band_luts(module, params, luts)
            for (module, params), luts in zip(run, op_luts)
        ]
        return image.point(_rounded_lut(_compose_channel(single_luts)))

    composed = _compose_luts(op_luts)
    table = [_rounded_lut(channel) for channel in composed]
    flattened = [value for channel in table for value in channel]
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    return rgb.point(flattened)


# --- File-result helpers -------------------------------------------------


def _snapshot(path):
    """The source's size and mtime, or None when they cannot be stated."""
    try:
        stat = os.stat(path)
        return (stat.st_size, stat.st_mtime)
    except Exception:
        return None


def _same_file(source, target):
    """True when two paths name the same file, including resolved aliases."""
    try:
        if source.exists() and target.exists() and os.path.samefile(source, target):
            return True
    except OSError:
        pass
    return os.path.realpath(source) == os.path.realpath(target)
