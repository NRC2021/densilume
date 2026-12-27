"""A window opens no bigger than the screen (issue #406).

GTK 4 tells how big each screen is (``Gdk.Monitor.get_geometry``, in
the same logical pixels as ``Gtk.Window.set_default_size``), but not
which screen a new window will open on, and on Wayland not how much of
it the top bar and the dock take. So :func:`fit_to_screen` makes a
window's opening size no bigger than the smallest attached screen, less
:data:`SCREEN_MARGIN` on each side for the desktop's own bars. A screen
big enough for the window's usual size leaves that size unchanged.

The main window and the Preview window both open through
:func:`fit_to_screen`. Tests stub :func:`screen_size` to try a laptop
screen and a large one.

Issue: https://github.com/NRC2021/densilume/issues/406
"""

import gi

gi.require_version("Gdk", "4.0")

from gi.repository import Gdk  # noqa: E402

#: Room left for the top bar and the dock, in logical pixels, taken off
#: the screen's width and its height. GTK 4 cannot ask Wayland for the
#: usable part of the screen, so this is a fixed allowance.
SCREEN_MARGIN = 96


def screen_size(display=None):
    """``(width, height)`` of the smallest screen in logical pixels, or None.

    The width and the height are each the smallest across the attached
    screens, so a window that fits them fits whichever screen it opens
    on. ``display`` defaults to GTK's default display. None when there is
    no display or it reports no screen with a size.
    """
    if display is None:
        display = Gdk.Display.get_default()
    if display is None:
        return None
    monitors = display.get_monitors()
    widths = []
    heights = []
    for index in range(monitors.get_n_items()):
        geometry = monitors.get_item(index).get_geometry()
        if geometry.width > 0 and geometry.height > 0:
            widths.append(geometry.width)
            heights.append(geometry.height)
    if not widths:
        return None
    return min(widths), min(heights)


def fit_to_screen(width, height):
    """``(width, height)``, made no bigger than the screen less its margin.

    Unchanged when the screen is big enough, or when no screen size is
    known.
    """
    screen = screen_size()
    if screen is None:
        return width, height
    screen_width, screen_height = screen
    return (
        max(1, min(width, screen_width - SCREEN_MARGIN)),
        max(1, min(height, screen_height - SCREEN_MARGIN)),
    )
