"""Reusable AdjustmentPanel: one Recipe, six software ops (issue #73, PAR-03).

The panel edits ONE :class:`studio.recipe.Recipe` and emits ``changed``
on every user edit — never from ``set_recipe``. The Preview window
embeds it now; the Edit workspace (#75) reuses it later. It knows
nothing about exposures, scanners or windows: the window writes the
recipe back into the exposure dict through
``recipe.exposure_settings_from_recipe()`` (plan decision 1).

An op that is in :data:`studio.ops.REGISTRY` but has no panel tool is
not refused: ``set_recipe`` keeps it (issue #75 seam) and
``get_recipe`` hands it back untouched, so a future op without a
panel tool survives a slider move. An op that is not registered still
raises ``ValueError``.

Beginner / Expert (issue #87, PAR-20): the group header carries a
``Beginner`` / ``Expert`` switch. Beginner shows each tool's
``ESSENTIAL_ROWS`` only; Expert shows every row, including the
automatic numeric rows and reset buttons ``Tool.setup_expert_controls``
adds (see ``studio/ui/tools/_common.py``). The mode is a view setting:
switching it never emits "changed" and never alters ``get_recipe()``.
With a ``settings`` object the mode is read from and written to its
``adjust_mode`` key, so it survives a restart — and every panel over
that same settings object follows the key (``_on_settings_changed``),
so the Preview window's panel and the Edit pane's never disagree.

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/87

Run from the repo root:

    python3 -m unittest tests.test_adjust_panel -v
"""

import copy

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GObject, Gtk  # noqa: E402

from .. import ops  # noqa: E402
from ..recipe import DEFAULT_OUTPUT, Recipe  # noqa: E402
from .tools import TOOL_CLASSES  # noqa: E402
from .tools._common import set_accessible_label  # noqa: E402

#: The group's title (plan §6).
PANEL_TITLE = "Adjustments"

#: The ``adjust_mode`` settings values (issue #87).
MODE_BEGINNER = "beginner"
MODE_EXPERT = "expert"
ADJUST_MODES = (MODE_BEGINNER, MODE_EXPERT)

#: The settings key the mode persists under (``settings.DEFAULTS``).
MODE_SETTINGS_KEY = "adjust_mode"

#: The mode switch's labels and tooltips (documented in the user manual).
MODE_LABELS = {MODE_BEGINNER: "Beginner", MODE_EXPERT: "Expert"}
MODE_TOOLTIPS = {
    MODE_BEGINNER: "Show only the essential controls",
    MODE_EXPERT: "Show every control, each setting with a number field and a reset",
}


class AdjustmentPanel(Gtk.Box):
    """Edits ONE Recipe; emits "changed" on every user edit (never on set_recipe)."""

    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        #: A view-only setting changed (the Levels card's clipping
        #: overlay, issue #77; Selective colour's affected-area mask,
        #: issue #83): redraw the last live result. Never a recipe
        #: change, so "changed" does not fire.
        "view-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, settings=None, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0, **kwargs)
        self._group = Adw.PreferencesGroup(title=PANEL_TITLE)
        self.append(self._group)
        #: Where the Beginner/Expert mode persists (issue #87); None in
        #: tests and other settings-less hosts.
        self._settings = settings
        self._mode = MODE_EXPERT
        self._mode_loading = False
        #: Carried over by set_recipe; get_recipe puts them on the
        #: recipe it returns (source may be None — it exists before
        #: the capture does).
        self._source = None
        self._output = dict(DEFAULT_OUTPUT)
        #: Registered ops with no panel tool, kept by set_recipe and
        #: put back by get_recipe (issue #75 seam). Deep copies in,
        #: deep copies out.
        self._passthrough = []
        #: op_id -> Tool, in display order (plan §2.6).
        self.tools = {}
        for tool_class in TOOL_CLASSES:
            tool = tool_class(self._on_tool_changed)
            # Issue #87: automatic numeric rows + reset buttons, built
            # while the tool still shows its off state.
            tool.setup_expert_controls()
            self.tools[tool.OP_ID] = tool
            for row in tool.rows:
                self._group.add(row)
            tool.on_view_changed = self._on_tool_view_changed
        self._build_mode_switch()
        self.set_mode(self._stored_mode(), persist=False)
        # Both windows share one settings object, and the mode is ONE
        # setting: hear it when the other panel (or anything else) moves
        # it (issue #87 probe: the two windows followed it only after a
        # restart).
        if self._settings is not None:
            self._settings.listen(self._on_settings_changed)

    # --- Beginner / Expert (issue #87) ------------------------------------

    def _build_mode_switch(self):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        box.add_css_class("linked")
        box.set_valign(Gtk.Align.CENTER)
        self.mode_buttons = {}
        for mode in ADJUST_MODES:
            button = Gtk.ToggleButton(label=MODE_LABELS[mode])
            button.set_tooltip_text(MODE_TOOLTIPS[mode])
            set_accessible_label(button, f"{MODE_LABELS[mode]} adjustment controls")
            if self.mode_buttons:
                button.set_group(next(iter(self.mode_buttons.values())))
            button.connect("toggled", self._on_mode_toggled, mode)
            box.append(button)
            self.mode_buttons[mode] = button
        self._group.set_header_suffix(box)

    def _stored_mode(self):
        """The persisted mode; Expert when absent, unreadable or unknown."""
        if self._settings is None:
            return MODE_EXPERT
        try:
            mode = self._settings.get(MODE_SETTINGS_KEY, MODE_EXPERT)
        except Exception:
            return MODE_EXPERT
        return mode if mode in ADJUST_MODES else MODE_EXPERT

    def get_mode(self):
        """``"beginner"`` or ``"expert"``."""
        return self._mode

    def set_mode(self, mode, persist=True):
        """Show Beginner or Expert controls; ValueError on another value.

        View only: never emits "changed" and never alters ``get_recipe()``
        — hidden controls keep their values and still render. Writes the
        mode to the settings (when the panel has them) unless
        ``persist`` is False.
        """
        if mode not in ADJUST_MODES:
            raise ValueError(
                f"adjust mode must be one of {', '.join(ADJUST_MODES)}, got {mode!r}"
            )
        self._mode = mode
        self._mode_loading = True
        try:
            self.mode_buttons[mode].set_active(True)
        finally:
            self._mode_loading = False
        for tool in self.tools.values():
            tool.set_expert(mode == MODE_EXPERT)
        if persist and self._settings is not None:
            self._settings.set(MODE_SETTINGS_KEY, mode)

    def _on_mode_toggled(self, button, mode):
        if self._mode_loading or not button.get_active():
            return
        if mode != self._mode:
            self.set_mode(mode)

    def _on_settings_changed(self, key, value):
        """``adjust_mode`` moved somewhere else: follow it (issue #87).

        The Preview window and the Edit pane each hold a panel over the
        SAME settings object, so a toggle in one reaches the other here.
        View only — like any mode switch it never emits "changed" and
        never alters ``get_recipe()`` — and it does not write the setting
        back (``persist=False``), so one toggle is one save.
        """
        if key != MODE_SETTINGS_KEY or value not in ADJUST_MODES:
            return
        if value != self._mode:
            self.set_mode(value, persist=False)

    # --- recipe I/O -------------------------------------------------------

    def set_recipe(self, recipe):
        """Show ``recipe``; ValueError when an op is neither registered
        nor a tool's op. Never emits.

        An op in ``ops.REGISTRY`` whose id has no panel tool is kept
        in ``self._passthrough`` (issue #75 seam) instead of raising;
        ``get_recipe`` puts it back. Tools whose op is absent get
        ``set_params(None)`` (their off state). Every widget update
        runs under the tool's ``_loading`` guard, so no handler can
        echo a change back out.
        """
        passthrough = []
        for op in recipe.ops:
            if op["op"] in self.tools:
                continue
            if op["op"] in ops.REGISTRY:
                passthrough.append(copy.deepcopy(op))
            else:
                raise ValueError(f"no AdjustmentPanel tool for op {op['op']!r}")
        self._source = recipe.source
        self._output = dict(recipe.output)
        self._passthrough = passthrough
        present = {op["op"]: op for op in recipe.ops}
        for op_id, tool in self.tools.items():
            params = present.get(op_id)
            if params is None:
                tool.load_params(None)
            else:
                tool.load_params(
                    {
                        key: value
                        for key, value in params.items()
                        if key not in ("op", "v")
                    }
                )

    def get_recipe(self):
        """NEW Recipe: ops in ops.CANONICAL_ORDER; source/output of set_recipe.

        Tool ops plus the passthrough ops set_recipe kept (issue #75
        seam), sorted into ``ops.CANONICAL_ORDER``.
        """
        ops_list = [
            op
            for op_id in ops.CANONICAL_ORDER
            if op_id in self.tools
            for op in [self.tools[op_id].get_op()]
            if op is not None
        ]
        ops_list.extend(copy.deepcopy(op) for op in self._passthrough)
        ops_list.sort(key=lambda op: ops.CANONICAL_ORDER.index(op["op"]))
        return Recipe(ops=ops_list, source=self._source, output=self._output)

    def passthrough_ops(self):
        """Deep copies of the kept registered ops (issue #75 seam).

        The ops ``set_recipe`` found in ``ops.REGISTRY`` but no panel
        tool owns; mutating the result never touches the panel.
        """
        return [copy.deepcopy(op) for op in self._passthrough]

    def has_tool(self, op_id):
        """True when a panel tool edits ``op_id``."""
        return op_id in self.tools

    def focus_tool(self, op_id):
        """Put the keyboard focus on ``op_id``'s tool; False when there is none.

        Grabs focus on the tool's first row so the enclosing
        ScrolledWindow scrolls to it, and marks that tool's rows with
        the ``guide-focus`` CSS class, removing it from every other
        tool's rows. In Beginner mode the focus goes to the tool's first
        SHOWN row; an Expert-only tool is marked but takes no focus
        (the guide never changes a setting, so it never flips the mode).
        """
        tool = self.tools.get(op_id)
        if tool is None:
            return False
        for other in self.tools.values():
            for row in other.rows:
                row.remove_css_class("guide-focus")
        for row in tool.rows:
            row.add_css_class("guide-focus")
        shown = [row for row in tool.rows if row.get_visible()]
        if shown:
            shown[0].grab_focus()
        return True

    def set_source_image(self, image):
        """Feed every histogram-bearing tool (a PIL image or None); never emits.

        Levels and Curves both draw a histogram of the same crop, and
        Selective colour computes its affected-area mask from it (issue
        #83); a tool without ``set_source_image`` is simply skipped.
        """
        for tool in self.tools.values():
            feed = getattr(tool, "set_source_image", None)
            if callable(feed):
                feed(image)

    def set_single_band(self, single_band):
        """Tell the tools the file has ONE grey channel; never emits.

        ``studio.render`` keeps an ``L`` file grey, so per-channel
        values cannot render there. Tools with ``set_single_band`` lock
        their per-channel controls while it is True (issue #78 review).
        """
        for tool in self.tools.values():
            lock = getattr(tool, "set_single_band", None)
            if callable(lock):
                lock(bool(single_band))

    def show_clipping(self):
        """True while the Levels card's ``Show clipping`` toggle is on."""
        levels_tool = self.tools.get("levels")
        return bool(levels_tool is not None and levels_tool.show_clipping())

    def show_affected_area(self):
        """True while Selective colour's ``Show affected area`` is on."""
        tool = self.tools.get("selective_color")
        return bool(tool is not None and tool.show_affected_area())

    def decorate_live_result(self, image):
        """What a page should DISPLAY for a live render ``image``.

        ``image`` itself; or, while Selective colour's ``Show affected
        area`` is on, a NEW grey image of the selected colour range's
        weight (issue #83), which takes precedence; or a NEW image with
        the clipped pixels marked while ``Show clipping`` is on (issue
        #77). Display only: the recipe, the render and every saved file
        are unaffected.
        """
        if image is None:
            return image
        if self.show_affected_area():
            return self.tools["selective_color"].affected_area_preview(
                image, self.get_recipe()
            )
        if not self.show_clipping():
            return image
        return ops.levels.overlay_clipping(image)

    def set_description(self, text):
        """The group's description line."""
        self._group.set_description(text)

    def set_editable(self, editable):
        """Grey the whole panel out (no exposure selected).

        Sets both the panel widget (so callers can check it) and its
        group (plan §2.6).
        """
        self.set_sensitive(bool(editable))
        self._group.set_sensitive(bool(editable))

    # --- wiring -----------------------------------------------------------

    def _on_tool_changed(self):
        self.emit("changed")

    def _on_tool_view_changed(self):
        self.emit("view-changed")
