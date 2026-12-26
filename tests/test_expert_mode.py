"""Issue #87 (PAR-20) — Expert numeric entry and the Beginner/Expert toggle.

Acceptance:

1. ``ExpertModeRegistryTests`` walks ``studio.ops.REGISTRY`` and asserts
   that every parameter of every op with a panel tool has a numeric
   control (``Adw.SpinRow`` / ``Gtk.SpinButton``) shown in Expert mode.
   The only exceptions are the two REVIEWED lists below — never a silent
   skip: ``NO_PANEL_TOOL`` (registered ops edited somewhere other than
   the Adjustments panel) and ``NOT_NUMERIC`` (``choice``/``bool``/
   ``points`` params whose control is not a number field).
2. The toggle persists across a restart (``ModePersistenceTests`` here,
   plus ``tests/test_settings.py``).

Also: Beginner shows exactly the essential rows (River's decision),
switching modes never emits "changed" nor alters ``get_recipe()``, and
per-control / per-tool reset each emit once and restore the defaults.
Sharpen's own ``Reset`` and the resets of its radius and threshold
(issue #98's rows, which are not in the op's ``PARAMS``) are
``SharpenResetTests``.

A tool merged later is covered automatically when its params are
``int``/``number``/``number3`` (an automatic Expert row is built from the
op's ``PARAMS``). When this test names an op and param, see the
``Tool`` docstring in ``studio/ui/tools/_common.py`` for the fix.

GUI tests skip without a display; nothing touches the scanner or an
installed converter.

Issue: https://github.com/NRC2021/densilume/issues/87

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_expert_mode -v
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

if GTK_AVAILABLE:
    from gi.repository import Adw, Gtk

    from studio import filmprofiles, ops
    from studio import recipe as recipe_module
    from studio.ops import sharpen as sharpen_op
    from studio.settings import Settings
    from studio.ui import preview_window as preview_window_module
    from studio.ui.adjust_panel import AdjustmentPanel
    from studio.ui.tools import _common as tools_common
    from studio.ui.tools.film_look_tool import FilmLookTool
    from studio.ui.tools.neutral_tool import NeutralTool
    from studio.ui.tools.saturation_panel import SaturationTool
    from studio.ui.tools.sharpen_tool import NEW_EDIT_MODE, PRESET_NAMES
    from tests.test_number_fields_exact import _FocusBase
else:  # keeps the class statements below importable without GTK
    _FocusBase = unittest.TestCase

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Registered ops that have NO Adjustments-panel tool, and where they are
#: edited instead. Reviewed list (issue #87): a new op without a tool
#: must be added here with its reason, or get a tool in TOOL_CLASSES.
NO_PANEL_TOOL = {
    "retouch": "clone/heal strokes painted on the Edit pane's canvas "
    "(studio/ui/retouch_brush.py); its PARAMS are empty",
    "densitometer": "pinned points, edited by the densitometer view "
    "(studio/ui/densitometer_view.py), measurement-only",
    "descreen": "no panel tool on main yet (issue #99 landed the op only); "
    "a loaded step is kept as it is (the panel's passthrough)",
}

#: (op, param) pairs that are not numbers, so Expert mode has no number
#: field for them. Reviewed list (issue #87): only choice/bool/points
#: kinds may appear, each with the control that edits it.
NOT_NUMERIC = {
    ("film_look", "profile"): "choice: picked in the Film profile dropdown",
    ("color_balance", "preserve_luminosity"): "bool: the Preserve luminosity switch",
    ("to_grey", "output"): "choice: the Grey output row",
}

#: (op, param) pairs that are informational records, never typed: the
#: tool writes them itself, so they get no row (each must be a ``number``
#: param listed in that tool's ``INFO_PARAMS``). Reviewed list (Luz's
#: PR #166 note on #154).
INFORMATIONAL = {
    ("invert", "auto_clip_pct"): "the clip % Auto used; shown on the Auto row",
    ("adaptive_contrast", "auto_clip_pct"): "the clip % Auto used; shown on "
    "the Auto row",
}

#: Ops whose identity ignores some params: Selective colour's ``width``
#: and custom-range centres change nothing until a range has a hue,
#: saturation or lightness (issue #83); Adaptive contrast's ``Mask size``
#: changes nothing while every strength is 0 (issue #85); Noise
#: reduction's ``detail`` changes nothing while both strengths are 0;
#: Sharpen's radius and threshold change nothing while the amount is 0
#: (issue #98).
#: An edit to them alone puts no op in the recipe, so the numeric-entry
#: and reset tests start these ops from the params below instead of the
#: schema defaults. Reviewed list (merge of main into #166).
ACTIVE_START = {
    "selective_color": {"red_hue": 10.0},
    "adaptive_contrast": {"shadow_lift": 0.5},
    "noise_reduction": {"luminance": 50.0},
    "sharpen": {"amount": 1.0},
}


def start_params(op_id):
    """The params the numeric-entry and reset tests load ``op_id`` with."""
    return ops.get(op_id).validate(dict(ACTIVE_START.get(op_id, {})))

#: The kinds that may be listed in NOT_NUMERIC.
NOT_NUMERIC_KINDS = ("choice", "bool", "points")

#: River's decision (issue #87): the rows Beginner mode shows, per tool
#: on main — the Levels histogram card and master rows, White balance,
#: Saturation and Sharpen. (The histogram joined Beginner by River's
#: decision on PR #166.) Negative conversion's switch and Auto row, and
#: Saturation without Vibrance, are the PR #166 plan's defaults for
#: River's Q1 and Q2.
BEGINNER_ROWS = {
    "invert": ("switch_row", "auto_row"),
    "levels": ("card", "black_row", "mid_row", "white_row"),
    "saturation": ("saturation_row",),
    "neutral": ("row",),
    "sharpen": ("row",),
}

#: Ops River also named for Beginner that have no panel tool yet: the
#: Auto tone rows are the panel's own, not a tool's.
BEGINNER_OPS_PENDING = frozenset(("auto_tone",))

#: The numeric widget types that count as a "numeric control".
#: (Resolved lazily: Gtk/Adw are only importable with GTK.)
def _numeric_types():
    return (Adw.SpinRow, Gtk.SpinButton)


def full_recipe():
    """Every tool on: the six legacy ops, a curve, the colour tools, the
    negative conversion, black and white, adaptive contrast and noise
    reduction. (No densitometer: it has no panel tool.)"""
    built = recipe_module.exposure_to_recipe(
        {
            "levels": (10, 2.0, 200),
            "profile": filmprofiles.PROFILES[0]["id"],
            "sharpen": 2.5,
            "grain": 3,
            "heal": True,
            "heal_sensitivity": 62.5,
            "wb_gains": (1.15, 0.95, 0.9),
        }
    )
    curve = {
        "op": "curves",
        "v": 1,
        "master": [[0, 0], [128, 150], [255, 255]],
        "r": [[0, 0], [255, 255]],
        "g": [[0, 0], [255, 255]],
        "b": [[0, 0], [255, 255]],
    }
    colour = [
        {"op": "color_balance", "v": 1, "shadows": [10.0, 0.0, -10.0]},
        {"op": "saturation", "v": 1, "saturation": 0.25, "vibrance": 0.5},
        {"op": "selective_color", "v": 1, "red_hue": 10.0},
        {"op": "invert", "v": 1},
        {"op": "to_grey", "v": 1},
        {"op": "adaptive_contrast", "v": 1, "shadow_lift": 0.3},
        {"op": "noise_reduction", "v": 1, "luminance": 20.0},
    ]
    ops_list = sorted(
        [*built.ops, ops.validate_op(curve), *(ops.validate_op(op) for op in colour)],
        key=lambda op: ops.CANONICAL_ORDER.index(op["op"]),
    )
    return recipe_module.Recipe(ops=ops_list)


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for widget-building test classes."""

    @classmethod
    def setUpClass(cls):
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI tests: {exc}")

    def make_panel(self, settings=None):
        panel = AdjustmentPanel(settings=settings)
        self.changes = []
        panel.connect("changed", lambda _panel: self.changes.append(1))
        return panel

    def shown(self, widget, panel):
        """True when ``widget`` and every ancestor up to ``panel`` is visible."""
        while widget is not None and widget is not panel:
            if not widget.get_visible():
                return False
            widget = widget.get_parent()
        return True


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ExpertModeRegistryTests(_DisplayTestCase):
    """Acceptance 1: every registry param has a numeric control in Expert mode."""

    def setUp(self):
        self.panel = self.make_panel()
        self.panel.set_mode("expert")

    def test_every_registry_param_has_a_numeric_control(self):
        for op_id, module in ops.REGISTRY.items():
            tool = self.panel.tools.get(op_id)
            if tool is None:
                self.assertIn(
                    op_id,
                    NO_PANEL_TOOL,
                    f"op {op_id!r} is in ops.REGISTRY but has no AdjustmentPanel "
                    "tool: add a Tool to studio/ui/tools TOOL_CLASSES, or list "
                    "it in NO_PANEL_TOOL (tests/test_expert_mode.py) with the "
                    "reason",
                )
                continue
            controls = tool.numeric_controls()
            for param in module.PARAMS:
                with self.subTest(op=op_id, param=param.name):
                    if (op_id, param.name) in NOT_NUMERIC:
                        continue
                    if (op_id, param.name) in INFORMATIONAL:
                        self.assertNotIn(param.name, controls)
                        continue
                    widgets = controls.get(param.name, [])
                    tool.show_param(param.name)   # a shared field shows this param
                    self.assertTrue(
                        widgets,
                        f"{op_id}.{param.name} ({param.kind}) has no numeric "
                        f"control in Expert mode: map it to the tool's own "
                        f"SpinRow/SpinButton in {type(tool).__name__}."
                        "NUMERIC_CONTROLS, or — choice/bool/points only — list "
                        "it in NOT_NUMERIC (tests/test_expert_mode.py) with "
                        "the control that edits it",
                    )
                    for widget in widgets:
                        self.assertIsInstance(
                            widget,
                            _numeric_types(),
                            f"{op_id}.{param.name}: {type(widget).__name__} is "
                            "not a numeric field (Adw.SpinRow / Gtk.SpinButton)",
                        )
                        self.assertTrue(
                            self.shown(widget, self.panel),
                            f"{op_id}.{param.name}: its numeric control is "
                            "hidden in Expert mode",
                        )

    def test_reviewed_lists_are_not_stale(self):
        for op_id in NO_PANEL_TOOL:
            self.assertIn(op_id, ops.REGISTRY, f"NO_PANEL_TOOL names {op_id!r}")
            self.assertNotIn(
                op_id, self.panel.tools, f"{op_id!r} has a tool now: drop it"
            )
        for (op_id, name), _reason in NOT_NUMERIC.items():
            params = {param.name: param for param in ops.get(op_id).PARAMS}
            self.assertIn(name, params, f"NOT_NUMERIC names {op_id}.{name}")
            self.assertIn(
                params[name].kind,
                NOT_NUMERIC_KINDS,
                f"{op_id}.{name} is a {params[name].kind}: it needs a number field",
            )
        for (op_id, name), _reason in INFORMATIONAL.items():
            params = {param.name: param for param in ops.get(op_id).PARAMS}
            self.assertIn(name, params, f"INFORMATIONAL names {op_id}.{name}")
            self.assertEqual(params[name].kind, "number", f"{op_id}.{name}")
            self.assertIn(
                name,
                self.panel.tools[op_id].INFO_PARAMS,
                f"INFORMATIONAL names {op_id}.{name}, which the tool does "
                "not list in INFO_PARAMS",
            )
        for op_id, tool in self.panel.tools.items():
            for name in tool.INFO_PARAMS:
                self.assertIn(
                    (op_id, name),
                    INFORMATIONAL,
                    f"{type(tool).__name__}.INFO_PARAMS names {name!r}: "
                    "review it into INFORMATIONAL with its reason",
                )
            schema = {param.name: param for param in ops.get(op_id).PARAMS}
            for name in tool.CONTROL_SCALES:
                self.assertIn(name, schema, f"CONTROL_SCALES names {op_id}.{name}")
            for name, titles in tool.COMPONENT_TITLES.items():
                self.assertEqual(schema[name].kind, "number3", f"{op_id}.{name}")
                self.assertEqual(len(titles), 3, f"{op_id}.{name}")
        for op_id, tool in self.panel.tools.items():
            params = {param.name for param in ops.get(op_id).PARAMS}
            for name in tool.PARAM_STEPS:
                self.assertIn(
                    name,
                    params,
                    f"{type(tool).__name__}.PARAM_STEPS names {op_id}.{name}, "
                    "which the op does not declare: drop it or fix the name",
                )

    def test_each_numeric_control_edits_its_param_once(self):
        """Typing a value in any scalar control changes that param, one emit.

        The value is typed in the field's own units and range (a percent
        field, a Hue shift limited by the range width) and read back in
        the op's (``CONTROL_SCALES``); ``show_param`` first makes a
        shared field edit the param under test.
        """
        for op_id, tool in self.panel.tools.items():
            module = ops.get(op_id)
            schema = {param.name: param for param in module.PARAMS}
            for name, widgets in tool.numeric_controls().items():
                param = schema.get(name)
                if param is None or param.kind not in ("int", "number", "number3"):
                    continue   # points: the curve tests drive In / Out
                for index, widget in enumerate(widgets):
                    with self.subTest(op=op_id, param=name, control=index):
                        tool.load_params(start_params(op_id))
                        tool.show_param(name)
                        adjustment = widget.get_adjustment()
                        lower, upper = adjustment.get_lower(), adjustment.get_upper()
                        typed = round(lower + (upper - lower) / 4.0, widget.get_digits())
                        target = typed / tool.control_scale(name)
                        if param.kind == "int":
                            target = round(target)
                        self.changes.clear()
                        widget.set_value(typed)
                        self.assertEqual(len(self.changes), 1)
                        value = tool.get_op()[name]
                        if param.kind == "number3":
                            value = value[index]
                        self.assertAlmostEqual(value, target, places=2)

    def test_a_new_tool_gets_an_automatic_numeric_row(self):
        """A Tool with only a slider still gets Expert numeric entry."""

        class SliderOnlyGrain(tools_common.Tool):
            OP_ID = "grain"

            def __init__(self, on_changed):
                super().__init__(on_changed)
                self.scale = Gtk.Scale.new_with_range(
                    Gtk.Orientation.HORIZONTAL, 0, 7, 1
                )
                self.scale.connect("value-changed", lambda _s: self._emit())
                self.rows = [self.scale]

            def set_params(self, params):
                self._loading = True
                try:
                    self.scale.set_value((params or {}).get("strength", 0))
                finally:
                    self._loading = False

            def _params(self):
                strength = int(self.scale.get_value())
                return {"strength": strength} if strength else None

        changes = []
        tool = SliderOnlyGrain(lambda: changes.append(1))
        tool.setup_expert_controls()
        rows = tool.numeric_controls()["strength"]
        self.assertEqual(len(rows), 1)
        self.assertIsInstance(rows[0], Adw.SpinRow)
        self.assertIn(rows[0], tool.rows)
        rows[0].set_value(4)
        self.assertEqual(changes, [1])
        self.assertEqual(tool.get_op(), {"op": "grain", "v": 1, "strength": 4})
        tool.scale.set_value(2)   # the slider moves the number too
        self.assertEqual(rows[0].get_value(), 2)
        self.assertEqual(tool.ESSENTIAL_ROWS, ())   # Expert-only by default

    def test_gain_rows_step_a_hundredth(self):
        """The gains run 0 to 255 but sit near 1.00 (issue #87 probe):
        the automatic step of 1.00 took 1.00 to 2.00 on one arrow press.
        """
        for row in self.panel.tools["neutral"].numeric_controls()["gains"]:
            with self.subTest(row=row.get_title()):
                self.assertEqual(
                    row.get_adjustment().get_step_increment(), 0.01
                )
                self.assertEqual(row.get_digits(), 2)


def _bare_tool(op_id, **declarations):
    """A Tool subclass for ``op_id`` with no widgets of its own.

    ``set_params`` / ``_params`` keep the params in a dict, so the
    automatic rows are the only controls; ``declarations`` become class
    attributes (``INFO_PARAMS``, ``COMPONENT_TITLES``, ...).
    """

    def set_params(self, params):
        self.values = dict(params) if params else None

    def _params(self):
        return self.values

    def init(self, on_changed):
        tools_common.Tool.__init__(self, on_changed)
        self.values = None
        holder = Adw.ActionRow(title=op_id)
        self.rows = [holder]

    attrs = {
        "OP_ID": op_id,
        "__init__": init,
        "set_params": set_params,
        "_params": _params,
        **declarations,
    }
    return type(f"Bare_{op_id}", (tools_common.Tool,), attrs)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SharedMechanismTests(_DisplayTestCase):
    """The ``Tool`` declarations added for the tools merged from main
    (Luz's PR #166 review): each has a default that changes nothing.
    """

    def test_a_list_attribute_maps_every_component(self):
        class Gains(_bare_tool("neutral", NUMERIC_CONTROLS={"gains": ("spins",)})):
            def __init__(self, on_changed):
                super().__init__(on_changed)
                self.spins = [Gtk.SpinButton.new_with_range(0, 255, 0.01) for _ in range(3)]

        tool = Gains(lambda: None)
        tool.setup_expert_controls()
        self.assertEqual(tool.numeric_controls()["gains"], tool.spins)
        self.assertEqual(tool._auto_rows, [])   # declared: no automatic rows

    def test_a_dict_attribute_maps_one_field_per_param(self):
        names = ("saturation", "vibrance")

        class Rows(_bare_tool(
            "saturation", NUMERIC_CONTROLS={name: ("by_param",) for name in names}
        )):
            def __init__(self, on_changed):
                super().__init__(on_changed)
                self.by_param = {name: Adw.SpinRow() for name in names}

        tool = Rows(lambda: None)
        tool.setup_expert_controls()
        controls = tool.numeric_controls()
        for name in names:
            self.assertEqual(controls[name], [tool.by_param[name]])
        self.assertEqual(tool._auto_rows, [])

    def test_info_params_get_no_row(self):
        tool = _bare_tool("adaptive_contrast", INFO_PARAMS=("auto_clip_pct",))(
            lambda: None
        )
        tool.setup_expert_controls()
        controls = tool.numeric_controls()
        self.assertNotIn("auto_clip_pct", controls)
        self.assertIn("shadow_lift", controls)   # the other params still do

    def test_component_titles_name_the_number3_rows(self):
        titles = ("Cyan–Red", "Magenta–Green", "Yellow–Blue")
        tool = _bare_tool(
            "color_balance", COMPONENT_TITLES={"shadows": titles}
        )(lambda: None)
        tool.setup_expert_controls()
        controls = tool.numeric_controls()
        self.assertEqual(
            [row.get_title() for row in controls["shadows"]],
            ["Shadows (Cyan–Red)", "Shadows (Magenta–Green)", "Shadows (Yellow–Blue)"],
        )
        # Unlisted number3 params keep red / green / blue.
        self.assertEqual(controls["midtones"][0].get_title(), "Midtones (red)")

    def test_defaults_change_nothing(self):
        tool = _bare_tool("grain")(lambda: None)
        tool.setup_expert_controls()
        self.assertIsNone(tool.show_param("strength"))
        self.assertEqual(tool.control_scale("strength"), 1.0)
        self.assertEqual(tool.INFO_PARAMS, ())
        self.assertEqual(tool.COMPONENT_TITLES, {})
        self.assertEqual(len(tool.numeric_controls()["strength"]), 1)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class MergedToolMetadataTests(_DisplayTestCase):
    """The tools merged from main map their own rows (Luz's PR #166 review)."""

    def setUp(self):
        self.panel = self.make_panel()
        self.panel.set_mode("expert")

    def auto_titles(self, op_id):
        return [row.get_title() for row, _param, _index in self.panel.tools[op_id]._auto_rows]

    def test_colour_balance_rows_are_titled_by_axis(self):
        titles = self.auto_titles("color_balance")
        self.assertEqual(len(titles), 9)
        self.assertEqual(titles[0], "Shadows (Cyan–Red)")
        self.assertEqual(titles[4], "Midtones (Magenta–Green)")
        self.assertEqual(titles[8], "Highlights (Yellow–Blue)")
        row = self.panel.tools["color_balance"]._auto_rows[0][0]
        self.assertEqual(row.get_subtitle(), "Colour balance · -100 to 100")

    def test_colour_balance_reset_sits_on_the_first_card_header(self):
        tool = self.panel.tools["color_balance"]
        self.assertIs(tool.tool_reset_button.get_parent(), tool.header)
        self.assertIs(tool.header.get_parent(), tool.rows[0])

    def test_selective_colour_has_no_automatic_rows(self):
        tool = self.panel.tools["selective_color"]
        self.assertEqual(tool._auto_rows, [])
        controls = tool.numeric_controls()
        self.assertEqual(controls["red_hue"], [tool.hue_row])
        self.assertEqual(controls["custom2_center"], [tool.center_row])
        self.assertEqual(controls["width"], [tool.width_row])

    def test_selective_colour_custom_hue_resets_to_its_range_centre(self):
        tool = self.panel.tools["selective_color"]
        tool.load_params({"red_hue": 10.0, "custom2_center": 100.0})
        tool.show_param("custom2_center")
        self.assertEqual(tool.selected_range(), "custom2")
        self.changes.clear()
        tool.control_reset_buttons[tool.center_row].emit("clicked")
        self.assertEqual(self.changes, [1])
        self.assertEqual(tool.get_op()["custom2_center"], 210.0)

    def test_show_param_is_view_only(self):
        tool = self.panel.tools["selective_color"]
        tool.load_params({"red_hue": 10.0})
        before = tool.get_op()
        tool.show_param("blue_lightness")
        self.assertEqual(tool.selected_range(), "blue")
        self.assertEqual(tool.get_op(), before)
        self.assertEqual(self.changes, [])

    def test_no_auto_clip_row(self):
        for op_id in ("invert", "adaptive_contrast"):
            with self.subTest(op=op_id):
                self.assertNotIn("Auto clip pct", self.auto_titles(op_id))
                self.assertEqual(self.panel.tools[op_id]._auto_rows, [])

    def test_merged_tools_build_no_duplicate_rows(self):
        for op_id in ("invert", "noise_reduction", "to_grey", "adaptive_contrast"):
            with self.subTest(op=op_id):
                self.assertEqual(self.panel.tools[op_id]._auto_rows, [])

    def test_negative_conversion_boxes_have_no_reset_of_their_own(self):
        tool = self.panel.tools["invert"]
        for spin in tool.base_spins + tool.black_spins + tool.white_spins:
            self.assertNotIn(spin, tool.control_reset_buttons)
        self.assertIn(tool.gamma_row, tool.control_reset_buttons)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ReviewFollowUpTests(_DisplayTestCase):
    """Luz's smaller PR #166 review points, with the plan's defaults for
    River's Q4, Q5 and Q7.
    """

    def setUp(self):
        self.panel = self.make_panel()
        self.panel.set_mode("expert")
        self.view_changes = []
        self.panel.connect("view-changed", lambda _p: self.view_changes.append(1))

    def test_a_typed_gain_removes_the_neutral_points(self):
        neutral = self.panel.tools["neutral"]
        marker_redraws = []
        neutral.on_points_changed = lambda: marker_redraws.append(1)
        neutral.add_point({"x": 0.25, "y": 0.5, "rgb": [240, 100, 38]})
        self.assertTrue(neutral.points())
        self.changes.clear()
        marker_redraws.clear()
        neutral.numeric_controls()["gains"][1].set_value(1.5)
        self.assertEqual(len(self.changes), 1)
        self.assertEqual(neutral.points(), [])
        self.assertTrue(marker_redraws)          # the canvas drops the markers
        op = neutral.get_op()
        self.assertNotIn("points", op)
        self.assertEqual(op["gains"][1], 1.5)

    def test_resetting_each_gain_to_one_turns_white_balance_off(self):
        neutral = self.panel.tools["neutral"]
        neutral.set_gains([1.2, 0.9, 1.1])
        rows = neutral.numeric_controls()["gains"]
        for row in rows:
            neutral.control_reset_buttons[row].emit("clicked")
        self.assertIsNone(neutral.get_op())
        self.assertEqual(
            [op["op"] for op in self.panel.get_recipe().ops if op["op"] == "neutral"], []
        )

    def test_show_clipping_is_suspended_in_beginner_and_back_in_expert(self):
        levels = self.panel.tools["levels"]
        levels.clipping_toggle.set_active(True)
        self.assertTrue(self.panel.show_clipping())
        self.view_changes.clear()
        self.panel.set_mode("beginner")
        self.assertFalse(self.panel.show_clipping())
        self.assertEqual(self.view_changes, [1])     # the overlay is redrawn off
        self.panel.set_mode("expert")
        self.assertTrue(self.panel.show_clipping())
        self.assertEqual(self.view_changes, [1, 1])
        self.assertEqual(self.changes, [])           # view only

    def test_show_clipping_left_off_stays_off(self):
        self.panel.set_mode("beginner")
        self.panel.set_mode("expert")
        self.assertFalse(self.panel.show_clipping())
        self.assertEqual(self.view_changes, [])

    def test_show_affected_area_is_suspended_in_beginner_and_back_in_expert(self):
        selective = self.panel.tools["selective_color"]
        selective.mask_row.set_active(True)
        self.assertTrue(self.panel.show_affected_area())
        self.view_changes.clear()
        self.panel.set_mode("beginner")
        self.assertFalse(self.panel.show_affected_area())
        self.assertEqual(self.view_changes, [1])     # the mask is redrawn off
        self.panel.set_mode("expert")
        self.assertTrue(self.panel.show_affected_area())
        self.assertEqual(self.view_changes, [1, 1])
        self.assertEqual(self.changes, [])           # view only

    def test_show_affected_area_left_off_stays_off(self):
        self.panel.set_mode("beginner")
        self.panel.set_mode("expert")
        self.assertFalse(self.panel.show_affected_area())
        self.assertEqual(self.view_changes, [])

    def test_a_grey_file_opened_in_beginner_drops_the_suspended_mask(self):
        selective = self.panel.tools["selective_color"]
        selective.mask_row.set_active(True)
        self.panel.set_mode("beginner")
        selective.set_single_band(True)          # a grey file: no colour to show
        self.panel.set_mode("expert")
        self.assertFalse(self.panel.show_affected_area())

    def test_the_mode_switch_works_while_the_panel_is_not_editable(self):
        invert = self.panel.tools["invert"]
        self.assertFalse(invert.gamma_row.get_sensitive())   # off: its own grey
        self.panel.set_editable(False)
        self.assertFalse(self.panel.is_editable())
        for button in self.panel.mode_buttons.values():
            self.assertTrue(button.is_sensitive())
        self.assertFalse(self.panel.tools["sharpen"].row.is_sensitive())
        self.assertFalse(self.panel.auto_row.is_sensitive())
        self.panel.mode_buttons["beginner"].set_active(True)
        self.assertEqual(self.panel.get_mode(), "beginner")
        self.panel.set_editable(True)
        self.assertTrue(self.panel.is_editable())
        self.assertTrue(self.panel.tools["sharpen"].row.is_sensitive())
        self.assertFalse(invert.gamma_row.get_sensitive())   # still the tool's call
        self.assertEqual(self.changes, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class BeginnerModeTests(_DisplayTestCase):
    """Beginner shows the essentials; a mode switch is view-only."""

    def setUp(self):
        self.panel = self.make_panel()

    def test_beginner_shows_exactly_the_essential_rows(self):
        self.panel.set_mode("beginner")
        for op_id, tool in self.panel.tools.items():
            with self.subTest(op=op_id):
                shown = [row for row in tool.rows if row.get_visible()]
                self.assertEqual(shown, tool.essential_rows())

    def test_essential_rows_follow_rivers_decision(self):
        for op_id, tool in self.panel.tools.items():
            with self.subTest(op=op_id):
                if op_id in BEGINNER_ROWS:
                    self.assertEqual(tool.ESSENTIAL_ROWS, BEGINNER_ROWS[op_id])
                elif op_id not in BEGINNER_OPS_PENDING:
                    self.assertEqual(
                        tool.ESSENTIAL_ROWS,
                        (),
                        f"{op_id!r} is Expert-only by River's decision (#87): "
                        "Beginner is Auto tone, Levels master, White balance, "
                        "Saturation and Sharpen",
                    )
                for row in tool.essential_rows():
                    self.assertIn(row, tool.rows)

    def test_expert_shows_every_row_again(self):
        self.panel.set_mode("beginner")
        self.panel.set_mode("expert")
        self.assertTrue(self.panel.tools["curves"].card.get_visible())
        self.assertTrue(self.panel.tools["levels"].card.get_visible())
        for row in self.panel.tools["neutral"].numeric_controls()["gains"]:
            self.assertTrue(row.get_visible())

    def test_mode_switch_never_emits_or_changes_the_recipe(self):
        self.panel.set_recipe(full_recipe())
        before = self.panel.get_recipe().to_dict()
        for mode in ("beginner", "expert", "beginner"):
            self.panel.set_mode(mode)
            self.assertEqual(self.panel.get_recipe().to_dict(), before)
        self.panel.mode_buttons["expert"].set_active(True)
        self.panel.mode_buttons["beginner"].set_active(True)
        self.assertEqual(self.panel.get_mode(), "beginner")
        self.assertEqual(self.panel.get_recipe().to_dict(), before)
        self.assertEqual(self.changes, [])

    def test_set_mode_rejects_an_unknown_mode(self):
        with self.assertRaises(ValueError):
            self.panel.set_mode("novice")

    def test_tool_visibility_survives_a_beginner_round_trip(self):
        levels = self.panel.tools["levels"]
        heal = self.panel.tools["defect_repair"]
        levels.channel_dropdown.set_selected(1)   # R: the red rows show
        self.panel.set_recipe(recipe_module.exposure_to_recipe({"heal": True}))
        self.assertTrue(heal.note_label.get_visible())

        self.panel.set_mode("beginner")
        # The tool asks to show a row while Beginner hides it: stays hidden.
        levels.set_single_band(False)
        self.assertFalse(levels.channel_rows["red"]["black"].get_visible())
        # Heal turns off while hidden: its note must not come back.
        self.panel.set_recipe(recipe_module.Recipe())
        self.panel.set_mode("expert")

        self.assertTrue(levels.channel_rows["red"]["black"].get_visible())
        self.assertFalse(levels.channel_rows["green"]["black"].get_visible())
        self.assertFalse(heal.note_label.get_visible())
        self.assertEqual(self.changes, [])

    def test_levels_histogram_shows_in_beginner_and_expert(self):
        # River's decision on PR #166: Beginner shows the Levels histogram;
        # the card's Channel: view row stays Expert-only.
        levels = self.panel.tools["levels"]
        for mode in ("beginner", "expert", "beginner"):
            self.panel.set_mode(mode)
            with self.subTest(mode=mode):
                self.assertTrue(self.shown(levels.histogram, self.panel))
                self.assertEqual(
                    self.shown(levels.view_row, self.panel), mode == "expert"
                )
        self.assertEqual(self.changes, [])

    def test_beginner_histogram_drags_the_master_levels(self):
        # A per-channel view picked in Expert would make the markers edit
        # a hidden per-channel override: Beginner shows the RGB view, and
        # Expert brings the dropdown's view back.
        levels = self.panel.tools["levels"]
        levels.channel_dropdown.set_selected(1)   # R
        self.assertEqual(levels.histogram.get_channel(), "red")
        self.panel.set_mode("beginner")
        self.assertEqual(levels.histogram.get_channel(), "rgb")
        self.assertFalse(self.shown(levels.channel_rows["red"]["black"], self.panel))
        self.panel.set_mode("expert")
        self.assertEqual(levels.histogram.get_channel(), "red")
        self.assertEqual(self.changes, [])

    def test_focus_tool_takes_no_hidden_row_in_beginner(self):
        self.panel.set_mode("beginner")
        self.assertTrue(self.panel.focus_tool("curves"))
        self.assertTrue(self.panel.focus_tool("sharpen"))
        self.assertEqual(self.changes, [])
        self.assertEqual(self.panel.get_mode(), "beginner")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ResetTests(_DisplayTestCase):
    """Per-control and per-tool reset: defaults back, one "changed" each."""

    def setUp(self):
        self.panel = self.make_panel()

    def test_every_numeric_row_has_a_reset(self):
        for op_id, tool in self.panel.tools.items():
            for name, widgets in tool.numeric_controls().items():
                for widget in widgets:
                    if isinstance(widget, Adw.SpinRow):
                        with self.subTest(op=op_id, param=name):
                            self.assertIn(widget, tool.control_reset_buttons)

    def test_per_control_reset_restores_the_default_with_one_change(self):
        """A field's default is what it shows in the tool's off state, for
        the param it edits (``show_param``: Selective colour's ``Custom
        hue`` defaults to the selected custom range's own centre).
        """
        for op_id, tool in self.panel.tools.items():
            param_of = {}
            for name, widgets in tool.numeric_controls().items():
                for widget in widgets:
                    param_of.setdefault(widget, name)
            for widget, button in tool.control_reset_buttons.items():
                with self.subTest(op=op_id, control=widget.get_title()):
                    if widget in param_of:
                        tool.show_param(param_of[widget])
                    tool.load_params(None)
                    default = widget.get_value()
                    tool.load_params(start_params(op_id))
                    adjustment = widget.get_adjustment()
                    other = (
                        adjustment.get_lower()
                        if default != adjustment.get_lower()
                        else adjustment.get_upper()
                    )
                    widget.set_value(other)
                    self.changes.clear()
                    button.emit("clicked")
                    self.assertEqual(len(self.changes), 1)
                    self.assertEqual(widget.get_value(), default)
                    self.changes.clear()
                    button.emit("clicked")   # already at the default
                    self.assertEqual(self.changes, [])

    def test_per_tool_reset_loads_the_off_state_with_one_change(self):
        self.panel.set_recipe(full_recipe())
        for op_id, tool in self.panel.tools.items():
            with self.subTest(op=op_id):
                self.assertIsNotNone(tool.tool_reset_button)
                self.assertIsNotNone(tool.get_op())
                self.changes.clear()
                tool.tool_reset_button.emit("clicked")
                self.assertEqual(len(self.changes), 1)
                self.assertIsNone(tool.get_op())
                self.changes.clear()
                tool.tool_reset_button.emit("clicked")   # already off
                self.assertEqual(self.changes, [])
        self.assertEqual(self.panel.get_recipe().ops, [])

    def test_per_tool_reset_leaves_other_tools_alone(self):
        self.panel.set_recipe(full_recipe())
        before = {
            op["op"]: op for op in self.panel.get_recipe().ops if op["op"] != "curves"
        }
        self.panel.tools["curves"].tool_reset_button.emit("clicked")
        after = {op["op"]: op for op in self.panel.get_recipe().ops}
        self.assertEqual(after, before)

    def test_neutral_reset_still_reports_through_on_reset(self):
        calls = []
        neutral = self.panel.tools["neutral"]
        neutral.on_reset = lambda: calls.append("reset")
        neutral.set_gains([1.2, 1.0, 0.8])
        self.assertIs(neutral.tool_reset_button, neutral.reset_button)
        self.changes.clear()
        neutral.reset_button.emit("clicked")
        self.assertEqual(calls, ["reset"])
        self.assertEqual(len(self.changes), 1)
        for row in neutral.numeric_controls()["gains"]:
            self.assertEqual(row.get_value(), 1.0)

    def test_per_channel_reset_puts_the_channel_back_on_the_master(self):
        """A channel's default is "follow the master levels" (issue #87
        probe: the per-channel rows had no reset at all). The button
        clears that channel's override — as ``Use master levels`` does —
        instead of dropping one value at identity, which would show a
        change nobody asked for whenever the master is not identity.
        """
        levels = self.panel.tools["levels"]
        self.panel.set_recipe(
            recipe_module.Recipe(
                ops=[{
                    "op": "levels", "v": 1,
                    "black": 10, "mid": 1.0, "white": 255,
                    "r": [20, 1.5, 240],
                }]
            )
        )
        entry = levels.channel_rows["red"]
        self.assertFalse(entry["use_master"].get_active())
        self.assertEqual(levels.get_op()["r"], [20, 1.5, 240])
        for key in ("black", "mid", "white"):
            self.assertIn(entry[key], levels.control_reset_buttons)

        self.changes.clear()
        levels.control_reset_buttons[entry["black"]].emit("clicked")
        self.assertEqual(len(self.changes), 1)
        self.assertNotIn("r", levels.get_op())          # back on the master
        self.assertTrue(entry["use_master"].get_active())
        self.assertEqual(entry["black"].get_value(), 10.0)   # the master's
        self.assertEqual(entry["mid"].get_value(), 1.0)
        self.assertEqual(entry["white"].get_value(), 255.0)

        self.changes.clear()
        levels.control_reset_buttons[entry["mid"]].emit("clicked")
        self.assertEqual(self.changes, [])               # nothing to undo
        self.assertEqual(
            len(self.panel.get_recipe().ops), 1          # the master levels stay
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SharpenResetTests(_DisplayTestCase):
    """Sharpen's resets with issue #98's radius, threshold and ``Brightness
    only``: the tool's own ``Reset`` puts every setting back as a new edit
    starts, and each number field's reset puts back only its own value.
    """

    def setUp(self):
        self.panel = self.make_panel()
        self.tool = self.panel.tools["sharpen"]
        self.fields = {
            "amount": self.tool.row,
            "radius": self.tool.radius_row,
            "threshold": self.tool.threshold_row,
        }

    def choose_print(self, *, wider_and_every_channel=False):
        """The ``Print`` preset, optionally followed by a wider radius and
        ``Brightness only`` off. Print's own radius is the default 2.0 and
        it is brightness-only, so that variant moves every setting off its
        default."""
        self.tool.load_params(None)
        self.tool.preset_row.set_selected(PRESET_NAMES.index("Print"))
        self.assertEqual(
            self.tool.get_op(),
            {"op": "sharpen", "v": 1, "amount": 1.5, "threshold": 2, "mode": "luminance"},
        )
        if wider_and_every_channel:
            self.tool.radius_row.set_value(5.0)
            self.tool.luminance_switch.set_active(False)

    def test_the_tool_has_its_own_reset_button(self):
        button = self.tool.tool_reset_button
        self.assertEqual(button.get_label(), "Reset")
        self.assertEqual(
            button.get_tooltip_text(), "Reset every sharpen setting to its default"
        )
        self.assertNotIn(button, self.tool.control_reset_buttons.values())
        self.assertIs(button.get_ancestor(Adw.ComboRow), self.tool.preset_row)

    def test_the_manual_quotes_the_reset_where_it_is(self):
        manual = " ".join((REPO_ROOT / "docs" / "USER_MANUAL.md").read_text().split())
        tooltip = self.tool.tool_reset_button.get_tooltip_text()
        for quote in (
            f"`{self.tool.preset_row.get_title()}` row (tooltip `{tooltip}`",
            "`Grain reduction` has a single value",
        ):
            with self.subTest(quote=quote):
                self.assertTrue(
                    quote in manual, f"docs/USER_MANUAL.md does not quote {quote!r}"
                )

    def test_tool_reset_after_print_restores_every_setting(self):
        for wider in (False, True):
            with self.subTest(wider_and_every_channel=wider):
                self.choose_print(wider_and_every_channel=wider)
                self.changes.clear()
                self.tool.tool_reset_button.emit("clicked")
                self.assertEqual(len(self.changes), 1)
                self.assertIsNone(self.tool.get_op())
                self.assertEqual(self.tool.row.get_value(), 0.0)
                self.assertEqual(
                    self.tool.radius_row.get_value(), sharpen_op.DETAIL_DEFAULTS["radius"]
                )
                self.assertEqual(
                    self.tool.threshold_row.get_value(),
                    sharpen_op.DETAIL_DEFAULTS["threshold"],
                )
                # A new edit starts brightness-only (River, 2026-12-21).
                self.assertEqual(NEW_EDIT_MODE, sharpen_op.MODE_LUMINANCE)
                self.assertTrue(self.tool.luminance_switch.get_active())
                # Turning it on again is exactly a new edit.
                self.tool.row.set_value(1.0)
                self.assertEqual(
                    self.tool.get_op(),
                    {"op": "sharpen", "v": 1, "amount": 1.0, "mode": "luminance"},
                )

    def test_each_field_reset_restores_only_its_own_value(self):
        defaults = {"amount": 0.0, **sharpen_op.DETAIL_DEFAULTS}
        for name, field in self.fields.items():
            with self.subTest(field=name):
                self.choose_print(wider_and_every_channel=True)
                before = {key: row.get_value() for key, row in self.fields.items()}
                self.assertNotEqual(before[name], defaults[name])
                self.changes.clear()
                self.tool.control_reset_buttons[field].emit("clicked")
                self.assertEqual(len(self.changes), 1)
                after = {key: row.get_value() for key, row in self.fields.items()}
                self.assertEqual(after, {**before, name: defaults[name]})
                self.assertFalse(self.tool.luminance_switch.get_active())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class FilmStrengthTests(_DisplayTestCase):
    """The new ``Profile strength`` row (the film_look op's strength)."""

    def setUp(self):
        self.panel = self.make_panel()
        self.tool = self.panel.tools["film_look"]

    def test_strength_starts_at_full_and_edits_the_op(self):
        self.assertFalse(self.tool.strength_row.get_sensitive())
        self.tool.dropdown.set_selected(1)
        self.assertTrue(self.tool.strength_row.get_sensitive())
        self.assertEqual(self.tool.get_op()["strength"], 1.0)
        self.tool.strength_row.set_value(0.5)
        self.assertEqual(self.tool.get_op()["strength"], 0.5)
        self.assertEqual(len(self.changes), 2)

    def test_a_newly_chosen_profile_starts_at_full_strength(self):
        # The manual: "a new profile starts at 1.00". A strength left over
        # from the previous profile would also drop the new profile from a
        # Preview-window scan (only full strength fits the exposure).
        self.tool.dropdown.set_selected(1)
        self.tool.strength_row.set_value(0.5)
        self.changes.clear()
        self.tool.dropdown.set_selected(2)           # another profile
        self.assertEqual(self.tool.get_op()["strength"], 1.0)
        self.assertEqual(self.tool.strength_row.get_value(), 1.0)
        self.assertEqual(len(self.changes), 1)       # one choice, one change

        self.tool.strength_row.set_value(0.4)
        self.tool.dropdown.set_selected(0)           # None
        self.changes.clear()
        self.tool.dropdown.set_selected(3)           # a profile again
        self.assertEqual(self.tool.get_op()["strength"], 1.0)
        self.assertEqual(len(self.changes), 1)

    def test_round_trip_keeps_a_partial_strength(self):
        op = {"op": "film_look", "v": 1,
              "profile": filmprofiles.PROFILES[0]["id"], "strength": 0.4}
        self.panel.set_recipe(recipe_module.Recipe(ops=[op]))
        self.assertEqual(self.panel.get_recipe().ops, [op])

    def test_a_hidden_strength_row_stays_hidden_in_every_mode(self):
        """The Preview window hides ``Profile strength`` (River,
        2026-12-07): hiding never emits or changes the op, and neither
        Beginner -> Expert nor Expert -> Beginner -> Expert brings the row
        back. Offering it again shows it in Expert.
        """
        self.tool.dropdown.set_selected(1)
        self.tool.strength_row.set_value(0.4)
        self.changes.clear()
        self.tool.set_strength_offered(False)
        self.assertFalse(self.tool.strength_row.get_visible())
        for mode in ("beginner", "expert", "beginner", "expert"):
            self.panel.set_mode(mode, persist=False)
            self.assertFalse(self.tool.strength_row.get_visible(), mode)
        self.assertTrue(self.tool.row.get_visible())
        self.assertEqual(self.tool.get_op()["strength"], 0.4)
        self.assertEqual(self.changes, [])
        self.tool.set_strength_offered(True)
        self.assertTrue(self.tool.strength_row.get_visible())
        self.panel.set_mode("beginner", persist=False)
        self.assertFalse(self.tool.strength_row.get_visible())
        self.panel.set_mode("expert", persist=False)
        self.assertTrue(self.tool.strength_row.get_visible())
        self.assertEqual(self.changes, [])

    def test_only_the_preview_window_hides_profile_strength(self):
        """River (2026-12-07): an exposure stores only a full-strength
        profile, so the Preview window does not offer the row at all,
        in Expert mode either; a plain panel (the Edit pane's) does.
        """
        from tests.test_preview_seam import stub_scanner_probes

        stub_scanner_probes(self)
        tmp = Path(tempfile.mkdtemp(dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, tmp, True)
        window = preview_window_module.PreviewWindow(
            settings=Settings(path=tmp / "settings.json")
        )
        self.addCleanup(window.destroy)
        self.addCleanup(window._live.cancel)
        panel = window._adjust_panel
        panel.set_mode("expert", persist=False)
        tool = panel.tools["film_look"]
        self.assertFalse(tool.strength_row.get_visible())
        self.assertTrue(tool.row.get_visible())
        tool.dropdown.set_selected(1)
        self.assertFalse(tool.strength_row.get_visible())
        self.assertEqual(tool.get_op()["strength"], 1.0)
        self.assertTrue(self.panel.tools["film_look"].strength_row.get_visible())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class FocusOutTests(_FocusBase):
    """Luz's PR #166 review, point 1: a number row that only loses focus
    keeps a loaded fractional value. GTK writes the rounded display back
    on focus-out ("1.1724137" shown as 1.17); that must add no change and
    leave the exact value in ``get_op()`` (issue #296's helpers).
    """

    def make(self, tool_class):
        tool = tool_class(lambda: self.changes.append(1))
        tool.setup_expert_controls()
        return tool

    def test_a_typed_in_gain_survives_focus_out(self):
        tool = self.make(NeutralTool)
        tool.set_gains([1.1724137, 1.0, 1.0])
        red = tool.numeric_controls()["gains"][0]
        self.assert_kept_on_focus_out(
            red, lambda: tool.get_op()["gains"], [1.1724137, 1.0, 1.0]
        )

    def test_a_loaded_profile_strength_survives_focus_out(self):
        tool = self.make(FilmLookTool)
        tool.load_params(
            {"profile": filmprofiles.PROFILES[0]["id"], "strength": 0.333}
        )
        self.assert_kept_on_focus_out(
            tool.strength_row, lambda: tool.get_op()["strength"], 0.333
        )

    def test_a_loaded_automatic_saturation_row_survives_focus_out(self):
        tool = self.make(SaturationTool)
        tool.load_params({"saturation": 0.255, "vibrance": 0.0})
        row = tool.numeric_controls()["saturation"][0]
        self.assert_kept_on_focus_out(
            row, lambda: tool.get_op()["saturation"], 0.255
        )

    def test_typing_in_an_automatic_row_still_stores_the_shown_value(self):
        tool = self.make(SaturationTool)
        tool.load_params({"saturation": 0.255, "vibrance": 0.0})
        row = tool.numeric_controls()["saturation"][0]
        self.changes.clear()
        self.focus_out(row, text="0.4")
        self.assertEqual(self.changes, [1])
        self.assertEqual(tool.get_op()["saturation"], 0.4)

    def test_reset_moves_a_loaded_value_that_only_looks_like_the_default(self):
        # 0.9996 shows as "1.00", the default: the reset button must still
        # put the exact default back, as one change.
        tool = self.make(FilmLookTool)
        tool.load_params(
            {"profile": filmprofiles.PROFILES[0]["id"], "strength": 0.9996}
        )
        self.changes.clear()
        tool.control_reset_buttons[tool.strength_row].emit("clicked")
        self.assertEqual(self.changes, [1])
        self.assertEqual(tool.get_op()["strength"], 1.0)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ModeSyncTests(_DisplayTestCase):
    """The mode is ONE setting: every panel over it follows (issue #87).

    The Preview window's panel and the Edit pane's are built once and
    both read and write ``adjust_mode`` (probe: switching one left the
    other alone until a restart).
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-mode-sync-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "settings.json"

    def make_pair(self):
        settings = Settings(path=self.path)
        self.preview = AdjustmentPanel(settings=settings)   # the Preview window's
        self.edit = AdjustmentPanel(settings=settings)      # the Edit pane's
        self.preview_changes = []
        self.edit_changes = []
        self.preview.connect("changed", lambda _p: self.preview_changes.append(1))
        self.edit.connect("changed", lambda _p: self.edit_changes.append(1))

    def test_a_toggle_in_one_panel_moves_the_other(self):
        self.make_pair()
        self.preview.mode_buttons["beginner"].set_active(True)
        self.assertEqual(self.preview.get_mode(), "beginner")
        self.assertEqual(self.edit.get_mode(), "beginner")
        self.assertFalse(self.edit.tools["curves"].card.get_visible())
        self.assertTrue(self.edit.tools["sharpen"].row.get_visible())
        self.assertEqual(Settings(path=self.path).get("adjust_mode"), "beginner")

        self.edit.mode_buttons["expert"].set_active(True)   # the other panel
        self.assertEqual(self.preview.get_mode(), "expert")
        self.assertTrue(self.preview.tools["curves"].card.get_visible())
        self.assertEqual(Settings(path=self.path).get("adjust_mode"), "expert")

    def test_following_a_mode_is_view_only(self):
        self.make_pair()
        self.preview.set_recipe(full_recipe())
        before = self.preview.get_recipe().to_dict()
        self.edit.mode_buttons["beginner"].set_active(True)
        self.assertEqual(self.preview.get_recipe().to_dict(), before)
        self.assertEqual(self.preview_changes, [])
        self.assertEqual(self.edit_changes, [])

    def test_a_panel_without_settings_still_works(self):
        """Tests and other settings-less hosts keep their own mode."""
        panel = AdjustmentPanel()
        panel.set_mode("beginner", persist=False)
        self.assertEqual(panel.get_mode(), "beginner")
        panel.set_mode("expert", persist=False)
        self.assertEqual(panel.get_mode(), "expert")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ModePersistenceTests(_DisplayTestCase):
    """Acceptance 2: the toggle persists across a restart."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-expert-mode-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = self.tmp / "settings.json"

    def test_the_toggle_persists_across_a_restart(self):
        first = self.make_panel(Settings(path=self.path))
        self.assertEqual(first.get_mode(), "expert")   # the DEFAULTS value
        first.mode_buttons["beginner"].set_active(True)
        self.assertEqual(Settings(path=self.path).get("adjust_mode"), "beginner")

        second = self.make_panel(Settings(path=self.path))   # "restart"
        self.assertEqual(second.get_mode(), "beginner")
        self.assertFalse(second.tools["curves"].card.get_visible())
        self.assertTrue(second.tools["sharpen"].row.get_visible())

    def test_an_unknown_stored_mode_falls_back_to_expert(self):
        settings = Settings(path=self.path)
        settings.set("adjust_mode", "wizard")
        panel = self.make_panel(Settings(path=self.path))
        self.assertEqual(panel.get_mode(), "expert")
        # Loading never writes: the stored value is only replaced on a toggle.
        self.assertEqual(Settings(path=self.path).get("adjust_mode"), "wizard")


if __name__ == "__main__":
    unittest.main()
