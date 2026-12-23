"""Edit op ``descreen``: remove the printing screen from a printed original (issue #99).

A photo scanned from a magazine or a book carries the halftone screen the
page was printed with. Where the screen's period is close to the scan's
pixel size it shows up as moiré. Pick the print's screen frequency in
lines per inch (``lpi``). The op reads the picture's own resolution (its
``dpi`` tag); the screen's period in pixels is ``dpi / lpi``, and the op
low-passes at that period (a Gaussian blur whose standard deviation is
:data:`SIGMA_PERIOD_FRACTION` of it, which removes at least 80% of the
energy at the screen frequency itself and far more at its harmonics).
``resharpen`` then gives back a touch of edge crispness with an unsharp
mask as wide as the blur.

Only ``lpi`` is stored, because it belongs to the print, not to one scan:
the same step pasted onto a 1200 dpi and a 2400 dpi scan of the page
removes the screen from both. The resolution comes from the picture the op
is given. ``studio.render.render_proxy`` scales the ``dpi`` tag of the
reduced copy it makes, so the live preview blurs by the same physical
distance as the saved file (Luz's review of PR #294).

A picture with no resolution tag cannot place the screen, so the op leaves
it unchanged; :func:`picture_dpi` returns ``None`` for it, for the panel
tool to say so. The op cannot undo a screen the scan has under-sampled (an
``lpi`` above about ``dpi / 2``); between ``dpi / 4`` and ``dpi / 2`` it
still removes the screen, but less predictably. An FFT notch filter in the
venv is the stretch goal (plan §4) and not part of version 1.

It runs straight after geometry and before Smart Heal (``defect_repair``),
which would otherwise take the printed dots for dust.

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


def picture_dpi(image):
    """The picture's resolution in dots per inch, or ``None`` without one.

    Reads PIL's ``dpi`` info (a number or an ``(x, y)`` pair; the mean of a
    pair). A missing, zero, negative or unreadable value gives ``None``.
    """
    raw = getattr(image, "info", {}).get("dpi")
    if raw is None:
        return None
    try:
        values = [float(v) for v in raw] if isinstance(raw, (tuple, list)) else [float(raw)]
    except (TypeError, ValueError):
        return None
    if not values or not all(v > 0 and v == v and v != float("inf") for v in values):
        return None
    return sum(values) / len(values)


def blur_sigma(lpi, dpi):
    """The low-pass's standard deviation in pixels for this screen and scan."""
    return SIGMA_PERIOD_FRACTION * screen_period_px(lpi, dpi)


def apply_pil(image, params):
    """Low-pass at the screen period on a NEW image; the input is untouched.

    The period is ``dpi / lpi``, with ``dpi`` read from the picture
    (:func:`picture_dpi`); a picture with no resolution is returned as an
    untouched copy.
    """
    p = validate(params)
    work = adjust._work_copy(image)
    if p["lpi"] == 0:
        return work
    dpi = picture_dpi(image)
    if dpi is None:
        return work
    sigma = max(0.1, blur_sigma(p["lpi"], dpi))
    soft = work.filter(ImageFilter.GaussianBlur(radius=sigma))
    percent = int(round(p["resharpen"] * MAX_RESHARPEN_PERCENT))
    if percent == 0:
        return soft
    return soft.filter(
        ImageFilter.UnsharpMask(radius=max(0.1, sigma), percent=percent, threshold=0)
    )
