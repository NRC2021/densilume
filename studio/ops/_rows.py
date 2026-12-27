"""Row-strip processing for the per-pixel float ops (PR #153 review).

``color_balance``'s preserve-luminosity path and ``saturation`` keep
about twenty 32-bit float bands alive at once, which is 2.7 GB at
24 MP. Both work pixel by pixel, so running them over strips of rows
gives the same bytes with a fraction of the memory. ``selective_color``
(about forty planes, issue #297) and its ``Show affected area`` mask
run the same way, and so does ``to_grey`` (issue #351), whose strips
are ``"L"``.
"""

from PIL import Image

#: Rows per strip. An image no taller than this runs in one piece.
STRIP_ROWS = 512


def apply_in_row_strips(function, rgb, *args):
    """``function(rgb, *args)`` run strip by strip on an RGB image; a NEW image.

    ``function`` must be per-pixel (no neighbourhood) and return an image
    of the strip's size, in the same mode for every strip (RGB, or e.g.
    ``"L"`` for a mask); the result has that mode.
    """
    width, height = rgb.size
    if height <= STRIP_ROWS:
        return function(rgb, *args)
    out = None
    for top in range(0, height, STRIP_ROWS):
        box = (0, top, width, min(top + STRIP_ROWS, height))
        strip = function(rgb.crop(box), *args)
        if out is None:
            out = Image.new(strip.mode, rgb.size)
        out.paste(strip, box[:2])
    return out
