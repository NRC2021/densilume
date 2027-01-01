"""Accessible names: the one helper that names a control (issues #8 and #254).

``set_accessible_label`` gives a control the name a screen reader
announces. Every page, dialog and Adjustments-panel tool calls this one
function; ``tools/_common.py`` re-exports it for the tools, so there is
no second copy anywhere (a test in ``tests/test_a11y.py`` checks).

GTK has no way to read an accessible label back from Python, and with
``GTK_A11Y=none`` (as CI runs) a widget has no accessibility context at
all. So the helper also records the name on the widget, and
``accessible_label`` reads it back. The GUI test harness
(``tests/gui_harness.py``) finds controls by that name, the way a person
using a screen reader does.

The record is a plain Python attribute on the widget, not a module-level
weak map: PyGObject frees a widget's Python wrapper once Python holds no
reference to it, which would empty a weak-keyed map while the widget is
still on screen. An attribute keeps the wrapper, and so the name, for as
long as the widget lives (the same choice as ``tools/_common.py``'s
canvas owner, PR #164 review).

Issue: https://github.com/NRC2021/densilume/issues/254
"""

import gi

gi.require_version("Gtk", "4.0")

from gi.repository import Gtk  # noqa: E402

#: The widget attribute that holds the recorded name. Read it only
#: through :func:`accessible_label`.
_LABEL_ATTR = "_lumenosity_accessible_label"


def set_accessible_label(widget, label):
    """Name ``widget`` for screen readers, and record the name (issue #8).

    The name is recorded first, so a failing ``update_property`` loses
    nothing. That call is the GTK4 way to announce a control, but
    PyGObject builds vary, so a failure is ignored rather than fatal.
    """
    setattr(widget, _LABEL_ATTR, label)
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def accessible_label(widget):
    """The name :func:`set_accessible_label` gave ``widget``, or None."""
    return getattr(widget, _LABEL_ATTR, None)
