"""Edit op ``noise_reduction``: edge-preserving grain and noise reduction (issue #97).

Separate strengths for brightness noise (``luminance``) and colour noise
(``color``), plus ``detail`` -- how much of the original edge detail is
put back. The work happens in :func:`studio.denoise.denoise`: OpenCV
non-local means in the filmscan venv when it can run, otherwise the
existing median filter (the ``grain`` op's method), and the result says
which engine ran.

The two engines look different (the fallback softens edges and cannot
separate brightness from colour noise), so :data:`ENGINE_NOTES` maps the
fallback engine to the sentence the UI shows when it ran. The ``grain``
op v1 is unchanged and stays for old recipes.

Issue: https://github.com/NRC2021/densilume/issues/97
"""

from .. import denoise
from ._schema import Param, check_params

ID = "noise_reduction"
VERSION = 1
LABEL = "noise reduction"
PARAMS = (
    Param("luminance", "number", 0.0, 100.0, 0.0),
    Param("color", "number", 0.0, 100.0, 0.0),
    Param("detail", "number", 0.0, 100.0, 50.0),
)

#: The engines the op can render with (``studio.denoise``).
ENGINE_NLM = denoise.ENGINE_NLM
ENGINE_MEDIAN = denoise.ENGINE_MEDIAN

#: What the UI says about an engine when it ran. Only the weaker engine
#: needs saying: a render that got the engine it asked for has nothing to
#: report. The reason is filled in from the render's result.
ENGINE_NOTES = {ENGINE_MEDIAN: denoise.ENGINE_MEDIAN_NOTE}


def validate(params):
    """Normalised params; raises ValueError."""
    return check_params(ID, params, PARAMS)


def is_identity(params):
    """True when both strengths are 0 (``detail`` alone changes nothing)."""
    p = validate(params)
    return p["luminance"] == 0.0 and p["color"] == 0.0


def render(image, params):
    """Run the op; returns :func:`studio.denoise.denoise`'s result dict.

    At identity the image is a plain copy and nothing runs (``engine``
    None). Raises ValueError on invalid params; never on a venv failure.
    """
    p = validate(params)
    if p["luminance"] == 0.0 and p["color"] == 0.0:
        return {"image": image.copy(), "engine": None, "reason": None, "note": None}
    return denoise.denoise(image, p["luminance"], p["color"], p["detail"])


def apply_pil(image, params):
    """The op on a NEW image; the input is untouched."""
    return render(image, params)["image"]
