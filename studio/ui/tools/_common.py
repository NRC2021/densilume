"""Shared base for AdjustmentPanel tools (issue #73, PAR-03).

A tool owns the widgets for ONE recipe op. It never knows about exposures,
scanners or windows, so the same tools serve the Preview window now and
the Edit workspace later (#75).

Issue: https://github.com/NRC2021/densilume/issues/73
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from ... import ops  # noqa: E402


def set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


class Tool:
    """Base class. Subclasses set OP_ID, build ``self.rows`` in __init__,
    and implement ``set_params`` and ``_params``."""

    #: The recipe op this tool edits, e.g. "sharpen".
    OP_ID = None

    def __init__(self, on_changed):
        self._on_changed = on_changed
        self._loading = False
        #: Widgets the panel adds to its PreferencesGroup, in order.
        self.rows = []
        #: Issue #80: ``on_pick_request(kind)`` asks the page to arm a
        #: canvas pipette (``kind`` in ``studio.pipettes.KINDS``) or,
        #: with None, to disarm it. Set by the AdjustmentPanel.
        self.on_pick_request = None
        #: kind -> the tool's pipette ToggleButton (issue #80).
        self._pipettes = {}
        self._showing_armed = False

    # --- pipettes (issue #80; shared by White balance and Levels) -----------

    def _make_pipette(self, kind, label, tooltip, accessible):
        """A pipette ToggleButton: active while the canvas waits for a click.

        Toggling it on asks the page to arm ``kind``; toggling it off
        disarms. The page reflects the armed state back through
        :meth:`show_armed`, so only one pipette in the panel is ever on.
        """
        button = Gtk.ToggleButton(label=label)
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(tooltip)
        set_accessible_label(button, accessible)
        button.connect("toggled", self._on_pipette_toggled, kind)
        self._pipettes[kind] = button
        return button

    def _on_pipette_toggled(self, button, kind):
        if self._showing_armed:
            return
        if callable(self.on_pick_request):
            self.on_pick_request(kind if button.get_active() else None)

    def show_armed(self, kind):
        """Show ``kind``'s pipette as on and every other one as off; never emits."""
        self._showing_armed = True
        try:
            for name, button in self._pipettes.items():
                button.set_active(name == kind)
        finally:
            self._showing_armed = False

    def set_params(self, params):
        """Show ``params`` (normalised op params without "op"/"v"), or the
        tool's off state when ``params`` is None. Never calls on_changed."""
        raise NotImplementedError

    def _params(self):
        """Current params dict, or None when the tool is off / at identity."""
        raise NotImplementedError

    def get_op(self):
        """The recipe op dict for the current widgets, or None when off."""
        params = self._params()
        if params is None:
            return None
        return {"op": self.OP_ID, "v": ops.get(self.OP_ID).VERSION, **params}

    def _emit(self):
        """Call from widget handlers; silent while set_params is loading."""
        if not self._loading:
            self._on_changed()
