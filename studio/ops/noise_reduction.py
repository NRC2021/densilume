"""Edit op ``noise_reduction``: edge-preserving grain and noise reduction (issue #97).

Separate strengths for brightness noise (``luminance``) and colour noise
(``color``), plus ``detail`` -- how much of the original edge detail is
put back. The work happens in :func:`studio.denoise.denoise`: OpenCV
non-local means in the filmscan venv when it can run, otherwise the
existing median filter (the ``grain`` op's method), and the result says
which engine ran.

The two engines look different (the fallback softens edges and cannot
separate brightness from colour noise), so every render that runs
records its engine (``studio.ops.record_engine``, issue #85's engine
log): the panel note names the engine the live preview really used, a
saved file's TIFF description and a raw archive's fingerprint record
it, and :data:`ENGINE_NOTES` gives the sentence a save message shows
when the fallback ran. The ``grain`` op v1 is unchanged and stays for
old recipes.

Issue: https://github.com/NRC2021/densilume/issues/97
"""

from .. import adjust, denoise
from ._engines import record_engine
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

#: What a save message says about an engine when it ran
#: (``studio.ops.engine_notes``). Only the weaker engine needs saying: a
#: render that got the engine it asked for has nothing to report. A fixed
#: sentence, because the engine log holds the engine, not the reason.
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

    At identity the image is a plain copy in the work mode ("L" or
    "RGB"; any other mode comes back as RGB, as when active, issue
    #239), nothing runs (``engine`` None) and nothing is recorded.
    Otherwise the engine that ran is recorded
    (``studio.ops.record_engine``). Raises ValueError on invalid params;
    never on a venv failure.
    """
    p = validate(params)
    if p["luminance"] == 0.0 and p["color"] == 0.0:
        return {
            "image": adjust._work_copy(image),
            "engine": None,
            "reason": None,
            "note": None,
        }
    result = denoise.denoise(image, p["luminance"], p["color"], p["detail"])
    record_engine(ID, result["engine"])
    return result


def apply_pil(image, params):
    """The op on a NEW image; the input is untouched."""
    return render(image, params)["image"]
