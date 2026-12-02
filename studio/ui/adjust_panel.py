"""Reusable AdjustmentPanel: one Recipe, six software ops (issue #73, PAR-03).

The panel edits ONE :class:`studio.recipe.Recipe` and emits ``changed``
on every user edit — never from ``set_recipe``. The Preview window
embeds it now; the Edit workspace (#75) reuses it later. It knows
nothing about exposures, scanners or windows: the window writes the
recipe back into the exposure dict through
``recipe.exposure_settings_from_recipe()`` (plan decision 1).

Issue: https://github.com/NRC2021/densilume/issues/73

Run from the repo root:

    python3 -m unittest tests.test_adjust_panel -v
"""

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
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ())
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
        #: op_id -> Tool, in display order (plan §2.6).
        self.tools = {}
        for tool_class in TOOL_CLASSES:
            tool = tool_class(self._on_tool_changed)
            self.tools[tool.OP_ID] = tool
            for row in tool.rows:
                self._group.add(row)

    # --- recipe I/O -------------------------------------------------------

    def set_recipe(self, recipe):
        """Show ``recipe``; ValueError when an op has no tool. Never emits.

        Tools whose op is absent get ``set_params(None)`` (their off
        state). Every widget update runs under the tool's ``_loading``
        guard, so no handler can echo a change back out.
        """
        for op in recipe.ops:
            if op["op"] not in self.tools:
                raise ValueError(f"no AdjustmentPanel tool for op {op['op']!r}")
        self._source = recipe.source
        self._output = dict(recipe.output)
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
        """NEW Recipe: ops in ops.CANONICAL_ORDER; source/output of set_recipe."""
        ops_list = [
            op
            for op_id in ops.CANONICAL_ORDER
            if op_id in self.tools
            for op in [self.tools[op_id].get_op()]
            if op is not None
        ]
        return Recipe(ops=ops_list, source=self._source, output=self._output)

    def set_source_image(self, image):
        """Feed the levels histogram (a PIL image or None); never emits."""
        self.tools["levels"].set_source_image(image)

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
