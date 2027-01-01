"""Edit op ``sharpen``: unsharp mask (issues #71, #98).

v1 wraps :func:`studio.adjust.unsharp_mask` and exposes ``amount``;
radius (2.0) and threshold (3) are the defaults the preview window has
always used.

Issue #98 adds three OPTIONAL params, validated by :func:`validate`
and deliberately not declared in :data:`PARAMS` (the same decision as
the per-channel ``levels`` overrides, #77 decision P4):

- ``radius``: 0.1..100 pixels of the image being rendered (default 2.0);
- ``threshold``: whole 0..255, the smallest contrast that gets
  sharpened (default 3);
- ``mode``: ``"rgb"`` sharpens every channel (the v1 behaviour, the
  default) and ``"luminance"`` sharpens brightness only
  (:func:`studio.adjust.unsharp_mask_luminance`), so edges pick up no
  colour fringes.

``VERSION`` stays **1** (River, 2026-12-21): ``validate_op`` rejects any
version other than ``VERSION``, so a bump would stop every saved
recipe loading. An absent param means its default and stays absent from
the validated result, so an amount-only op is exactly v1 — the same
output bytes and the same ``adjust.unsharp_mask(image, amount=...)``
call — and ``tests/test_exposure_golden.py`` stays untouched.

:data:`PRESETS` are the Sharpen tool's starting points (River,
2026-12-21), all brightness-only. A ``Web`` preset (0.6, 0.5, 2) was
dropped on 2026-12-22 (River): its 0.5-pixel radius shows only on a
picture already shrunk for the web, and Lumenosity sharpens the
full-size scan. It comes back with output size (issue #101).

Issue: https://github.com/NRC2021/densilume/issues/71
Issue: https://github.com/NRC2021/densilume/issues/98
"""

from .. import adjust
from ._schema import Param, check_params

ID = "sharpen"
VERSION = 1
LABEL = "sharpen"
PARAMS = (Param("amount", "number", 0.0, 10.0, 0.0),)

MODE_RGB = "rgb"
MODE_LUMINANCE = "luminance"
MODES = (MODE_RGB, MODE_LUMINANCE)

#: The optional issue #98 params, with the defaults an absent key means.
#: Not in :data:`PARAMS` (see the module docstring).
DETAIL_PARAMS = (
    Param("radius", "number", 0.1, 100.0, 2.0),
    Param("threshold", "int", 0, 255, 3),
    Param("mode", "choice", None, None, MODE_RGB, lambda: MODES),
)
DETAIL_KEYS = tuple(param.name for param in DETAIL_PARAMS)
DETAIL_DEFAULTS = {param.name: param.default for param in DETAIL_PARAMS}

#: Named starting points (River, 2026-12-21), in the order the tool
#: lists them: full params for each, brightness-only. No ``Web`` preset
#: until output size (issue #101); see the module docstring.
PRESETS = (
    ("Scan default", {"amount": 0.8, "radius": 1.0, "threshold": 3, "mode": MODE_LUMINANCE}),
    ("Print", {"amount": 1.5, "radius": 2.0, "threshold": 2, "mode": MODE_LUMINANCE}),
)


def validate(params):
    """Normalised params; raises ValueError.

    ``amount`` is checked exactly as in v1. A present ``radius``,
    ``threshold`` or ``mode`` is validated and kept; an absent one stays
    absent, so ``validate({"amount": 1})`` is still ``{"amount": 1.0}``.
    """
    if not isinstance(params, dict):
        raise ValueError(f"{ID} params must be a dict, got {params!r}")
    base = {key: value for key, value in params.items() if key not in DETAIL_KEYS}
    p = check_params(ID, base, PARAMS)
    given = [param for param in DETAIL_PARAMS if param.name in params]
    if given:
        p.update(check_params(ID, {param.name: params[param.name] for param in given}, given))
    return p


def detail(params):
    """``{"radius", "threshold", "mode"}`` in force for ``params`` (defaults filled)."""
    p = validate(params)
    return {key: p.get(key, DETAIL_DEFAULTS[key]) for key in DETAIL_KEYS}


def has_detail(params):
    """True when ``params`` sets a radius, threshold or mode other than v1's."""
    return detail(params) != DETAIL_DEFAULTS


def is_identity(params):
    """True at amount 0, whatever the radius, threshold or mode."""
    return validate(params)["amount"] == 0.0


def apply_pil(image, params):
    """Unsharp mask on a NEW image; the input is untouched.

    An amount-only op makes exactly the v1 call; otherwise the radius,
    threshold and mode in force are passed on.
    """
    p = validate(params)
    if not any(key in p for key in DETAIL_KEYS):
        return adjust.unsharp_mask(image, amount=p["amount"])
    d = detail(p)
    if d["mode"] == MODE_LUMINANCE:
        return adjust.unsharp_mask_luminance(
            image, radius=d["radius"], amount=p["amount"], threshold=d["threshold"]
        )
    return adjust.unsharp_mask(
        image, radius=d["radius"], amount=p["amount"], threshold=d["threshold"]
    )
