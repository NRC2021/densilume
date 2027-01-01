"""Shared base for AdjustmentPanel tools (issues #73 and #87).

A tool owns the widgets for ONE recipe op. It never knows about exposures,
scanners or windows, so the same tools serve the Preview window and the
Edit workspace (#75).

Beginner / Expert mode and Expert numeric entry (issue #87, PAR-20) live
here, so every tool written to the :class:`Tool` contract gets them with
little or no code of its own:

- **Beginner rows** are data: ``ESSENTIAL_ROWS`` names the instance
  attributes of the rows Beginner mode shows. The default is none, so a
  new tool is Expert-only unless it opts in (River's decision, #87).
  Hidden rows keep their values and still render; a mode switch never
  changes the recipe and never calls ``on_changed``.
- **Numeric entry**: every op parameter must be reachable through a
  numeric field in Expert mode. ``NUMERIC_CONTROLS`` maps a parameter to
  the tool's own ``Adw.SpinRow`` / ``Gtk.SpinButton`` attributes; an
  attribute may hold a list of fields (a ``number3``'s three boxes, in
  component order) or a dict keyed by parameter name (one field per
  parameter). Any ``int``, ``number`` or ``number3`` parameter it does
  not list gets an automatic Expert-only ``Adw.SpinRow`` built from the
  op's ``PARAMS`` (range from ``lo``/``hi``; one row per component of a
  ``number3``, titled with ``COMPONENT_TITLES`` or red/green/blue).
  ``INFO_PARAMS`` are informational records a tool writes itself (the
  ``auto_clip_pct`` an Auto button used): they get no row. A tool whose
  one field edits several parameters (Selective colour's range rows)
  shows the right one through :meth:`Tool.show_param`, and a field that
  shows a parameter in other units (percent) says so in
  ``CONTROL_SCALES``.
  ``choice``/``bool`` parameters are a dropdown or a switch, not a
  number, and ``points`` need the tool's own editor: those must be
  declared in ``NUMERIC_CONTROLS`` or appear in the reviewed exemption
  list of ``tests/test_expert_mode.py``.
- **Reset**: each ``Adw.SpinRow`` numeric control gets one reset button
  (one, even when the field edits several parameters, issue #380)
  that puts it back to the value it showed in the tool's off state; the
  tool gets one ``Reset`` button (on ``RESET_ANCHOR``, else its first
  row) that loads the off state. Each emits "changed" exactly once when
  something changed, and not at all when nothing did. A tool may give
  one row its own action (``_add_control_reset(row, action)``) when its
  "default" is not a value: the Levels per-channel rows put their
  channel back on the master levels.

A tool that shows or hides its OWN rows (White balance's point rows, an
engine note) does it through :meth:`Tool._set_row_visible`, which keeps
the row hidden while Beginner is on and remembers what Expert must show
(issue #379). A tool may instead recompute its rows in
:meth:`Tool.refresh_visibility` (Smart Heal's note, the Levels
per-channel rows), which Expert mode calls after showing the rows again.

Canvas tools that take over the canvas's left button (the Edit pane's
Retouch brush and the densitometer's Pick, issue #81) share
:func:`claim_canvas` / :func:`release_canvas`, so only one of them is
ever active.

The toolbars of the Edit pane and the Preview window, and the canvas
tool groups on them, are :class:`ToolbarRow` rows, which go on to a
second line when there is no room (issue #406).

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/79
Issue: https://github.com/NRC2021/densilume/issues/87
Issue: https://github.com/NRC2021/densilume/issues/406
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import ops  # noqa: E402
# The one naming helper (issue #254), re-exported so every tool keeps
# importing it from here: ``from ._common import set_accessible_label``.
from ..a11y import set_accessible_label  # noqa: E402,F401

#: Parameter kinds that get an automatic Expert numeric row (issue #87).
AUTO_NUMERIC_KINDS = ("int", "number", "number3")

#: Titles of the three ``number3`` components, in order.
COMPONENT_NAMES = ("red", "green", "blue")

#: UI strings (documented verbatim in docs/USER_MANUAL.md).
CONTROL_RESET_TOOLTIP = "Reset to default"
TOOL_RESET_LABEL = "Reset"
TOOL_RESET_TOOLTIP = "Reset every {label} setting to its default"


#: The canvas attribute naming the canvas tool that owns its left button
#: (issue #81). A plain attribute, not a module-level weak map: each owner
#: holds a strong reference back to its canvas, so a weak-keyed map kept
#: discarded canvases alive (Luz, PR #164 review). On the canvas itself the
#: entry lives exactly as long as the canvas does.
_OWNER_ATTR = "_lumenosity_tool_owner"


def claim_canvas(canvas, owner):
    """Make ``owner`` the one canvas tool in charge of ``canvas`` (issue #81).

    A canvas tool calls this BEFORE it switches the canvas's tool mode.
    The previous owner, if any, gets ``owner.release_canvas()`` first,
    so it turns its own toggle off (and may reset the canvas) before the
    new owner sets its mode; two tool groups never both show as active.
    """
    previous = getattr(canvas, _OWNER_ATTR, None)
    setattr(canvas, _OWNER_ATTR, owner)
    if previous is not None and previous is not owner:
        previous.release_canvas()


def release_canvas(canvas, owner):
    """Forget ``owner`` as ``canvas``'s tool, if it still is (issue #81)."""
    if getattr(canvas, _OWNER_ATTR, None) is owner:
        setattr(canvas, _OWNER_ATTR, None)


def canvas_owner(canvas):
    """The canvas tool that owns ``canvas``'s left button, or None."""
    return getattr(canvas, _OWNER_ATTR, None)


#: Room between the controls of a :class:`ToolbarRow`, and between its lines.
TOOLBAR_SPACING = 6


class ToolbarRow(Adw.WrapBox):
    """A row of controls that goes on to a second line when there is no room.

    The toolbars of the Edit pane and the Preview window, and the tool
    groups on them (the Edit pane's Retouch brush), are built from this
    (issue #406), so each fits a 1366 px screen. It is a stock
    ``Adw.WrapBox`` (libadwaita 1.7; ADR-0012's floor is 1.9). Its
    controls stay its direct children, in the order they were added, as
    in the ``Gtk.Box`` it replaces: none is hidden or dropped, and a
    hidden one takes no room. It needs only the width of its widest
    control. A row nested in another one stays on one line while it
    fits, so a group's label stays with its buttons, and wraps itself
    only on a line too narrow for it.

    The accessible role stays the box's generic one, so a screen reader
    meets the toolbar as before.
    """

    __gtype_name__ = "LumenosityToolbarRow"

    def __init__(self, spacing=TOOLBAR_SPACING, **kwargs):
        kwargs.setdefault("accessible_role", Gtk.AccessibleRole.GENERIC)
        super().__init__(child_spacing=spacing, line_spacing=spacing, **kwargs)


def toolbar_group():
    """A :class:`ToolbarRow` for one group of a toolbar, opened by a separator.

    The caller adds the group's label and controls, then puts the group
    on its toolbar (issue #406).
    """
    group = ToolbarRow()
    group.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
    return group


#: The settings column beside the picture, in the Edit pane and in the
#: Preview window, is at most this wide (issue #406), so each fits a
#: 1366 px screen and the picture gets the rest of the width.
SETTINGS_COLUMN_MAX_WIDTH = 520


def settings_column(column):
    """``column`` held to at most :data:`SETTINGS_COLUMN_MAX_WIDTH` wide.

    Returns the ``Adw.Clamp`` to put beside the picture in place of
    ``column``. The column is narrower when the window is, down to its
    own minimum width; should its controls need more than the limit
    (with a wider font, say), they get their minimum. Without the clamp
    the column took any width the window had to spare (it expands,
    because its rows do), and its wrapping text asked for its whole
    length on one line (issue #406).
    """
    clamp = Adw.Clamp(
        maximum_size=SETTINGS_COLUMN_MAX_WIDTH,
        tightening_threshold=SETTINGS_COLUMN_MAX_WIDTH,
        unit=Adw.LengthUnit.PX,
        child=column,
    )
    clamp.set_hexpand(False)  # the picture takes the spare width
    return clamp


def _step_for(lo, hi):
    """Spin step for an automatic row: finer for narrow ranges."""
    span = float(hi) - float(lo)
    if span <= 2:
        return 0.01
    if span <= 20:
        return 0.1
    return 1.0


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


#: The attribute a number field carries while it holds a loaded value.
_LOADED = "_lumenosity_loaded"

#: Slack for comparing a value GTK parsed from the box's text.
_SHOWN_TOLERANCE = 1e-9


def _shown(spin, value):
    """What ``spin`` shows for ``value``: rounded to its digits, within its range."""
    rounded = float(f"{value:.{int(spin.get_digits())}f}")
    adjustment = spin.get_adjustment()
    return min(max(rounded, adjustment.get_lower()), adjustment.get_upper())


def _shows_loaded(spin, loaded):
    """True while ``spin`` holds ``loaded`` or its rounded display (GTK's write-back)."""
    value = spin.get_value()
    return (
        abs(value - loaded) < _SHOWN_TOLERANCE
        or abs(value - _shown(spin, loaded)) < _SHOWN_TOLERANCE
    )


def load_spin(spin, value, sender=None):
    """Put a LOADED ``value`` into a number field and remember it exactly.

    A ``Gtk.SpinButton`` or ``Adw.SpinRow`` shows its value rounded to
    its digits, and when it loses focus (or Enter is pressed) GTK parses
    that rounded text back into the field, even if the user never
    touched it. Loading through here keeps the exact value, so
    :func:`spin_edited` can tell that write-back from a real edit and
    :func:`spin_value` can hand the exact value back (issue #296).
    A value outside the field's range is shown clamped and not kept, as
    the field always did. Call it inside the tool's ``_loading`` guard
    (it emits ``notify::value`` like ``set_value``).

    ``sender`` is the field whose own ``notify::value`` handler is
    running, when a handler re-shows stored values. That field is not
    written back when it already shows ``value`` (only rounding apart,
    e.g. it holds 1.247 and shows the stored 1.25): writing it from
    inside its own handler makes GTK announce the change twice (PR #155
    review). It still remembers ``value``, so GTK's later write-back of
    the shown text is not taken for an edit. A value the field does
    not show (a clamp) is still set.
    """
    value = float(value)
    adjustment = spin.get_adjustment()
    held = adjustment.get_lower() <= value <= adjustment.get_upper()
    setattr(spin, _LOADED, value if held else None)
    if (
        spin is sender
        and abs(_shown(spin, value) - _shown(spin, spin.get_value()))
        < _SHOWN_TOLERANCE
    ):
        return
    spin.set_value(value)


def forget_loaded(spin):
    """Drop the loaded value :func:`load_spin` remembered for ``spin``.

    For a programmatic edit that must count as one, such as a reset
    button putting the field back to its default (issue #87): without
    this, a loaded 1.0004 shown as "1.00" would look as if it were
    already at the default 1.00, and :func:`spin_edited` would swallow
    the reset as GTK's rounding write-back.
    """
    setattr(spin, _LOADED, None)


def spin_edited(spin):
    """True when the user changed ``spin``; False for GTK's rounding write-back.

    Call it first in a field's ``notify::value`` handler (after the
    ``_loading`` check) and return when it is False: the loaded value
    only differs from the display by rounding, so there is nothing to
    store and no undo step to add. A real edit forgets the loaded value,
    so the box is then an ordinary number field again. Never corrects
    the field from inside its own signal handler (issue #296).
    """
    loaded = getattr(spin, _LOADED, None)
    if loaded is not None and _shows_loaded(spin, loaded):
        return False
    setattr(spin, _LOADED, None)
    return True


def spin_value(spin, ndigits=None):
    """The value to store for ``spin``.

    The exact loaded value while the user has not changed the field.
    After an edit, the field's value rounded to ``ndigits`` places
    (default: the field's own digits, the number it shows), so a typed
    ``1.2349`` in a two-digit box stores ``1.23`` and arrow steps lose
    their float noise. A value stopped at the field's own limit is not
    rounded: Selective colour's Hue shift limit is 34.377..., not 34.
    """
    loaded = getattr(spin, _LOADED, None)
    if loaded is not None and _shows_loaded(spin, loaded):
        return loaded
    value = float(spin.get_value())
    adjustment = spin.get_adjustment()
    if value in (adjustment.get_lower(), adjustment.get_upper()):
        return value
    if ndigits is None:
        ndigits = int(spin.get_digits())
    return round(value, ndigits)


class Tool:
    """Base class. Subclasses set OP_ID, build ``self.rows`` in __init__,
    and implement ``set_params`` and ``_params``.

    The class attributes below are the issue #87 declarations; every one
    has a working default.
    """

    #: The recipe op this tool edits, e.g. "sharpen".
    OP_ID = None

    #: Instance attribute names of the rows Beginner mode shows. Default:
    #: none — the tool is Expert-only (issue #87).
    ESSENTIAL_ROWS = ()

    #: op param name -> instance attribute names of the tool's OWN
    #: numeric widgets (``Adw.SpinRow`` / ``Gtk.SpinButton``) that edit it.
    #: Unlisted int/number/number3 params get an automatic row.
    NUMERIC_CONTROLS = {}

    #: op param name -> title for its automatic numeric row (default:
    #: the param name, capitalised).
    PARAM_TITLES = {}

    #: op param name -> spin step for its automatic numeric row, for a
    #: param whose range makes ``_step_for`` too coarse (issue #87 probe:
    #: white-balance gains run 0 to 255 but sit near 1.00, so one arrow
    #: press must not take 1.00 to 2.00). Unlisted params step as
    #: ``_step_for`` says (1.0 for an ``int``).
    PARAM_STEPS = {}

    #: op param name -> the three titles of its automatic ``number3``
    #: rows (default: ``COMPONENT_NAMES``, red/green/blue). Colour
    #: balance names its axes instead (Luz, PR #166 review).
    COMPONENT_TITLES = {}

    #: Informational op params the tool records itself, never edits by
    #: hand (the ``auto_clip_pct`` an Auto button used, decision P3):
    #: no automatic row and no numeric control (Luz, PR #154 note).
    INFO_PARAMS = ()

    #: op param name -> the factor its numeric field shows it at
    #: (100 for a 0..1 param shown as percent). Default: 1.
    CONTROL_SCALES = {}

    #: Instance attribute name of the widget the tool's ``Reset`` button
    #: goes on: an ``Adw.ActionRow`` (suffix) or a ``Gtk.Box`` (appended).
    #: None means the first row.
    RESET_ANCHOR = None

    #: Instance attribute name of a button the tool already has for a
    #: whole-tool reset; when set, no extra ``Reset`` button is added.
    RESET_BUTTON = None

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
        #: Issue #87 state, filled by setup_expert_controls().
        self._expert = True
        self._mode_guard = False
        self._wanted_visible = {}
        self._auto_rows = []          # [(row, param, component index or None)]
        self._auto_by_param = {}      # param name -> [rows]
        #: numeric widget -> its reset button (Adw.SpinRow controls only).
        self.control_reset_buttons = {}
        #: The tool's whole-tool reset button (None until set up).
        self.tool_reset_button = None
        self._expert_ready = False
        #: Issue #80: ``on_pick_request(kind)`` asks the page to arm a
        #: canvas pipette (``kind`` in ``studio.pipettes.KINDS``) or,
        #: with None, to disarm it. Set by the AdjustmentPanel.
        self.on_pick_request = None
        #: kind -> the tool's pipette ToggleButton (issue #80).
        self._pipettes = {}
        self._showing_armed = False

    # --- pipettes (issue #80; White balance, Levels and Selective colour) ---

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

    def _cancel_pipette(self):
        """Ask the page to stop waiting if one of this tool's pipettes is on.

        For a tool that is about to hide or lock the pipette's button
        (issue #179): the canvas must not go on waiting for a click that
        nothing on screen announces.
        """
        if any(button.get_active() for button in self._pipettes.values()) and callable(
            self.on_pick_request
        ):
            self.on_pick_request(None)

    # --- the op contract ------------------------------------------------------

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
            self._sync_auto_rows()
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
            if not hasattr(row, "_lumenosity_tooltip"):
                row._lumenosity_tooltip = row.get_tooltip_text()
            row.set_tooltip_text(tooltip if locked else row._lumenosity_tooltip)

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

    def load_params(self, params):
        """``set_params`` plus the automatic rows' sync; never emits."""
        self.set_params(params)
        self._sync_auto_rows()

    def refresh_visibility(self):
        """Re-apply the tool's OWN row visibility; default: nothing to do.

        Override when the tool shows or hides its rows itself. Expert
        mode calls it after restoring the rows Beginner hid.
        """

    # --- issue #87: declarations resolved to widgets --------------------------

    def _param_schema(self):
        """The op's declared ``PARAMS`` (empty for an unregistered op)."""
        module = ops.REGISTRY.get(self.OP_ID)
        return tuple(getattr(module, "PARAMS", ())) if module is not None else ()

    def essential_rows(self):
        """The rows Beginner mode shows (``ESSENTIAL_ROWS`` resolved)."""
        return [getattr(self, name) for name in self.ESSENTIAL_ROWS]

    def numeric_controls(self):
        """op param name -> its numeric widgets: declared, then automatic.

        A declared attribute holding a dict contributes its entry for the
        param; one holding a list or tuple contributes every field in it.
        """
        controls = {}
        for name, attrs in self.NUMERIC_CONTROLS.items():
            widgets = []
            for attr in attrs:
                value = getattr(self, attr)
                if isinstance(value, dict):
                    value = value[name]
                if isinstance(value, (list, tuple)):
                    widgets.extend(value)
                else:
                    widgets.append(value)
            controls[name] = widgets
        for name, rows in self._auto_by_param.items():
            controls.setdefault(name, []).extend(rows)
        return controls

    def show_param(self, name):
        """Make the tool's numeric field for ``name`` edit that param; never emits.

        For a tool whose one field edits several params, depending on a
        view choice (Selective colour's range). Default: nothing to do.
        """

    def control_scale(self, name):
        """The factor ``name``'s numeric field shows it at (``CONTROL_SCALES``)."""
        return float(self.CONTROL_SCALES.get(name, 1.0))

    # --- issue #87: building the Expert controls ------------------------------

    def setup_expert_controls(self):
        """Add the automatic numeric rows and the reset buttons (once).

        Called by the AdjustmentPanel right after construction, while the
        tool shows its off state: each control's default is the value it
        shows NOW.
        """
        if self._expert_ready:
            return
        self._expert_ready = True
        declared = set(self.NUMERIC_CONTROLS) | set(self.INFO_PARAMS)
        for param in self._param_schema():
            if param.name in declared or param.kind not in AUTO_NUMERIC_KINDS:
                continue
            self._add_auto_rows(param)
        self._sync_auto_rows()
        # One reset per field: a field that edits several params (Selective
        # colour's range rows) is listed once per param (issue #380).
        for widgets in self.numeric_controls().values():
            for widget in widgets:
                if (
                    isinstance(widget, Adw.SpinRow)
                    and widget not in self.control_reset_buttons
                ):
                    self._add_control_reset(widget)
        self._add_tool_reset()
        essential = set(self.essential_rows())
        for row in self.rows:
            if row not in essential:
                row.connect("notify::visible", self._on_row_visible)

    def _add_auto_rows(self, param):
        label = ops.get(self.OP_ID).LABEL
        title = self.PARAM_TITLES.get(param.name, param.name.replace("_", " ").capitalize())
        components = (
            list(enumerate(self.COMPONENT_TITLES.get(param.name, COMPONENT_NAMES)))
            if param.kind == "number3"
            else [(None, None)]
        )
        for index, component in components:
            row = Adw.SpinRow(
                title=title if component is None else f"{title} ({component})"
            )
            integer = param.kind == "int"
            step = self.PARAM_STEPS.get(
                param.name, 1.0 if integer else _step_for(param.lo, param.hi)
            )
            row.set_adjustment(
                Gtk.Adjustment(
                    value=float(param.lo), lower=float(param.lo), upper=float(param.hi),
                    step_increment=step, page_increment=step * 10, page_size=0,
                )
            )
            row.set_digits(0 if integer else 2)
            row.set_subtitle(f"{label.capitalize()} · {param.lo:g} to {param.hi:g}")
            set_accessible_label(row, row.get_title())
            row.connect("notify::value", self._on_auto_row_changed, param, index)
            self.rows.append(row)
            self._auto_rows.append((row, param, index))
            self._auto_by_param.setdefault(param.name, []).append(row)

    def _current_params(self):
        """The op's params now, or the schema defaults when the tool is off."""
        op = self.get_op()
        module = ops.get(self.OP_ID)
        if op is None:
            return module.validate({})
        return {key: value for key, value in op.items() if key not in ("op", "v")}

    def _sync_auto_rows(self, sender=None):
        """Show the current params in the automatic rows (never emits).

        Loaded through :func:`load_spin`, so a row that only loses focus
        keeps the exact value instead of the rounded one it shows (Luz,
        PR #166 review). ``sender`` is the row whose own handler is
        running (see :func:`load_spin`).
        """
        if not self._auto_rows:
            return
        values = self._current_params()
        was_loading = self._loading
        self._loading = True
        try:
            for row, param, index in self._auto_rows:
                value = values.get(param.name)
                if index is not None and value is not None:
                    value = value[index]
                if value is not None:
                    load_spin(row, float(value), sender)
        finally:
            self._loading = was_loading

    def _on_auto_row_changed(self, row, _pspec, param, index):
        if self._loading or not spin_edited(row):
            return
        params = self._current_params()
        value = spin_value(row)
        value = int(round(value)) if param.kind == "int" else float(value)
        if index is None:
            params[param.name] = value
        else:
            triple = list(params[param.name])
            triple[index] = value
            params[param.name] = triple
        try:
            params = ops.get(self.OP_ID).validate(params)
        except ValueError:
            self._sync_auto_rows(sender=row)   # out of the op's contract: show it back
            return
        self._loading = True
        try:
            self.set_params(self._typed_params(params))
            self._sync_auto_rows(sender=row)
        finally:
            self._loading = False
        self._on_changed()

    def _typed_params(self, params):
        """The params an automatic-row edit loads; default: ``params`` as they are.

        A tool may return None here to load its off state instead, when
        the typed values mean "off" (White balance at 1.00 / 1.00 / 1.00).
        """
        return params

    def _add_control_reset(self, row, action=None):
        """Add ``row``'s reset button (issue #87).

        ``action`` is what a click does (the button is passed to it);
        the default puts the row back to the value it showed in the
        tool's off state. Either way: one "changed" at most, and none
        when nothing changes.
        """
        default = row.get_value()
        button = Gtk.Button(icon_name="edit-clear-symbolic")
        button.add_css_class("flat")
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(CONTROL_RESET_TOOLTIP)
        set_accessible_label(button, f"Reset {row.get_title()} to default")
        if action is None:
            button.connect("clicked", lambda _button: self._reset_control(row, default))
        else:
            button.connect("clicked", action)
        row.add_suffix(button)
        self.control_reset_buttons[row] = button

    def _reset_control(self, row, default):
        """Put ``row`` back to ``default``: a real edit, even from a loaded value."""
        forget_loaded(row)
        row.set_value(default)

    def _add_tool_reset(self):
        if self.RESET_BUTTON is not None:
            self.tool_reset_button = getattr(self, self.RESET_BUTTON)
            return
        anchor = getattr(self, self.RESET_ANCHOR) if self.RESET_ANCHOR else (
            self.rows[0] if self.rows else None
        )
        if anchor is None:
            return
        # A one-parameter tool whose first row IS that parameter's numeric
        # row already has a reset that restores the off state: reuse it.
        if len(self._param_schema()) == 1 and anchor in self.control_reset_buttons:
            self.tool_reset_button = self.control_reset_buttons[anchor]
            return
        label = ops.get(self.OP_ID).LABEL
        button = Gtk.Button(label=TOOL_RESET_LABEL)
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(TOOL_RESET_TOOLTIP.format(label=label))
        set_accessible_label(button, f"Reset {label}")
        button.connect("clicked", lambda _button: self.reset_tool())
        if callable(getattr(anchor, "add_suffix", None)):
            anchor.add_suffix(button)          # an Adw row
        elif isinstance(anchor, Gtk.Box):
            anchor.append(button)              # a card's control row
        else:
            # Nowhere to put it (e.g. a bare slider): a row of its own,
            # first, titled with the op's label.
            holder = Adw.ActionRow(title=label.capitalize())
            holder.add_suffix(button)
            self.rows.insert(0, holder)
        self.tool_reset_button = button

    def reset_tool(self):
        """Load the tool's off state; ONE "changed" when that changed anything."""
        before = self.get_op()
        self._loading = True
        try:
            self.set_params(None)
        finally:
            self._loading = False
        if self.get_op() != before:
            self._emit()
        else:
            self._sync_auto_rows()

    # --- issue #87: Beginner / Expert visibility ------------------------------

    def set_expert(self, expert):
        """Show every row (Expert) or the essential rows only; never emits.

        Only visibility changes: values, the recipe and the render stay
        exactly as they are.
        """
        expert = bool(expert)
        if expert == self._expert:
            return
        self._expert = expert
        essential = set(self.essential_rows())
        hidden = [row for row in self.rows if row not in essential]
        self._mode_guard = True
        try:
            for row in hidden:
                if expert:
                    row.set_visible(self._wanted_visible.pop(row, True))
                else:
                    self._wanted_visible[row] = row.get_visible()
                    row.set_visible(False)
        finally:
            self._mode_guard = False
        if expert:
            was_loading = self._loading
            self._loading = True
            try:
                self.refresh_visibility()
            finally:
                self._loading = was_loading

    def is_expert(self):
        return self._expert

    def _on_row_visible(self, row, _pspec):
        """Beginner mode keeps a non-essential row hidden, remembering
        that the tool wanted it shown (restored in Expert mode)."""
        if self._mode_guard or self._expert:
            return
        if row.get_visible():
            self._wanted_visible[row] = True
            self._mode_guard = True
            try:
                row.set_visible(False)
            finally:
                self._mode_guard = False

    def _set_row_visible(self, row, visible):
        """Show or hide one of the tool's own rows; never emits (issue #379).

        In Expert this is ``row.set_visible(visible)``. While Beginner
        hides the row, it stays hidden and ``visible`` is what Expert
        brings back. A plain ``set_visible(False)`` would not do: GTK
        sends no ``notify::visible`` for a row that is already hidden, so
        Expert would show a row the current settings no longer call for
        (a ``Neutral point N`` row after its point went, an engine note
        after its tool turned off). Shared by every tool that shows or
        hides its own rows: behaviour two or more tools need lives here,
        never copied between them.
        """
        visible = bool(visible)
        if not self._expert and row in self._wanted_visible:
            self._wanted_visible[row] = visible
            return
        row.set_visible(visible)
