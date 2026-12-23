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

Issue: https://github.com/NRC2021/densilume/issues/73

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

#: The group's title (plan §6).
PANEL_TITLE = "Adjustments"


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
        #: op_id -> Tool, in display order (plan §2.6).
        self.tools = {}
        for tool_class in TOOL_CLASSES:
            tool = tool_class(self._on_tool_changed)
            self.tools[tool.OP_ID] = tool
            for row in tool.rows:
                self._group.add(row)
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
        kind = (recipe.source or {}).get("kind")
        for tool in self.tools.values():
            # Tools whose starting values depend on the source kind
            # (the negative conversion, issue #88); never emits.
            set_kind = getattr(tool, "set_source_kind", None)
            if callable(set_kind):
                set_kind(kind)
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

    def live_view(self, recipe=None):
        """What the live-preview worker draws for a result, or None (issue #295).

        Call it on the GTK thread when requesting a render of ``recipe``
        (default: :meth:`get_recipe`) and pass it as the request's
        ``view``. While Selective colour's ``Show affected area`` is on it
        is that tool's mask drawing (a snapshot of the crop, the values,
        the range and ``recipe``); while only ``Show clipping`` is on it
        marks the clipped pixels; otherwise None. The callable touches no
        widget, so it runs on the worker and the GTK thread only makes the
        texture.
        """
        if self.show_affected_area():
            if recipe is None:
                recipe = self.get_recipe()
            return self.tools["selective_color"].affected_area_view(recipe)
        if self.show_clipping():
            return ops.levels.overlay_clipping
        return None

    def decorate_live_result(self, image, shown=None):
        """What a page should DISPLAY for a live render ``image``.

        ``shown`` is what the worker already drew for it from
        :meth:`live_view` (issue #295); when given, it is returned as it
        is and nothing is drawn here. Without it:

        ``image`` itself; or, while Selective colour's ``Show affected
        area`` is on, a NEW grey image of the selected colour range's
        weight (issue #83), which takes precedence; or a NEW image with
        the clipped pixels marked while ``Show clipping`` is on (issue
        #77). Display only: the recipe, the render and every saved file
        are unaffected.

        Every page calls this on the main thread for each live result, so
        it also passes the engines the render recorded (the image's
        ``info[ops.ENGINES_INFO_KEY]``) to each tool with
        ``set_live_engines`` — a label then names the engine that ran,
        not one guessed in advance (issue #85 review).
        """
        if image is None:
            return image
        engines = image.info.get(ops.ENGINES_INFO_KEY) or {}
        for tool in self.tools.values():
            report = getattr(tool, "set_live_engines", None)
            if callable(report):
                report(engines)
        if self.show_affected_area():
            if shown is not None:
                return shown
            return self.live_view()(image)
        if not self.show_clipping():
            return image
        return shown if shown is not None else ops.levels.overlay_clipping(image)

    def set_pick_handler(self, handler):
        """Route every tool's pipette toggle to ``handler(kind_or_None)`` (issue #80).

        The page owns the canvas, so it arms the pick; the panel only
        forwards the request. None disconnects every pipette.
        """
        for tool in self.tools.values():
            tool.on_pick_request = handler

    def show_armed(self, kind):
        """Show ``kind``'s pipette on and every other off (None: all off); never emits."""
        for tool in self.tools.values():
            tool.show_armed(kind)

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
