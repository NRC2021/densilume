"""Parameter schema shared by every edit op (issue #71, PAR-01).

Each op module declares ``PARAMS``, a tuple of :class:`Param`, and
validates with :func:`check_params`. Validation follows the
``studio/adjust.py`` contract: bools are not numbers, non-finite
values are rejected and every failure raises ValueError naming
``<op_id>.<param>``.

Kinds:

- ``"int"``: a whole number in ``lo..hi`` (``10.0`` normalises to ``10``);
- ``"number"``: a number in ``lo..hi``, normalised to float;
- ``"number3"``: a list or tuple of exactly 3 numbers, each in ``lo..hi``,
  normalised to a list of 3 floats;
- ``"choice"``: a string in ``choices()`` (a zero-argument callable, so
  the vocabulary is read from its owning module at call time);
- ``"bool"``: exactly ``True`` or ``False``. Bool is a subclass of int,
  so the check is ``isinstance(value, bool)`` and nothing looser;
- ``"points"``: a list of ``lo..hi`` points -- ``lo``/``hi`` bound the
  ENTRY COUNT, and ``hi`` may be ``None`` for "no upper bound". Each
  point is a list or tuple of finite numbers (bools are not numbers
  here), normalised to a list of lists of floats. Per-point length and
  value ranges stay with the op's own ``validate``.

Issue: https://github.com/NRC2021/densilume/issues/71
"""

import math
from collections import namedtuple

from .. import adjust

class UnknownSettingError(ValueError):
    """An op carries a top-level setting this build does not declare.

    A plain ``ValueError`` to every caller that does not care, with the
    message unchanged since before issue #358. ``names`` lists the unknown
    settings, so a caller that treats a file from a newer build as "newer"
    (:func:`studio.ops.validate_ops` with ``unknown_settings_newer``) can
    take them out and check that nothing else is wrong.
    """

    def __init__(self, message, names):
        super().__init__(message)
        self.names = list(names)


#: One declared op parameter. ``lo``/``hi`` are unused for "choice";
#: ``choices`` is used only by "choice".
Param = namedtuple("Param", "name kind lo hi default choices", defaults=(None,))


def check_params(op_id, params, schema):
    """Validate ``params`` (a dict) against ``schema``; return a new dict.

    Missing keys take their declared default; unknown keys raise
    :class:`UnknownSettingError` (a ValueError). The result holds every schema key, in schema order,
    with normalised values. The input dict is never mutated.
    """
    if not isinstance(params, dict):
        raise ValueError(f"{op_id} params must be a dict, got {params!r}")
    known = {param.name for param in schema}
    unknown = sorted(str(key) for key in params if key not in known)
    if unknown:
        raise UnknownSettingError(
            f"{op_id} has unknown parameter(s): {', '.join(unknown)}", unknown
        )
    result = {}
    for param in schema:
        value = params.get(param.name, param.default)
        result[param.name] = _check_value(f"{op_id}.{param.name}", param, value)
    return result


def _check_value(name, param, value):
    if param.kind == "int":
        return adjust._integer(value, name, param.lo, param.hi)
    if param.kind == "number":
        return adjust._number(value, name, param.lo, param.hi)
    if param.kind == "number3":
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise ValueError(f"{name} must be a list of 3 numbers, got {value!r}")
        return [adjust._number(item, name, param.lo, param.hi) for item in value]
    if param.kind == "choice":
        options = param.choices()
        if not isinstance(value, str) or value not in options:
            raise ValueError(
                f"{name} must be one of {', '.join(options)}; got {value!r}"
            )
        return value
    if param.kind == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{name} must be a bool, got {value!r}")
        return value
    if param.kind == "points":
        return _check_points(name, param, value)
    raise ValueError(f"{name} has an unknown parameter kind {param.kind!r}")


def _check_points(name, param, value):
    """Validate a "points" value; return it as a list of lists of floats.

    ``param.lo``/``param.hi`` bound how many points are allowed
    (``hi`` may be ``None`` for "no upper bound"). Each point must be a
    list or tuple of finite numbers -- bools are not numbers here -- and
    per-point length and value ranges stay with the op's own
    ``validate``.
    """
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of points, got {value!r}")
    lo = 0 if param.lo is None else param.lo
    if len(value) < lo or (param.hi is not None and len(value) > param.hi):
        bound = "any number of" if param.hi is None else f"at most {param.hi}"
        raise ValueError(
            f"{name} must hold at least {lo} and {bound} points, got {len(value)}"
        )
    points = []
    for entry in value:
        if not isinstance(entry, (list, tuple)):
            raise ValueError(f"{name} points must be lists of numbers, got {entry!r}")
        row = []
        for item in entry:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise ValueError(f"{name} points must be numbers, got {item!r}")
            try:
                number = float(item)
            except OverflowError:
                # An int too large for a float (issue #200).
                raise ValueError(f"{name} points must be finite, got {item!r}") from None
            if not math.isfinite(number):
                raise ValueError(f"{name} points must be finite, got {item!r}")
            row.append(number)
        points.append(row)
    return points
