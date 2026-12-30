"""Standalone 48/64-bit TIFF writer, run BY the filmscan venv python.

``studio/depth.py`` executes this file as a subprocess::

    <venv python> depth_venv_script.py INPUT OUTPUT MODE

because system PIL cannot write multi-channel 16-bit TIFFs. The
filmscan venv has numpy and tifffile, so this script imports them
freely — but it NEVER imports studio code, keeping the application
itself pure stdlib + PIL (hard constraint #4).

MODE "48" widens the 8-bit input to 16 bits per channel, RGB
(H, W, 3). MODE "64" does the same and appends a fully-opaque alpha
channel (H, W, 4). Every 8-bit value v becomes ``v * 257``, mapping
0..255 onto the full 0..65535 range — an upconversion, and the
output TIFF's description tag says so (NOTE must stay in sync with
``studio.depth.DEPTH_NOTE``).

A single-sample (grayscale) input is first copied into three equal
channels, so mode 48 writes a real RGB file and mode 64 a real RGBA
file, exactly as for a colour input with equal channels (issue
#360). A one-channel 16-bit file is ``studio.depth``'s "16-gray"
output, written by PIL.

Exit status: 0 on success; 2 on bad usage; 3 when the venv lacks
numpy/tifffile; 1 on any conversion failure (message on stderr).

Issue: https://github.com/NRC2021/densilume/issues/32
"""

import sys

#: Embedded in the output TIFF's description tag. Must stay in
#: sync with studio.depth.DEPTH_NOTE.
NOTE = (
    "Capture is 8-bit (verified V550/epkowa limit); output files "
    "are upconverted after the scan."
)

#: The two supported output modes.
MODES = ("48", "64")

#: 8-bit v widened to 16-bit: v * 257 maps 0..255 onto 0..65535.
WIDEN_FACTOR = 257

#: Alpha channel value in 16-bit output: fully opaque.
ALPHA_OPAQUE = 65535


def _resolution_of(tifffile, input_path) -> dict:
    """``imwrite`` keywords carrying INPUT's resolution (issue #208).

    The X/Y resolution rationals and the unit are copied as they are, so
    the deep file has the capture's dpi. Empty when the input records no
    resolution (tifffile then writes its default).
    """
    with tifffile.TiffFile(input_path) as tif:
        tags = tif.pages[0].tags
        x = tags.get("XResolution")
        y = tags.get("YResolution")
        if x is None or y is None:
            return {}
        unit = tags.get("ResolutionUnit")
        return {
            "resolution": (tuple(x.value), tuple(y.value)),
            "resolutionunit": int(unit.value) if unit is not None else 2,
        }


def main(argv) -> int:
    """Convert INPUT to a 16-bit-per-channel TIFF at OUTPUT.

    Never panics: every failure prints one clear stderr line and
    exits nonzero.
    """
    if len(argv) != 3:
        print(
            "usage: depth_venv_script.py INPUT OUTPUT MODE (48|64)",
            file=sys.stderr,
        )
        return 2
    input_path, output_path, mode = argv
    if mode not in MODES:
        print(f"unknown mode {mode!r}; expected '48' or '64'", file=sys.stderr)
        return 2

    try:
        import numpy
        import tifffile
    except ImportError as e:
        print(f"filmscan venv is missing a required module: {e}", file=sys.stderr)
        return 3

    try:
        arr = tifffile.imread(input_path)
        if arr.ndim == 2:
            # Grayscale input (issue #360): three equal channels, so
            # the file is RGB(A) like its name says. Left 2-D, mode 48
            # wrote a one-channel file reported as [16, 16, 16], and
            # mode 64's (H, W, 2) array was stored as H pages of W x 2.
            arr = numpy.repeat(arr[:, :, None], 3, axis=2)
        widened = arr.astype(numpy.uint16) * WIDEN_FACTOR
        if mode == "64":
            height, width = widened.shape[:2]
            alpha = numpy.full((height, width, 1), ALPHA_OPAQUE, dtype=numpy.uint16)
            widened = numpy.concatenate([widened, alpha], axis=2)
        # metadata=None keeps tifffile's own {"shape": ...} JSON out of
        # ImageDescription, so the upconversion note is the only one
        # (#349); Pillow-based viewers read the first-and-only tag.
        tifffile.imwrite(
            output_path,
            widened,
            description=NOTE,
            metadata=None,
            **_resolution_of(tifffile, input_path),
        )
    except Exception as e:
        print(f"depth conversion failed: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
