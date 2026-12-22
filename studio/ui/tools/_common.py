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
  the tool's own ``Adw.SpinRow`` / ``Gtk.SpinButton`` attributes. Any
  ``int``, ``number`` or ``number3`` parameter it does not list gets an
  automatic Expert-only ``Adw.SpinRow`` built from the op's ``PARAMS``
  (range from ``lo``/``hi``; one row per component of a ``number3``).
  ``choice``/``bool`` parameters are a dropdown or a switch, not a
  number, and ``points`` need the tool's own editor: those must be
  declared in ``NUMERIC_CONTROLS`` or appear in the reviewed exemption
  list of ``tests/test_expert_mode.py``.
- **Reset**: each ``Adw.SpinRow`` numeric control gets a reset button
  that puts it back to the value it showed in the tool's off state; the
  tool gets one ``Reset`` button (on ``RESET_ANCHOR``, else its first
  row) that loads the off state. Each emits "changed" exactly once when
  something changed, and not at all when nothing did. A tool may give
  one row its own action (``_add_control_reset(row, action)``) when its
  "default" is not a value: the Levels per-channel rows put their
  channel back on the master levels.

A tool that shows or hides its OWN rows (Smart Heal's note, the Levels
per-channel rows) recomputes that in :meth:`Tool.refresh_visibility`,
which Expert mode calls after showing the rows again.

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/87
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from ... import ops  # noqa: E402

#: Parameter kinds that get an automatic Expert numeric row (issue #87).
AUTO_NUMERIC_KINDS = ("int", "number", "number3")

#: Titles of the three ``number3`` components, in order.
COMPONENT_NAMES = ("red", "green", "blue")

#: UI strings (documented verbatim in docs/USER_MANUAL.md).
CONTROL_RESET_TOOLTIP = "Reset to default"
TOOL_RESET_LABEL = "Reset"
TOOL_RESET_TOOLTIP = "Reset every {label} setting to its default"


def set_accessible_label(widget, label):
    """Best-effort screen-reader label for a widget (issue #8)."""
    try:
        widget.update_property([Gtk.AccessibleProperty.LABEL], [label])
    except Exception:
        pass


def _step_for(lo, hi):
    """Spin step for an automatic row: finer for narrow ranges."""
    span = float(hi) - float(lo)
    if span <= 2:
        return 0.01
    if span <= 20:
        return 0.1
    return 1.0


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
        """op param name -> its numeric widgets: declared, then automatic."""
        controls = {
            name: [getattr(self, attr) for attr in attrs]
            for name, attrs in self.NUMERIC_CONTROLS.items()
        }
        for name, rows in self._auto_by_param.items():
            controls.setdefault(name, []).extend(rows)
        return controls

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
        declared = set(self.NUMERIC_CONTROLS)
        for param in self._param_schema():
            if param.name in declared or param.kind not in AUTO_NUMERIC_KINDS:
                continue
            self._add_auto_rows(param)
        self._sync_auto_rows()
        for widgets in self.numeric_controls().values():
            for widget in widgets:
                if isinstance(widget, Adw.SpinRow):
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
            list(enumerate(COMPONENT_NAMES)) if param.kind == "number3" else [(None, None)]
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

    def _sync_auto_rows(self):
        """Show the current params in the automatic rows (never emits)."""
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
                    row.set_value(float(value))
        finally:
            self._loading = was_loading

    def _on_auto_row_changed(self, row, _pspec, param, index):
        if self._loading:
            return
        params = self._current_params()
        value = row.get_value()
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
            self._sync_auto_rows()   # out of the op's contract: show it back
            return
        self._loading = True
        try:
            self.set_params(params)
        finally:
            self._loading = False
        self._emit()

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
            button.connect("clicked", lambda _button: row.set_value(default))
        else:
            button.connect("clicked", action)
        row.add_suffix(button)
        self.control_reset_buttons[row] = button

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
