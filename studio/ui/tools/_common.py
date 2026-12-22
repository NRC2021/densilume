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
        #: Called with no arguments when a VIEW-only setting the page
        #: must redraw for changes (the Levels card's clipping overlay,
        #: issue #77; Selective colour's affected-area mask, issue #83).
        #: Set by the AdjustmentPanel; never a recipe change.
        self.on_view_changed = None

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

    def _emit_view_changed(self):
        """Tell the page to redraw the live result: a view-only change.

        Never touches the recipe, so ``on_changed`` is not called.
        Silent while ``set_params`` is loading.
        """
        if not self._loading and callable(self.on_view_changed):
            self.on_view_changed()

    def _lock_rows(self, single_band, tooltip):
        """Grey out every row on a one-channel grey file; never emits.

        For a tool whose op cannot change a grey (``L``) image, so its
        controls cannot do anything there. Each row's values are kept;
        while locked its tooltip is ``tooltip`` (why), and unlocking
        restores the tooltip it had before. Shared by the colour tools
        (PR #153 review): behaviour two or more tools need lives here,
        never copied between them.
        """
        single_band = bool(single_band)
        for row in self.rows:
            if not hasattr(row, "_densilume_tooltip"):
                row._densilume_tooltip = row.get_tooltip_text()
            row.set_sensitive(not single_band)
            row.set_tooltip_text(tooltip if single_band else row._densilume_tooltip)

    def _show_engine_note(self, engines, notes):
        """Show on ``self.note_label`` the engine a live render used; never emits.

        For a tool whose op picks an engine at render time (issue #85's
        engine log). ``engines`` is the render's ``{op_id: engine}``
        record and ``notes`` maps this op's engine ids to the sentence to
        show. A render that recorded nothing for the op (the op was off,
        or ran nothing that varies) leaves the note as it was. Shared by
        Adaptive contrast and Noise reduction: behaviour two or more
        tools need lives here, never copied between them.
        """
        note = notes.get((engines or {}).get(self.OP_ID))
        if note:
            self.note_label.set_label(note)
