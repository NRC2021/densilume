"""Edge-preserving grain and noise reduction, run BY the filmscan venv (issue #97).

``studio/denoise.py`` executes this file as a subprocess::

    <venv python> denoise_venv_script.py INPUT OUTPUT LUMINANCE COLOR DETAIL
    <venv python> denoise_venv_script.py --probe

because the method uses OpenCV's non-local means denoising, and the
application itself stays stdlib + PIL (hard constraint #4). This script
imports cv2/numpy/tifffile freely and NEVER imports studio code.

INPUT is an 8-bit greyscale or RGB TIFF; OUTPUT receives the result,
same size and channel count. LUMINANCE and COLOR are strengths 0..100
for brightness noise and colour noise; DETAIL (0..100) is how much of
the original edge detail is put back.

The method:

1. Non-local means: ``cv2.fastNlMeansDenoisingColored`` for RGB (it
   denoises CIELAB lightness with the luminance strength and the two
   colour channels with the colour strength), ``cv2.fastNlMeansDenoising``
   for greyscale (luminance strength only). A strength of 0 leaves its
   channels as they are.
2. Detail: where the denoised image has an edge, part of the original
   comes back. The edge mask is the Sobel gradient magnitude of the
   denoised lightness, scaled so a step of about :data:`EDGE_STEP`
   levels counts fully and lightly blurred; the result is
   ``denoised + detail/100 * mask * (original - denoised)``. Flat areas
   (mask near 0) keep the full noise reduction.

``--probe`` runs that same :func:`denoise_array` code path, with every
OpenCV call it makes, on tiny arrays and a tifffile round trip, so the
availability check tests what is actually called (issue #180), not just
that the modules import.

Exit status: 0 on success; 2 on bad usage; 3 when the venv lacks
cv2/numpy/tifffile; 1 on any other failure (message on stderr).

Issue: https://github.com/NRC2021/densilume/issues/97
"""

import sys

#: OpenCV filter strength ``h`` at strength 100 (strength 0 is h 0).
MAX_H = 20.0

#: Non-local means patch and search window sizes (OpenCV's defaults).
TEMPLATE_WINDOW = 7
SEARCH_WINDOW = 21

#: A lightness step of this many levels makes the edge mask reach 1.
EDGE_STEP = 32.0

#: Sobel on a ``EDGE_STEP``-level step gives about 4 x that magnitude.
_EDGE_SCALE = 4.0 * EDGE_STEP

USAGE = (
    "usage: denoise_venv_script.py INPUT OUTPUT LUMINANCE COLOR DETAIL\n"
    "       denoise_venv_script.py --probe"
)


def strength_to_h(strength):
    """OpenCV's ``h`` for a 0..100 strength."""
    return MAX_H * float(strength) / 100.0


def _check_strength(name, value):
    value = float(value)
    if not 0.0 <= value <= 100.0:
        raise ValueError(f"{name} must be 0..100, got {value!r}")
    return value


def denoise_array(cv2, numpy, image, luminance, color, detail):
    """Denoise one uint8 array (H x W greyscale or H x W x 3 RGB).

    Returns a NEW uint8 array of the same shape; ``image`` is not changed.
    """
    luminance = _check_strength("luminance", luminance)
    color = _check_strength("color", color)
    detail = _check_strength("detail", detail)
    if image.dtype != numpy.uint8:
        raise ValueError(f"image must be 8-bit, got {image.dtype}")
    source = numpy.ascontiguousarray(image)
    h = strength_to_h(luminance)
    if source.ndim == 2:
        denoised = cv2.fastNlMeansDenoising(
            source, None, h, TEMPLATE_WINDOW, SEARCH_WINDOW
        )
        lightness = denoised
    elif source.ndim == 3 and source.shape[2] == 3:
        # OpenCV's colour functions expect BGR channel order.
        bgr = cv2.cvtColor(source, cv2.COLOR_RGB2BGR)
        denoised_bgr = cv2.fastNlMeansDenoisingColored(
            bgr, None, h, strength_to_h(color), TEMPLATE_WINDOW, SEARCH_WINDOW
        )
        denoised = cv2.cvtColor(denoised_bgr, cv2.COLOR_BGR2RGB)
        lightness = cv2.cvtColor(denoised, cv2.COLOR_RGB2GRAY)
    else:
        raise ValueError(f"unsupported image shape {source.shape}")
    if denoised.shape != source.shape:
        raise ValueError("denoising changed the image shape")
    if detail == 0.0:
        return denoised

    grey = lightness.astype(numpy.float32)
    gx = cv2.Sobel(grey, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(grey, cv2.CV_32F, 0, 1, ksize=3)
    mask = numpy.clip(numpy.sqrt(gx * gx + gy * gy) / _EDGE_SCALE, 0.0, 1.0)
    mask = cv2.GaussianBlur(mask, (3, 3), 0)
    weight = (detail / 100.0) * mask
    if source.ndim == 3:
        weight = weight[:, :, None]
    original = source.astype(numpy.float32)
    smooth = denoised.astype(numpy.float32)
    result = smooth + weight * (original - smooth)
    return numpy.clip(numpy.rint(result), 0, 255).astype(numpy.uint8)


def _probe(cv2, numpy, tifffile):
    """Run the real code path on tiny arrays; raises on any failure."""
    import os
    import tempfile

    ramp = numpy.tile(numpy.arange(0, 256, 8, dtype=numpy.uint8), (32, 1))
    rgb = numpy.stack([ramp, ramp[::-1], ramp.T], axis=2)
    for array in (ramp, rgb):
        handle, path = tempfile.mkstemp(suffix=".tiff", prefix="lumenosity-denoise-probe-")
        os.close(handle)
        try:
            photometric = "rgb" if array.ndim == 3 else "minisblack"
            tifffile.imwrite(path, array, photometric=photometric)
            back = tifffile.imread(path)
        finally:
            os.unlink(path)
        out = denoise_array(cv2, numpy, back, 50, 50, 50)
        if out.shape != array.shape or out.dtype != numpy.uint8:
            raise ValueError("probe result has the wrong shape or type")


def main(argv):
    probe = len(argv) == 2 and argv[1] == "--probe"
    if not probe and len(argv) != 6:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        import cv2
        import numpy
        import tifffile
    except ImportError as exc:
        print(f"venv lacks required modules: {exc}", file=sys.stderr)
        return 3
    try:
        if probe:
            _probe(cv2, numpy, tifffile)
            return 0
        image = tifffile.imread(argv[1])
        if image.ndim == 3 and image.shape[2] == 1:
            image = image[:, :, 0]
        result = denoise_array(cv2, numpy, image, argv[3], argv[4], argv[5])
        photometric = "rgb" if result.ndim == 3 else "minisblack"
        tifffile.imwrite(argv[2], result, photometric=photometric)
    except Exception as exc:
        print(f"denoise failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
