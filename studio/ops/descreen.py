"""Edit op ``descreen``: remove the printing screen from a printed original (issue #99).

A photo scanned from a magazine or a book carries the halftone screen the
page was printed with. Where the screen's period is close to the scan's
pixel size it shows up as moiré. Pick the print's screen frequency in
lines per inch (``lpi``) and the scan's resolution (``dpi``); the screen's
period in pixels is ``dpi / lpi``, and the op low-passes at that period
(a Gaussian blur whose standard deviation is :data:`SIGMA_PERIOD_FRACTION`
of it, which removes at least 80% of the energy at the screen frequency
and far more at its harmonics). ``resharpen`` then gives back a touch of
edge crispness with an unsharp mask as wide as the blur.

This is a plain low-pass in the app process, in pixels of the image the op
is given: ``dpi`` must be that image's resolution. It cannot undo a
screen the scan has under-sampled (an ``lpi`` above ``dpi / 4`` or so), and
a reduced preview copy shows a different pattern than the full image, so
judge the result at 100%. An FFT notch filter in the venv is the stretch
goal (plan §4) and not part of version 1.

``lpi`` 0 is "off": the op returns an untouched copy.

Issue: https://github.com/NRC2021/densilume/issues/99
"""

from PIL import ImageFilter

from .. import adjust
from ._schema import Param, check_params

ID = "descreen"
VERSION = 1
LABEL = "descreen"

#: Common screen frequencies (lines per inch), for a picker. Any whole
#: number from :data:`LPI_MIN` to :data:`LPI_MAX` is accepted.
LPI_PRESETS = (65, 85, 100, 120, 133, 150, 175, 200)
LPI_MIN, LPI_MAX = 65, 200

#: The Gaussian's standard deviation, as a fraction of the screen period.
SIGMA_PERIOD_FRACTION = 0.4

#: Most re-sharpening ``resharpen`` 1.0 applies (unsharp-mask percent).
MAX_RESHARPEN_PERCENT = 150

PARAMS = (
    Param("lpi", "int", 0, LPI_MAX, 0),
    Param("dpi", "int", 72, 4800, 400),
    Param("resharpen", "number", 0.0, 1.0, 0.0),
)


def validate(params):
    """Normalised params; raises ValueError.

    ``lpi`` is 0 (off) or a whole number from 65 to 200.
    """
    checked = check_params(ID, params, PARAMS)
    if checked["lpi"] and not LPI_MIN <= checked["lpi"] <= LPI_MAX:
        raise ValueError(
            f"{ID}.lpi must be 0 (off) or between {LPI_MIN} and {LPI_MAX}, "
            f"got {checked['lpi']!r}"
        )
    return checked


def is_identity(params):
    """True at ``lpi`` 0."""
    return validate(params)["lpi"] == 0


def screen_period_px(lpi, dpi):
    """The screen's period in pixels: ``dpi / lpi``."""
    if not lpi:
        raise ValueError("a screen period needs an lpi above 0")
    return dpi / lpi


def blur_sigma(lpi, dpi):
    """The low-pass's standard deviation in pixels for this screen and scan."""
    return SIGMA_PERIOD_FRACTION * screen_period_px(lpi, dpi)


def apply_pil(image, params):
    """Low-pass at the screen period on a NEW image; the input is untouched."""
    p = validate(params)
    work = adjust._work_copy(image)
    if p["lpi"] == 0:
        return work
    sigma = max(0.1, blur_sigma(p["lpi"], p["dpi"]))
    soft = work.filter(ImageFilter.GaussianBlur(radius=sigma))
    percent = int(round(p["resharpen"] * MAX_RESHARPEN_PERCENT))
    if percent == 0:
        return soft
    return soft.filter(
        ImageFilter.UnsharpMask(radius=max(0.1, sigma), percent=percent, threshold=0)
    )
