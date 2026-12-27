"""Edit op registry for the recipe engine (issue #71, PAR-01).

Every edit is an *op*: a module in this package that declares

- ``ID`` (the recipe's ``"op"`` value) and ``VERSION`` (the ``"v"`` value);
- ``LABEL``, the step name the preview window reports;
- ``PARAMS``, a tuple of :class:`studio.ops._schema.Param`;
- ``validate(params)``, which returns normalised params or raises ValueError;
- ``is_identity(params)``, True when the op is set to change nothing;
- ``apply_pil(image, params)``, which returns a NEW image and never
  touches its input;
- optionally ``lut(params)``, per-channel float LUTs for later fusion
  (PAR-02);
- optionally ``MEASUREMENT_ONLY = True`` for an op that only stores
  data and never renders (the ``densitometer``, issue #81):
  :func:`apply_ops`, :func:`step_labels` and :mod:`studio.render` skip
  it, so it is never a processing step (:func:`is_measurement_only`).
- optionally ``LEAVES_GREY_UNCHANGED = True``, a promise that the op
  returns a single-band ``"L"`` image unchanged at every setting. A
  16/48-bit render of a one-channel file skips such an op instead of
  falling back to 8 bits for want of a ``lut`` (issue #290). The recipe
  keeps the op either way.

An op that picks an engine at render time (``adaptive_contrast``'s
local contrast: venv CLAHE or the PIL fallback) calls
:func:`record_engine`; a renderer wraps its work in
:func:`recording_engines` to learn what ran (issue #85 review).

Ops run in :data:`CANONICAL_ORDER` (plan ``docs/plans/silverfast-parity.md``
§3.1, ADR-0011). Slots without a module yet are reserved for later
issues; output settings are the recipe's ``output`` block, not an op.

Version 1 of each op wraps the pre-recipe ``studio/adjust.py`` and
``studio/filmprofiles.py`` functions with no algorithm change; a golden
test (``tests/test_exposure_golden.py``) pins the output bytes. The one
recorded exception is issue #209 (River's decision, 2026-12-14), which
corrected the ``defect_repair``, ``grain`` and ``film_look`` v1 ops in
place as a one-off; the rule otherwise stands.

Adding a parameter (issue #305). An OPTIONAL parameter that is absent by
default keeps the op at version 1: ``validate_op`` rejects every version
but ``VERSION``, so a bump would stop all saved recipes loading (issue
#98's precedent). Any change to an op's existing output still needs a
new version. What an older build then does: a recipe that carries the
new parameter fails the older build's ``check_params`` with "unknown
parameter", an :class:`UnknownSettingError` (a plain ``ValueError``), so a
recipe shows "could not be read", not "saved by a newer version". Only an
op id or op version this build lacks raises :class:`NewerOpError` (issue
#159); an unknown parameter never does. The one exception is a preset
file: :func:`validate_ops` with ``unknown_settings_newer=True`` counts it
as newer, so it is listed, marked and backed up (issue #358). Recipes that leave the parameter out load everywhere. To add
one: leave it out of :data:`PARAMS`, have the op's ``validate`` take it
out of ``params`` before ``check_params``, check it only when present,
and keep it out of the result when absent (or default), as
``neutral.points`` does. Declared in ``PARAMS`` it would be written into
EVERY saved recipe, and older builds would reject them all. Declare it
only when that is wanted (it needs a default, and ``tests/test_ops.py``
then derives its invalid cases).

The ops call those functions through the module attribute at call time, so
tests can patch ``studio.adjust.X`` as before. The ``retouch`` op
(issue #96) has no pre-recipe function: it is a native op with a
custom ``validate`` (see ``studio/ops/retouch.py``). The
``densitometer`` op (issue #81) is measurement-only.

Issue: https://github.com/NRC2021/densilume/issues/71
"""

from ._engines import (  # noqa: F401 (re-exported)
    ENGINES_INFO_KEY,
    describe_engines,
    engine_notes,
    record_engine,
    recording_engines,
)
from ._schema import UnknownSettingError  # noqa: F401 (re-exported)
from . import (
    adaptive_contrast,
    color_balance,
    curves,
    defect_repair,
    descreen,
    densitometer,
    film_look,
    grain,
    invert,
    levels,
    neutral,
    noise_reduction,
    retouch,
    saturation,
    selective_color,
    sharpen,
    to_grey,
)

#: The fixed order ops run in. Film looks sit after neutral (white
#: balance) and before levels (owner decision, 2026-11-30). Retouch
#: strokes run right after defect repair (decision D1, issue #96), so
#: they act on raw scan pixels, before inversion and tone. Descreen
#: runs before both (issue #99): Smart Heal would take a print's
#: halftone dots for dust. The single
#: "color" slot of the first round is split into the colour group
#: (balance -> selective -> to grey -> saturation) for the tone/colour
#: milestone, and "densitometer" is measurement-only (PAR-14): its op
#: never renders. Slots without a module yet stay reserved.
CANONICAL_ORDER = (
    "geometry",
    "descreen",
    "defect_repair",
    "retouch",
    "invert",
    "neutral",
    "film_look",
    "levels",
    "curves",
    "color_balance",
    "selective_color",
    "to_grey",
    "saturation",
    "adaptive_contrast",
    "grain",
    "noise_reduction",
    "sharpen",
    "densitometer",
)

#: Implemented ops by ID, in :data:`CANONICAL_ORDER` (colour balance
#: after levels, saturation after the colour group, issue #82).
REGISTRY = {
    module.ID: module
    for module in (
        descreen,
        defect_repair,
        retouch,
        invert,
        neutral,
        film_look,
        levels,
        curves,
        color_balance,
        selective_color,
        to_grey,
        saturation,
        adaptive_contrast,
        grain,
        noise_reduction,
        sharpen,
        densitometer,
    )
}


class NewerOpError(ValueError):
    """An op this build does not implement: an op id it has no module for,
    or a version of a known op above the one it has (issue #159).

    A file written by a NEWER build looks like this, so it is told apart
    from a file that is simply broken. A ``ValueError``, so every caller
    that catches ``ValueError`` keeps working.
    """


def get(op_id):
    """The op module for ``op_id``; raises ValueError if there is none.

    A non-empty string with no module (a reserved slot or an id this build
    has never heard of) raises :class:`NewerOpError`; anything else that
    cannot be an op id raises a plain ``ValueError``.
    """
    module = REGISTRY.get(op_id) if isinstance(op_id, str) else None
    if module is not None:
        return module
    if op_id in CANONICAL_ORDER:
        raise NewerOpError(f"op {op_id!r} is a reserved slot, not implemented yet")
    if isinstance(op_id, str) and op_id:
        raise NewerOpError(f"unknown op {op_id!r}")
    raise ValueError(f"unknown op {op_id!r}")


def is_measurement_only(op_id):
    """True when ``op_id``'s op never renders (``MEASUREMENT_ONLY``, issue #81).

    Such an op only stores data in the recipe (the densitometer's pinned
    points): it is skipped by :func:`apply_ops`, :func:`step_labels` and
    :mod:`studio.render`. Raises ValueError for an unknown or reserved id.
    """
    return bool(getattr(get(op_id), "MEASUREMENT_ONLY", False))


def validate_op(op):
    """Validate one recipe op ``{"op": id, "v": version, **params}``.

    Returns a new normalised dict in the same flat shape, with every
    param present. Raises ValueError on a non-dict, an unknown or
    reserved op, a missing or wrong version, or bad params. An op id
    this build has no module for, or a version ABOVE the one it has,
    raises :class:`NewerOpError` (a ``ValueError``) and the params are
    not checked: a newer build may have changed them.
    """
    if not isinstance(op, dict):
        raise ValueError(f"an op must be a dict, got {op!r}")
    if "op" not in op:
        raise ValueError(f"op is missing its 'op' id: {op!r}")
    module = get(op["op"])
    if "v" not in op:
        raise ValueError(f"op {module.ID!r} is missing its version 'v'")
    version = op["v"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError(f"op {module.ID!r} version must be an int, got {version!r}")
    if version > module.VERSION:
        raise NewerOpError(
            f"op {module.ID!r} version {version} is newer than this build "
            f"supports (version {module.VERSION})"
        )
    if version != module.VERSION:
        raise ValueError(
            f"op {module.ID!r} version {version} is not supported "
            f"(this build has version {module.VERSION})"
        )
    params = {key: value for key, value in op.items() if key not in ("op", "v")}
    normalised = module.validate(params)
    return {"op": module.ID, "v": module.VERSION, **normalised}


def check_order(op_ids):
    """Raise ValueError unless ``op_ids`` follow :data:`CANONICAL_ORDER`.

    Each op may appear at most once, so the positions must strictly
    increase.
    """
    previous = None
    for op_id in op_ids:
        get(op_id)
        if previous is not None:
            if op_id == previous:
                raise ValueError(f"op {op_id!r} appears more than once")
            if CANONICAL_ORDER.index(op_id) < CANONICAL_ORDER.index(previous):
                raise ValueError(
                    f"op {op_id!r} must come before {previous!r} "
                    f"(canonical order: {', '.join(CANONICAL_ORDER)})"
                )
        previous = op_id


def validate_ops(ops, unknown_settings_newer=False):
    """Validate a whole ops list (each op, then the order); return it normalised.

    A newer op (:class:`NewerOpError`) is raised only when nothing else
    is wrong: every other op is still checked first, and so is the order
    of the ops this build knows. A broken op or a wrong order wins, so a
    ``NewerOpError`` means the newer ops are the ONLY problem (issue #159).

    By default an op that carries a setting this build does not declare
    raises :class:`UnknownSettingError`, a plain ``ValueError``: a recipe
    keeps reading it as "could not be read" (see "Adding a parameter"
    above). A caller that reads a file a newer build may have written, a
    preset, passes ``unknown_settings_newer=True``. Such an op is then
    checked WITHOUT its unknown settings, so a bad value for a setting this
    build knows, or a wrong order, still wins; when nothing else is wrong
    it counts as a newer op and raises :class:`NewerOpError` (issue #358).
    Only a top-level setting counts: an unknown key inside a setting's
    value stays an ordinary error.
    """
    if not isinstance(ops, (list, tuple)):
        raise ValueError(f"ops must be a list, got {ops!r}")
    checked = []
    newer = None
    for op in ops:
        try:
            checked.append(validate_op(op))
        except NewerOpError as exc:
            newer = newer or exc
        except UnknownSettingError as exc:
            if not unknown_settings_newer:
                raise
            known = {
                key: value for key, value in op.items() if str(key) not in exc.names
            }
            checked.append(validate_op(known))
            newer = newer or NewerOpError(str(exc))
    check_order([op["op"] for op in checked])
    if newer is not None:
        raise newer
    return checked


def step_labels(ops):
    """The step names ``ops`` would report, in order; raises ValueError.

    Measurement-only ops (issue #81) are not processing steps and are
    left out.
    """
    return [
        get(op["op"]).LABEL
        for op in validate_ops(ops)
        if not is_measurement_only(op["op"])
    ]


def apply_ops(image, ops):
    """Run ``ops`` on ``image`` in order; return ``(new_image, steps)``.

    Every op runs, even one set to its identity, and each returns a NEW
    image; the input is never mutated or closed. Everything is
    validated before the first op runs. With no ops the input image
    itself is returned with ``[]``, so callers write no file.
    Measurement-only ops (issue #81) are validated but skipped: they
    never run and report no step.
    """
    checked = validate_ops(ops)
    current = image
    steps = []
    for op in checked:
        module = get(op["op"])
        if is_measurement_only(module.ID):
            continue
        params = {key: value for key, value in op.items() if key not in ("op", "v")}
        current = module.apply_pil(current, params)
        steps.append(module.LABEL)
    return current, steps
