"""Shared base for AdjustmentPanel tools (issue #73, PAR-03).

A tool owns the widgets for ONE recipe op. It never knows about exposures,
scanners or windows, so the same tools serve the Preview window now and
the Edit workspace later (#75).

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/79
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import ops  # noqa: E402


def set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def sync_source_button(button, has_source, tooltip, missing_tooltip):
    """Enable a button that measures the panel's source image, or explain why not.

    Shared by every control that computes settings from the image (the
    panel's Auto tone, issue #79): with a source the button is
    sensitive and shows ``tooltip``; without one it is insensitive and
    its tooltip says what is missing (``missing_tooltip``).
    """
    button.set_sensitive(bool(has_source))
    button.set_tooltip_text(tooltip if has_source else missing_tooltip)


def spin_row(title, subtitle, value, lower, upper, step, page):
    """A whole-number ``Adw.SpinRow`` (Selective colour #83, Colour to grey #84)."""
    row = Adw.SpinRow(title=title)
    row.set_subtitle(subtitle)
    row.set_adjustment(
        Gtk.Adjustment(
            value=value, lower=lower, upper=upper,
            step_increment=step, page_increment=page, page_size=0,
        )
    )
    row.set_digits(0)
    return row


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

    def _set_rows_locked(self, locked, rows=None):
        """Make ``rows`` (default: every row) insensitive while ``locked``.

        Shared by the tools that have nothing to edit on a one-channel
        grey file (Selective colour, issue #83; Colour to grey, issue
        #84). Runs under the ``_loading`` guard, so it never emits.
        Sensitivity only: unlike ``_lock_rows`` (issue #82), which also
        swaps every row's tooltip, the caller sets whatever tooltip
        explains the lock.
        """
        was_loading = self._loading
        self._loading = True
        try:
            for row in self.rows if rows is None else rows:
                row.set_sensitive(not locked)
        finally:
            self._loading = was_loading

    def _set_lock_tooltips(self, locked, tooltip):
        """Swap every row's tooltip for ``tooltip`` while ``locked``.

        Unlocking restores the tooltip each row had before the first
        lock. Sensitivity is left to the caller: a tool whose rows lock
        all together uses :meth:`_lock_rows`; one that keeps some row
        usable (the negative conversion's switch, PR #155 review) calls
        this and sets sensitivity itself.
        """
        for row in self.rows:
            if not hasattr(row, "_densilume_tooltip"):
                row._densilume_tooltip = row.get_tooltip_text()
            row.set_tooltip_text(tooltip if locked else row._densilume_tooltip)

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
            row.set_sensitive(not single_band)
        self._set_lock_tooltips(single_band, tooltip)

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
