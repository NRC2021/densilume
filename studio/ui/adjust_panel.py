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

The ``Auto tone`` rows at the top (issue #79, PAR-12) measure the
panel's source image AS LEVELS SEES IT — rendered through the recipe's
ops before ``levels`` (``studio.auto.auto_tone_for_recipe``) — and
write the result into the Levels and Curves tools, where it stays
visible and editable. One click is ONE "changed" emission, so pages
record it as one undo step.

Issue: https://github.com/NRC2021/densilume/issues/73
Issue: https://github.com/NRC2021/densilume/issues/79

Run from the repo root:

    python3 -m unittest tests.test_adjust_panel -v
    python3 -m unittest tests.test_auto -v
"""

import copy

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GObject, Gtk  # noqa: E402

from .. import auto, ops  # noqa: E402
from ..recipe import DEFAULT_OUTPUT, Recipe  # noqa: E402
from .tools import TOOL_CLASSES  # noqa: E402
from .tools._common import set_accessible_label, sync_source_button  # noqa: E402

#: The group's title (plan §6).
PANEL_TITLE = "Adjustments"

#: Auto tone strings (issue #79), documented verbatim in the user manual.
#: The tooltip names Levels and Curves so this Auto cannot be confused
#: with any other tool's automatic suggestion.
AUTO_ROW_TITLE = "Auto tone"
AUTO_ROW_SUBTITLE = (
    "Sets Levels and Curves below from this image — edit them afterwards"
)
AUTO_BUTTON_LABEL = "Auto"
AUTO_TOOLTIP = (
    "Set levels and curves automatically: per-channel black and white "
    f"points ({auto.DEFAULT_CLIP:g} % clipped at each end), mid gamma and "
    "colour-cast removal. The values stay editable in Levels and Curves"
)
AUTO_NO_SOURCE_TOOLTIP = (
    "Auto tone needs an image: open a file or select an exposure with a preview"
)
AUTO_STYLE_TITLE = "Auto style"
AUTO_STYLE_TOOLTIP = (
    "Used by the next Auto click. Neutral: levels only. Punchy: adds a "
    "gentle S curve. Soft: adds a gentle contrast-reducing curve"
)
AUTO_CAST_TITLE = "Auto cast removal"
AUTO_CAST_TOOLTIP = (
    "Used by the next Auto click. Grey world: the picture's average colour "
    "becomes neutral. White patch: its brightest and darkest parts become "
    "neutral"
)
AUTO_FAILED_SUBTITLE = "Auto tone could not measure this image: {message}"

#: Preset and cast-method ids in ComboRow order (``studio.auto`` owns
#: the vocabularies and their labels).
AUTO_PRESET_IDS = tuple(auto.PRESETS)
AUTO_CAST_IDS = tuple(auto.CAST_METHODS)

#: Auto measures a copy no larger than this (the live preview's bound).
AUTO_MEASURE_EDGE = 1200


class AdjustmentPanel(Gtk.Box):
    """Edits ONE Recipe; emits "changed" on every user edit (never on set_recipe)."""

    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        #: A view-only setting changed (the Levels card's clipping
        #: overlay, issue #77): redraw the last live result. Never a
        #: recipe change, so "changed" does not fire.
        "view-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, **kwargs):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0, **kwargs)
        self._group = Adw.PreferencesGroup(title=PANEL_TITLE)
        self.append(self._group)
        #: Carried over by set_recipe; get_recipe puts them on the
        #: recipe it returns (source may be None — it exists before
        #: the capture does).
        self._source = None
        self._output = dict(DEFAULT_OUTPUT)
        #: Registered ops with no panel tool, kept by set_recipe and
        #: put back by get_recipe (issue #75 seam). Deep copies in,
        #: deep copies out.
        self._passthrough = []
        #: The unadjusted image the pages feed (set_source_image) and
        #: whether it is a one-channel grey file (set_single_band):
        #: Auto tone's inputs (issue #79).
        self._source_image = None
        self._single_band = False
        self._build_auto_rows()
        #: op_id -> Tool, in display order (plan §2.6).
        self.tools = {}
        for tool_class in TOOL_CLASSES:
            tool = tool_class(self._on_tool_changed)
            self.tools[tool.OP_ID] = tool
            for row in tool.rows:
                self._group.add(row)
            if hasattr(tool, "on_view_changed"):
                tool.on_view_changed = self._on_tool_view_changed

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
                tool.set_params(None)
            else:
                tool.set_params(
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
        tool's rows.
        """
        tool = self.tools.get(op_id)
        if tool is None:
            return False
        for other in self.tools.values():
            for row in other.rows:
                row.remove_css_class("guide-focus")
        for row in tool.rows:
            row.add_css_class("guide-focus")
        if tool.rows:
            tool.rows[0].grab_focus()
        return True

    def set_source_image(self, image):
        """Feed every histogram-bearing tool (a PIL image or None); never emits.

        Levels and Curves both draw a histogram of the same crop; a
        tool without ``set_source_image`` is simply skipped. The image
        is also what ``Auto tone`` measures (issue #79): its button is
        enabled only while there is one.
        """
        self._source_image = image
        self._sync_auto_rows()
        for tool in self.tools.values():
            feed = getattr(tool, "set_source_image", None)
            if callable(feed):
                feed(image)

    def set_single_band(self, single_band):
        """Tell the tools the file has ONE grey channel; never emits.

        ``studio.render`` keeps an ``L`` file grey, so per-channel
        values cannot render there. Tools with ``set_single_band`` lock
        their per-channel controls while it is True (issue #78 review),
        and ``Auto tone`` then measures the luma and writes master
        values only (issue #79).
        """
        self._single_band = bool(single_band)
        for tool in self.tools.values():
            lock = getattr(tool, "set_single_band", None)
            if callable(lock):
                lock(bool(single_band))

    def show_clipping(self):
        """True while the Levels card's ``Show clipping`` toggle is on."""
        levels_tool = self.tools.get("levels")
        return bool(levels_tool is not None and levels_tool.show_clipping())

    def decorate_live_result(self, image):
        """What a page should DISPLAY for a live render ``image``.

        ``image`` itself, or a NEW image with the clipped pixels marked
        while ``Show clipping`` is on (issue #77). Display only: the
        recipe, the render and every saved file are unaffected.
        """
        if image is None or not self.show_clipping():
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

    # --- Auto tone (issue #79) -------------------------------------------

    def _build_auto_rows(self):
        """The ``Auto tone`` row (button) plus its style and cast choices."""
        self.auto_row = Adw.ActionRow(title=AUTO_ROW_TITLE)
        self.auto_button = Gtk.Button(label=AUTO_BUTTON_LABEL)
        self.auto_button.set_valign(Gtk.Align.CENTER)
        set_accessible_label(self.auto_button, "Auto tone: set levels and curves")
        self.auto_button.connect("clicked", lambda _button: self.apply_auto_tone())
        self.auto_row.add_suffix(self.auto_button)

        self.auto_style_row = Adw.ComboRow(
            title=AUTO_STYLE_TITLE,
            model=Gtk.StringList.new(
                [auto.PRESETS[key]["label"] for key in AUTO_PRESET_IDS]
            ),
        )
        self.auto_style_row.set_selected(AUTO_PRESET_IDS.index(auto.DEFAULT_PRESET))
        self.auto_style_row.set_tooltip_text(AUTO_STYLE_TOOLTIP)

        self.auto_cast_row = Adw.ComboRow(
            title=AUTO_CAST_TITLE,
            model=Gtk.StringList.new(
                [auto.CAST_METHODS[key] for key in AUTO_CAST_IDS]
            ),
        )
        self.auto_cast_row.set_selected(AUTO_CAST_IDS.index(auto.DEFAULT_CAST))
        self.auto_cast_row.set_tooltip_text(AUTO_CAST_TOOLTIP)

        # The choices only shape the NEXT Auto click: never a recipe
        # change, so they emit nothing.
        for row in (self.auto_row, self.auto_style_row, self.auto_cast_row):
            self._group.add(row)
        self._sync_auto_rows()

    def _sync_auto_rows(self, subtitle=None):
        has_source = self._source_image is not None
        sync_source_button(
            self.auto_button, has_source, AUTO_TOOLTIP, AUTO_NO_SOURCE_TOOLTIP
        )
        if subtitle is None:
            subtitle = AUTO_ROW_SUBTITLE if has_source else AUTO_NO_SOURCE_TOOLTIP
        self.auto_row.set_subtitle(subtitle)

    def apply_auto_tone(self):
        """Run Auto tone on the source image; True when Levels/Curves were set.

        Measures the source through the current recipe's ops before
        ``levels`` (``studio.auto.auto_tone_for_recipe``) with the
        chosen style and cast method, loads the result into the Levels
        and Curves tools (whose ``set_params`` never emit) and then
        emits "changed" exactly ONCE — one undo step. With no source
        image nothing happens; a measurement that fails is reported in
        the row's subtitle and changes nothing.
        """
        if self._source_image is None:
            return False
        preset = AUTO_PRESET_IDS[self.auto_style_row.get_selected()]
        cast = AUTO_CAST_IDS[self.auto_cast_row.get_selected()]
        try:
            result = auto.auto_tone_for_recipe(
                self._source_image,
                self.get_recipe(),
                cast=cast,
                preset=preset,
                max_edge=AUTO_MEASURE_EDGE,
                single_band=self._single_band,
            )
        except ValueError as exc:
            self._sync_auto_rows(AUTO_FAILED_SUBTITLE.format(message=exc))
            return False
        self._sync_auto_rows()
        self.tools["levels"].set_params(result["levels"])
        self.tools["curves"].set_params(result["curves"])
        self.emit("changed")
        return True

    # --- wiring -----------------------------------------------------------

    def _on_tool_changed(self):
        self.emit("changed")

    def _on_tool_view_changed(self):
        self.emit("view-changed")
