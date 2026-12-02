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
outputs belong to PAR-06 and fail honestly in this build.

The preview window's existing exposure path is a compatibility exception:
it feeds one op at a time through ``render`` so its historically rounded
8-bit output remains byte-identical to the golden oracle. New multi-op
consumers get the fused path by calling ``render`` with the whole recipe.

Issue: https://github.com/NRC2021/densilume/issues/72
"""

import hashlib
import json
import os
from pathlib import Path

from PIL import Image

from . import ops as oplib
from .recipe import SCHEMA, Recipe

#: Single-band conversion used by the existing white-balance operation.
_LUMA_WEIGHTS = (0.299, 0.587, 0.114)


def recipe_hash(recipe):
    """SHA-256 of a recipe's canonical JSON, as lowercase hexadecimal.

    This is the shared definition used by render metadata and export
    manifests: sorted keys, compact separators, UTF-8, and no ASCII escaping.
    Raises ValueError when ``recipe`` is not a :class:`studio.recipe.Recipe`.
    """
    if not isinstance(recipe, Recipe):
        raise ValueError(f"recipe_hash needs a Recipe, got {recipe!r}")
    text = json.dumps(
        recipe.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def render(image, recipe, upto=None):
    """Render a recipe in canonical order; return ``(image, step_labels)``.

    ``upto=0`` applies no ops (the before image), while ``upto=N`` applies
    exactly the first N ops. Every op is validated before anything runs. The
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
        params = {key: value for key, value in op.items() if key not in ("op", "v")}
        steps.append(module.LABEL)
        if callable(getattr(module, "lut", None)):
            lut_run.append((module, params))
        else:
            flush_lut_run()
            current = module.apply_pil(current, params)
    flush_lut_run()
    return current, steps


def render_proxy(image, recipe, max_edge=1200):
    """Render a live-preview image bounded to ``max_edge`` pixels.

    The image is only reduced, never enlarged. Reduction happens on a new
    image before the recipe runs, so the source remains untouched.
    """
    if not isinstance(image, Image.Image):
        raise ValueError(f"render_proxy needs a PIL image, got {image!r}")
    if isinstance(max_edge, bool) or not isinstance(max_edge, int) or max_edge < 1:
        raise ValueError(f"max_edge must be a positive integer, got {max_edge!r}")
    preview = image
    if max(image.size) > max_edge:
        preview = image.copy()
        preview.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
    return render(preview, recipe)[0]


def render_file(src, recipe, out, depth="8"):
    """Render ``src`` to a new 8-bit TIFF; return a result dict, never raise.

    The result has the ``studio.depth.convert_depth`` keys plus ``steps`` and
    ``recipe_hash``. ``backend`` is ``"pil"`` on success. The source's file
    metadata is checked before and after, and an output naming the same file
    (including a symlink or resolved path alias) is refused before rendering.
    Other depths are an honest failure until PAR-06 implements them.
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
    }
    try:
        if depth != "8":
            result["error"] = (
                f"render depth {depth!r} is not available yet; "
                "this build writes 8-bit TIFF only (deeper output is PAR-06)"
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
        description = (
            f"Densilume Studio adjusted output; recipe {SCHEMA} sha256:{digest}"
        )
        parent = os.path.dirname(os.path.abspath(str(target)))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with Image.open(source) as image:
            rendered, steps = render(image, recipe)
            result["steps"] = steps
            rendered.save(str(target), format="TIFF", description=description)

        result["success"] = True
        result["backend"] = "pil"
        result["bits_per_sample"] = 8
        return result
    except Exception as exc:
        result["success"] = False
        result["error"] = str(exc) or repr(exc)
        return result
    finally:
        result["input_unchanged"] = _snapshot(src) == before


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
