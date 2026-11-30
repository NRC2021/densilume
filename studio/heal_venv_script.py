"""Content-aware defect repair, run BY the filmscan venv python.

``studio/inpaint.py`` executes this file as a subprocess::

    <venv python> heal_venv_script.py IMAGE MASK OUTPUT [RADIUS]

because the repair uses OpenCV's Telea inpainting and the
application itself stays stdlib + PIL (hard constraint #4). This
script imports cv2/numpy/tifffile freely and NEVER imports studio
code.

IMAGE and MASK are 8-bit TIFFs of the same size; MASK is nonzero
exactly where IMAGE is damaged. OUTPUT receives the repaired image,
same size and channel count as IMAGE. RADIUS (default 3) is the
inpaint radius in pixels.

Exit status: 0 on success; 2 on bad usage; 3 when the venv lacks
cv2/numpy/tifffile; 1 on any repair failure (message on stderr).

Issue: https://github.com/NRC2021/densilume/issues/68
"""

import sys

#: Default Telea inpaint radius, pixels.
DEFAULT_RADIUS = 3

#: Accepted radius range, pixels.
MIN_RADIUS = 1
MAX_RADIUS = 32


def main(argv):
    if len(argv) not in (4, 5):
        print("usage: heal_venv_script.py IMAGE MASK OUTPUT [RADIUS]", file=sys.stderr)
        return 2
    try:
        import cv2
        import numpy
        import tifffile
    except ImportError as exc:
        print(f"venv lacks required modules: {exc}", file=sys.stderr)
        return 3
    try:
        radius = int(argv[4]) if len(argv) == 5 else DEFAULT_RADIUS
        if not MIN_RADIUS <= radius <= MAX_RADIUS:
            raise ValueError(f"radius must be {MIN_RADIUS}..{MAX_RADIUS}")
        image = tifffile.imread(argv[1])
        mask = tifffile.imread(argv[2])
        if image.dtype != numpy.uint8:
            raise ValueError(f"image must be 8-bit, got {image.dtype}")
        if image.shape[:2] != mask.shape[:2]:
            raise ValueError("image and mask sizes differ")
        if image.ndim == 2:
            channels = 1
        elif image.ndim == 3 and image.shape[2] in (3, 4):
            channels = 3
            image = image[:, :, :3]
        else:
            raise ValueError(f"unsupported image shape {image.shape}")
        mask8 = (mask > 0).astype(numpy.uint8) * 255
        if mask8.ndim == 3:
            mask8 = mask8[:, :, 0]
        repaired = cv2.inpaint(
            numpy.ascontiguousarray(image),
            numpy.ascontiguousarray(mask8),
            inpaintRadius=radius,
            flags=cv2.INPAINT_TELEA,
        )
        if repaired.shape != image.shape:
            raise ValueError("inpaint changed the image shape")
        if channels == 3:
            tifffile.imwrite(argv[3], repaired, photometric="rgb")
        else:
            tifffile.imwrite(argv[3], repaired, photometric="minisblack")
    except Exception as exc:
        print(f"repair failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
