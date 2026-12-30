"""Edit op ``neutral``: per-channel white balance gains (issues #71, #80).

Wraps :func:`studio.adjust.apply_white_balance` unchanged. Gains come
from the preview window's grey pipette (``adjust.white_balance_gains``)
or, since issue #80 (PAR-13), from 1–4 picked neutral points
(``adjust.neutral_point_gains``); both never exceed 255.

Issue #80 adds ONE optional, purely additive param, ``points``: a list
of 1–4 dicts ``{"x": fx, "y": fy, "rgb": [r, g, b]}``.

- ``x``/``y`` are normalised image coordinates (decision D2 of the
  ``retouch`` op): fractions of the width and height in 0..1, so a
  marker lands on the same spot at proxy and full resolution;
- ``rgb`` is the colour sampled there at pick time (a small box mean
  of the image as THIS op sees it — the source rendered through the
  recipe ops before ``neutral``; :mod:`studio.pipettes`), each value
  in 0..255 and not all zero.

``points`` NEVER affects pixels: rendering uses ``gains`` exactly as
v1, and the points only record where the markers are so the UI can
show, move and remove them (and recompute ``gains`` when it does).
``VERSION`` stays **1** (decision P4, as for ``levels``): ``validate_op``
rejects any version other than ``VERSION``, so a bump would break every
saved recipe. ``points`` is deliberately NOT declared in :data:`PARAMS`
(``tests/test_ops.py`` derives invalid cases from ``PARAMS``) and an
absent ``points`` stays absent from :func:`validate`'s result, so a
recipe without points normalises — and hashes — exactly as before.

Issue #318 adds a second optional, purely additive param,
``points_box_mm``: ``[left, top, width, height]``, the box the
``points`` are fractions of, in mm on the scanner bed (the Preview
window's exposure box when the settings were saved). It lets Load
Settings from Capture put each marker back on the spot of film it was
picked from after the box moved (:func:`studio.pipettes.remap_points`).
It is only valid next to ``points``, never affects pixels, is not in
:data:`PARAMS`, and an absent box stays absent, exactly like
``points``; ``VERSION`` stays 1.

Issue: https://github.com/NRC2021/densilume/issues/71
Issue: https://github.com/NRC2021/densilume/issues/80
Issue: https://github.com/NRC2021/densilume/issues/318
"""

from .. import adjust
from ._schema import Param, check_params

ID = "neutral"
VERSION = 1
LABEL = "white balance"
PARAMS = (Param("gains", "number3", 0.0, 255.0, (1.0, 1.0, 1.0)),)

#: The optional, additive points param (issue #80) and its limit.
POINTS_PARAM = "points"
MAX_POINTS = adjust.MAX_NEUTRAL_POINTS
_POINT_KEYS = ("x", "y", "rgb")

#: The optional, additive box the points belong to (issue #318).
POINTS_BOX_PARAM = "points_box_mm"


def _check_point(point, index):
    """One normalised point dict; raises ValueError naming it."""
    name = f"{ID}.{POINTS_PARAM}[{index}]"
    if not isinstance(point, dict):
        raise ValueError(f"{name} must be a dict with x, y and rgb, got {point!r}")
    unknown = sorted(str(key) for key in point if key not in _POINT_KEYS)
    if unknown:
        raise ValueError(f"{name} has unknown key(s): {', '.join(unknown)}")
    missing = [key for key in _POINT_KEYS if key not in point]
    if missing:
        raise ValueError(f"{name} is missing key(s): {', '.join(missing)}")
    x = adjust._number(point["x"], f"{name}.x", 0.0, 1.0)
    y = adjust._number(point["y"], f"{name}.y", 0.0, 1.0)
    rgb = point["rgb"]
    if not isinstance(rgb, (list, tuple)) or len(rgb) != 3:
        raise ValueError(f"{name}.rgb must be a list of 3 numbers, got {rgb!r}")
    values = [adjust._number(value, f"{name}.rgb", 0.0, 255.0) for value in rgb]
    if values == [0.0, 0.0, 0.0]:
        raise ValueError(f"{name}.rgb must not be all zeros (black is not a neutral)")
    return {"x": x, "y": y, "rgb": values}


def _check_points(value):
    """The normalised ``points`` list; raises ValueError naming ``neutral.points``."""
    name = f"{ID}.{POINTS_PARAM}"
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{name} must be a list of 1..{MAX_POINTS} points, got {value!r}")
    if not 1 <= len(value) <= MAX_POINTS:
        raise ValueError(f"{name} must hold 1..{MAX_POINTS} points, got {len(value)}")
    return [_check_point(point, index) for index, point in enumerate(value)]


def check_box(value, name):
    """``(left, top, width, height)`` floats with a positive size; ValueError naming ``name``.

    Every value must be a finite number (not a bool); ``width`` and
    ``height`` must be above 0. Shared with :func:`studio.pipettes.remap_points`.
    """
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError(f"{name} must be (left, top, width, height), got {value!r}")
    inf = float("inf")
    left, top = (adjust._number(v, name, -inf, inf) for v in value[:2])
    width, height = (adjust._number(v, name, 0.0, inf) for v in value[2:])
    if width <= 0.0 or height <= 0.0:
        raise ValueError(f"{name} must have a positive width and height, got {value!r}")
    return left, top, width, height


def validate(params):
    """Normalised params; raises ValueError.

    ``gains`` is checked exactly as in v1. A present ``points`` is
    validated by :func:`_check_points`, and a present ``points_box_mm``
    (only valid with ``points``, issue #318) by :func:`check_box`; an
    absent one stays absent, so ``validate({"gains": g})`` still returns
    exactly ``{"gains": [...]}``.
    """
    if not isinstance(params, dict):
        raise ValueError(f"{ID} params must be a dict, got {params!r}")
    optional = (POINTS_PARAM, POINTS_BOX_PARAM)
    rest = {key: value for key, value in params.items() if key not in optional}
    p = check_params(ID, rest, PARAMS)
    if POINTS_PARAM in params:
        p[POINTS_PARAM] = _check_points(params[POINTS_PARAM])
    if POINTS_BOX_PARAM in params:
        name = f"{ID}.{POINTS_BOX_PARAM}"
        if POINTS_PARAM not in params:
            raise ValueError(f"{name} needs {ID}.{POINTS_PARAM}: it is the box they belong to")
        p[POINTS_BOX_PARAM] = list(check_box(params[POINTS_BOX_PARAM], name))
    return p


def is_identity(params):
    """True when every gain is exactly 1 (points never change pixels)."""
    return validate(params)["gains"] == [1.0, 1.0, 1.0]


def apply_pil(image, params):
    """``adjust.apply_white_balance`` on a NEW image; the input is untouched."""
    p = validate(params)
    return adjust.apply_white_balance(image, p["gains"])


def lut(params):
    """Per-channel float LUTs ``[r, g, b]``, 256 entries each, in 0..255.

    Unrounded, for later LUT fusion (PAR-02). Rounding each entry gives
    exactly the integer LUT :func:`apply_pil` uses on RGB input.
    """
    p = validate(params)
    return [[min(255.0, max(0.0, v * gain)) for v in range(256)] for gain in p["gains"]]
