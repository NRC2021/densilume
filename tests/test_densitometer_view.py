"""The densitometer on the Edit pane — ``studio/ui/densitometer_view.py`` (issue #81).

GUI tests (skipped without GTK or a display, like
``tests/test_retouch_brush.py``). ``render_proxy`` is replaced by the
in-process ``render.render`` so readings are real and nothing waits on
a proxy reduction; Shift is injected through the module's
``_modifier_state`` seam. Every test builds its own source TIFFs and
asserts their bytes are unchanged afterwards — originals are never
modified. No scanner and no installed converter is ever touched.

Issue: https://github.com/NRC2021/densilume/issues/81

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_densitometer_view -v
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

LEVELS = {"op": "levels", "v": 1, "black": 20, "mid": 1.0, "white": 200}

# The section's note, pinned here so the wording cannot drift away from
# docs/USER_MANUAL.md without failing. It says a 16-bit file is read at
# its 8-bit preview values (River, 2026-12-21; Luz, PR #164 review).
NOTE_TEXT = (
    "Before is the file as opened, after is the current render, both read "
    "at preview size. A 16-bit file is read at its 8-bit preview values "
    "(0–255), not at its own 16-bit values. LAB is relative to D50."
)
MANUAL = REPO_ROOT / "docs" / "USER_MANUAL.md"


def make_scratch_dir() -> Path:
    return Path(tempfile.mkdtemp(prefix="pn-densitometer-", dir=_SCRATCH_BASE)).resolve()


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita not available")
class DensitometerViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, GLib, Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Gdk = Gdk
        cls.GLib = GLib
        cls.Gtk = Gtk

    def setUp(self):
        from PIL import Image

        from studio import measure, render
        from studio import ops as oplib
        from studio.ui import densitometer_view, retouch_brush
        from studio.ui.edit_page import EditPage

        self.measure = measure
        self.oplib = oplib
        self.render = render
        self.view = densitometer_view
        self.EditPage = EditPage
        self.tmp = make_scratch_dir()
        self.preset_dir = self.tmp / "presets"
        self.src = self.tmp / "a.tiff"
        self.src2 = self.tmp / "b.tiff"
        Image.new("RGB", (64, 48), (120, 90, 60)).save(self.src)
        Image.new("RGB", (32, 32), (10, 20, 30)).save(self.src2)
        self.bytes_before = {
            self.src: self.src.read_bytes(),
            self.src2: self.src2.read_bytes(),
        }
        patcher = mock.patch(
            "studio.render.render_proxy",
            side_effect=lambda image, recipe: render.render(image, recipe)[0],
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self._proxy_patcher = patcher
        self.shift = False
        # The real function, for the tests that drive a click the way GTK
        # delivers it (``_gtk_click``) instead of using the seam below.
        self._real_modifier_state = densitometer_view._modifier_state
        modifier = mock.patch.object(
            densitometer_view,
            "_modifier_state",
            side_effect=lambda _widget: (
                self.Gdk.ModifierType.SHIFT_MASK if self.shift else 0
            ),
        )
        modifier.start()
        self.addCleanup(modifier.stop)
        notify = mock.patch.object(densitometer_view, "_notify")
        self.notify = notify.start()
        self.addCleanup(notify.stop)
        retouch_notify = mock.patch.object(retouch_brush, "_notify")
        retouch_notify.start()
        self.addCleanup(retouch_notify.stop)
        self.threads_before = gui_harness.running_threads()
        self.page = self._open(self.src)
        self._expand(self.page)

    def tearDown(self):
        # Leave nothing running: a late live render or edit from one of
        # these pages must not land in a later test's patched
        # render_proxy (#403).
        gui_harness.finish_work(self, self.threads_before, debounce=True)
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    # --- helpers ------------------------------------------------------------

    def _pump(self, seconds=0.3):
        context = self.GLib.MainContext.default()
        deadline = time.time() + seconds
        while time.time() < deadline:
            while context.pending():
                context.iteration(False)
            time.sleep(0.005)

    def _open(self, path):
        page = self.EditPage(presets_dir=self.preset_dir)
        page.open_files([str(path)])
        context = self.GLib.MainContext.default()
        deadline = time.time() + 5.0
        while page.get_current_base() is None and time.time() < deadline:
            while context.pending():
                context.iteration(False)
            time.sleep(0.005)
        self.assertIsNotNone(page.get_current_base(), "base image never loaded")
        self._pump()
        return page

    def _expand(self, page):
        """Open the Densitometer section (a collapsed expander unparents its child)."""
        expander = self._find(
            page._header_slot, lambda w: isinstance(w, self.Gtk.Expander)
        )
        self.assertIsNotNone(expander, "no Densitometer section")
        self.assertEqual(expander.get_label(), "Densitometer")
        expander.set_expanded(True)

    def _find(self, root, predicate):
        stack = [root]
        while stack:
            widget = stack.pop()
            if predicate(widget):
                return widget
            child = widget.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
        return None

    def _find_all(self, root, predicate):
        found = []
        stack = [root]
        while stack:
            widget = stack.pop()
            if predicate(widget):
                found.append(widget)
            child = widget.get_last_child()
            while child is not None:
                stack.append(child)
                child = child.get_prev_sibling()
        return found

    def _toggle(self, label, page=None):
        page = page or self.page
        widget = self._find(
            page._canvas_toolbar,
            lambda w: isinstance(w, self.Gtk.ToggleButton) and w.get_label() == label,
        )
        self.assertIsNotNone(widget, f"no {label!r} toggle")
        return widget

    def _labels(self, page=None):
        page = page or self.page
        return [
            w.get_text()
            for w in self._find_all(page._header_slot, lambda w: isinstance(w, self.Gtk.Label))
        ]

    def _remove_button(self, number, page=None):
        page = page or self.page
        tooltip = self.view.REMOVE_TOOLTIP.format(number=number)
        widget = self._find(
            page._header_slot,
            lambda w: isinstance(w, self.Gtk.Button) and w.get_tooltip_text() == tooltip,
        )
        self.assertIsNotNone(widget, f"no remove button for point {number}")
        return widget

    def _points(self, page=None):
        page = page or self.page
        for op in page.get_current_recipe().ops:
            if op["op"] == "densitometer":
                return op["points"]
        return []

    def _pin(self, x, y, page=None):
        page = page or self.page
        self.shift = True
        try:
            page.canvas.on_pick(x, y)
        finally:
            self.shift = False
        self._pump(0.15)

    def _gtk_click(self, x, y, held, keyboard, page=None):
        """A primary click at preview px ``(x, y)``, in the order GTK delivers it.

        ``held`` is the modifier mask the press event carries, and
        ``keyboard`` is what the seat's keyboard reports afterwards, when
        the button comes up. The module's real ``_modifier_state`` runs,
        not the setUp seam, so this shows which of the two it reads.
        """
        from studio.ui.preview_canvas import preview_to_widget

        page = page or self.page
        canvas = page.canvas

        class _Press:
            def get_current_event_state(self):
                return held

        class _Keyboard:
            def get_modifier_state(self):
                return keyboard

        class _Seat:
            def get_keyboard(self):
                return _Keyboard()

        class _Display:
            def get_default_seat(self):
                return _Seat()

        wx, wy = preview_to_widget((x, y), canvas._zoom, canvas._pan)
        with mock.patch.object(
            self.view, "_modifier_state", self._real_modifier_state
        ), mock.patch.object(canvas, "get_display", return_value=_Display()):
            canvas._on_pressed(_Press(), 1, wx, wy)
            canvas._on_drag_end(None, 0.0, 0.0)
            canvas._on_released(None, 1, wx, wy)
        self._pump(0.15)

    def _units(self, units):
        dropdown = self._find(
            self.page._header_slot,
            lambda w: isinstance(w, self.Gtk.DropDown) and w.get_tooltip_text() == "Units",
        )
        dropdown.set_selected(self.measure.UNITS.index(units))
        self._pump(0.05)

    def _point_label(self, number, page=None):
        """The reading label of pinned point ``number`` (1-based)."""
        page = page or self.page
        prefix = f"{number}: "
        widget = self._find(
            page._header_slot,
            lambda w: isinstance(w, self.Gtk.Label) and w.get_text().startswith(prefix),
        )
        self.assertIsNotNone(widget, f"no row for point {number}")
        return widget

    def _expander(self, page=None):
        page = page or self.page
        return self._find(page._header_slot, lambda w: isinstance(w, self.Gtk.Expander))

    # --- pin / remove -------------------------------------------------------

    def test_shift_click_pins_one_point_as_one_undo_step(self):
        self._toggle("Pick").set_active(True)
        self.assertEqual(self.page.canvas.get_tool(), "pick")
        self._pin(16.0, 12.0)
        self.assertEqual(self._points(), [[16.0 / 64, 12.0 / 48, 3]])
        self.assertTrue(self.page.undo())
        self.assertEqual(self._points(), [])
        self.assertFalse(self.page.undo())  # exactly one step was pushed
        self.assertTrue(self.page.redo())
        self.assertEqual(self._points(), [[0.25, 0.25, 3]])

    def test_a_plain_click_reads_but_never_pins(self):
        self._toggle("Pick").set_active(True)
        self.page.canvas.on_pick(16.0, 12.0)
        self._pump(0.1)
        self.assertEqual(self._points(), [])
        self.assertFalse(self.page.undo())
        self.assertIn("Cursor: R 120 G 90 B 60 → R 120 G 90 B 60", self._labels())

    def test_shift_held_for_the_click_pins_even_when_let_go_before_the_release(self):
        # Luz's review: Shift is read from the press itself, so a Shift
        # let go just before the button comes up still pins.
        self._toggle("Pick").set_active(True)
        self._gtk_click(
            16.0, 12.0, held=self.Gdk.ModifierType.SHIFT_MASK, keyboard=0
        )
        points = self._points()
        self.assertEqual(len(points), 1, "the Shift+click did not pin")
        self.assertAlmostEqual(points[0][0], 0.25, places=6)
        self.assertAlmostEqual(points[0][1], 0.25, places=6)
        self.assertTrue(self.page.undo())
        self.assertFalse(self.page.undo())  # one pin, one undo step

    def test_shift_pressed_only_after_the_click_does_not_pin(self):
        # The other side of the same rule: a plain press reads, even if
        # Shift is down on the keyboard by the time the button comes up.
        self._toggle("Pick").set_active(True)
        self._gtk_click(
            16.0, 12.0, held=0, keyboard=self.Gdk.ModifierType.SHIFT_MASK
        )
        self.assertEqual(self._points(), [])
        self.assertFalse(self.page.undo())
        self.assertIn("Cursor: R 120 G 90 B 60 → R 120 G 90 B 60", self._labels())

    def test_remove_is_one_undo_step(self):
        self._toggle("Pick").set_active(True)
        self._pin(8.0, 8.0)
        self._pin(40.0, 30.0)
        self.assertEqual(len(self._points()), 2)
        self._remove_button(1).emit("clicked")
        self._pump(0.15)
        self.assertEqual(self._points(), [[40.0 / 64, 30.0 / 48, 3]])
        self.assertTrue(self.page.undo())
        self._pump(0.15)
        self.assertEqual(len(self._points()), 2)
        self._remove_button(2).emit("clicked")
        self._remove_button(1).emit("clicked")
        self._pump(0.15)
        # The last point gone removes the op itself.
        self.assertNotIn(
            "densitometer", [op["op"] for op in self.page.get_current_recipe().ops]
        )

    def test_at_most_eight_points(self):
        self._toggle("Pick").set_active(True)
        for index in range(9):
            self._pin(4.0 + 6 * index, 10.0)
        self.assertEqual(len(self._points()), 8)
        self.notify.assert_called_with(self.page, self.view.FULL_TEXT)

    def test_the_sample_choice_sets_the_new_points_radius(self):
        dropdown = self._find(
            self.page._header_slot,
            lambda w: isinstance(w, self.Gtk.DropDown) and w.get_tooltip_text() == "Sample",
        )
        dropdown.set_selected(self.measure.RADII.index(5))
        self._toggle("Pick").set_active(True)
        self._pin(10.0, 10.0)
        self.assertEqual(self._points()[0][2], 5)

    def test_labels_say_preview_px_and_the_tooltip_promises_only_shift_click(self):
        # Readings are taken at preview size, so the Sample sizes say so
        # (River's answer on PR #164); a plain click adds nothing the
        # cursor line doesn't already show, so the tooltip doesn't claim it.
        dropdown = self._find(
            self.page._header_slot,
            lambda w: isinstance(w, self.Gtk.DropDown) and w.get_tooltip_text() == "Sample",
        )
        model = dropdown.get_model()
        self.assertEqual(
            [model.get_string(index) for index in range(model.get_n_items())],
            ["1 × 1 preview px", "3 × 3 preview px", "5 × 5 preview px"],
        )
        tooltip = self._toggle("Pick").get_tooltip_text()
        self.assertIn("Shift+click pins", tooltip)
        self.assertNotIn("click to read", tooltip)

    # --- readouts -----------------------------------------------------------

    def test_rows_show_before_and_after_in_the_chosen_units(self):
        self.page.commit_recipe(self.render.Recipe(ops=[LEVELS]))
        self._pump()
        self._toggle("Pick").set_active(True)
        self._pin(16.0, 12.0)
        base = self.page.get_current_base()
        after_image = self.render.render(base, self.render.Recipe(ops=[LEVELS]))[0]
        before_rgb = self.measure.sample(base, 16, 12, 3)
        after_rgb = self.measure.sample(after_image, 16, 12, 3)
        self.assertNotEqual(before_rgb, after_rgb)
        for units in self.measure.UNITS:
            self._units(units)
            expected = self.view.POINT_TEXT.format(
                number=1,
                before=self.measure.format_reading(before_rgb, units),
                after=self.measure.format_reading(after_rgb, units),
            )
            with self.subTest(units=units):
                self.assertIn(expected, self._labels())

    def test_cursor_readout_follows_the_pointer_in_the_chosen_units(self):
        self._units("lab")
        self.page.canvas.on_motion(10.0, 10.0)
        lab = self.measure.format_reading((120, 90, 60), "lab")
        self.assertIn(f"Cursor: {lab} → {lab}", self._labels())
        self.page.canvas.on_motion(500.0, 10.0)  # off the image
        self.assertIn("Cursor: — → —", self._labels())

    def test_the_cursor_line_clears_when_the_pointer_leaves_the_canvas(self):
        # Luz, PR #164 review: the line kept its last reading after the
        # pointer left. The canvas's own motion controller reports the leave.
        reading = "Cursor: R 120 G 90 B 60 → R 120 G 90 B 60"
        self.page.canvas.on_motion(10.0, 10.0)
        self.assertIn(reading, self._labels())
        controllers = self.page.canvas.observe_controllers()
        motion = [
            controllers.get_item(index)
            for index in range(controllers.get_n_items())
            if isinstance(controllers.get_item(index), self.Gtk.EventControllerMotion)
        ]
        self.assertEqual(len(motion), 1)
        motion[0].emit("leave")
        self.assertNotIn(reading, self._labels())
        self.assertIn("Cursor: — → —", self._labels())
        # A later render keeps it idle: no pointer is remembered.
        self.page.commit_recipe(self.render.Recipe(ops=[LEVELS]))
        self._pump()
        self.assertIn("Cursor: — → —", self._labels())

    def test_a_live_render_with_the_same_points_keeps_the_rows(self):
        # Luz, PR #164 review: every live render rebuilt the point rows.
        # Now a render (or a Units change) rewrites the readings in place.
        self._toggle("Pick").set_active(True)
        self._pin(16.0, 12.0)
        button = self._remove_button(1)
        label = self._point_label(1)
        text_before_levels = label.get_text()

        ops = list(self.page.get_current_recipe().ops) + [LEVELS]
        ops.sort(key=lambda op: self.oplib.CANONICAL_ORDER.index(op["op"]))
        self.page.commit_recipe(self.render.Recipe(ops=ops))
        self._pump()

        self.assertIs(self._remove_button(1), button)
        self.assertIs(self._point_label(1), label)
        base = self.page.get_current_base()
        after_image = self.render.render(base, self.render.Recipe(ops=[LEVELS]))[0]
        expected = self.view.POINT_TEXT.format(
            number=1,
            before=self.measure.format_reading(self.measure.sample(base, 16, 12, 3), "rgb"),
            after=self.measure.format_reading(self.measure.sample(after_image, 16, 12, 3), "rgb"),
        )
        self.assertNotEqual(expected, text_before_levels)
        self.assertEqual(label.get_text(), expected)

        self._units("density")
        self.assertIs(self._remove_button(1), button)
        self.assertTrue(label.get_text().startswith("1: D"), label.get_text())
        # A changed point list still rebuilds: the second point gets a row.
        self._pin(40.0, 30.0)
        self.assertIsNot(self._remove_button(1), button)
        self.assertIsNotNone(self._remove_button(2))

    def test_a_collapsed_section_stays_collapsed_through_a_live_render(self):
        # With the rows kept, a render no longer re-opens the section the
        # user closed; pinning a point still opens it.
        self._toggle("Pick").set_active(True)
        self._pin(16.0, 12.0)
        expander = self._expander()
        self.assertTrue(expander.get_expanded())
        expander.set_expanded(False)
        ops = list(self.page.get_current_recipe().ops) + [LEVELS]
        ops.sort(key=lambda op: self.oplib.CANONICAL_ORDER.index(op["op"]))
        self.page.commit_recipe(self.render.Recipe(ops=ops))
        self._pump()
        self.assertFalse(expander.get_expanded())
        self._pin(40.0, 30.0)
        self.assertTrue(expander.get_expanded())

    def test_the_note_says_a_16_bit_file_is_read_at_its_8_bit_preview_values(self):
        # River, 2026-12-21 (Luz's question on PR #164): "Before is the
        # file as opened" must not read as the file's own 16-bit values.
        self.assertEqual(self.view.NOTE_TEXT, NOTE_TEXT)
        self.assertIn(NOTE_TEXT, self._labels())

    def test_canvas_shows_numbered_squares(self):
        self._toggle("Pick").set_active(True)
        self._pin(16.0, 12.0)
        self._pin(40.0, 30.0)
        marks = self.page.canvas.get_measure_points()
        self.assertEqual([mark["label"] for mark in marks], ["1", "2"])
        self.assertEqual((marks[0]["x"], marks[0]["y"]), (16.5, 12.5))
        self.assertEqual(marks[0]["size"], 3.0)
        self.page.undo()
        self.page.undo()
        self._pump(0.15)
        self.assertEqual(self.page.canvas.get_measure_points(), [])

    def test_a_scan_above_the_preview_edge_reads_and_marks_the_preview_grid(self):
        # Luz, PR #164 review: every other fixture is below the 1200 px
        # proxy edge, so the view never ran with scale != 1. This scan is
        # 2400 x 1800 and renders through the REAL render_proxy, so the
        # preview is 1200 x 900 and one preview pixel spans 2 x 2 file px.
        from PIL import Image

        self._proxy_patcher.stop()
        ramp = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90)
        red = ramp.resize((2400, 1800))
        blue = Image.linear_gradient("L").resize((2400, 1800))
        big = self.tmp / "big.tiff"
        Image.merge("RGB", (red, Image.new("L", (2400, 1800), 128), blue)).save(big)
        self.bytes_before[big] = big.read_bytes()

        page = self._open(big)
        self._expand(page)
        page.commit_recipe(self.render.Recipe(ops=[LEVELS]))
        self._pump(1.5)
        self._toggle("Pick", page).set_active(True)
        # File px (1001, 601) falls in preview px (500, 300), whose centre
        # is file px (1001.0, 601.0), not the clicked pixel's (1001.5, 601.5).
        self._pin(1001.0, 601.0, page)
        self.assertEqual(self._points(page), [[1001.0 / 2400, 601.0 / 1800, 3]])

        [mark] = page.canvas.get_measure_points()
        self.assertEqual((mark["x"], mark["y"]), (1001.0, 601.0))
        self.assertEqual(mark["size"], 6.0)  # 3 preview px = 6 file px

        base = page.get_current_base()
        preview = self.render.proxy_image(base)
        self.assertEqual(preview.size, (1200, 900))
        after_image = self.render.render_proxy(base, self.render.Recipe(ops=[LEVELS]))
        before_rgb = self.measure.sample(preview, 500, 300, 3)
        after_rgb = self.measure.sample(after_image, 500, 300, 3)
        self.assertNotEqual(before_rgb, after_rgb)
        expected = self.view.POINT_TEXT.format(
            number=1,
            before=self.measure.format_reading(before_rgb, "rgb"),
            after=self.measure.format_reading(after_rgb, "rgb"),
        )
        self.assertIn(expected, self._labels(page))

    # --- persistence and file switches -------------------------------------

    def test_points_survive_save_and_reload(self):
        self._toggle("Pick").set_active(True)
        self._pin(16.0, 12.0)
        self._pin(40.0, 30.0)
        result = self.page.save_current(run_sync=True)
        self.assertTrue(result["ok"], result["message"])
        reopened = self._open(self.src)
        self.assertEqual(
            self._points(reopened), [[0.25, 0.25, 3], [40.0 / 64, 30.0 / 48, 3]]
        )
        self.assertEqual(len(reopened.canvas.get_measure_points()), 2)
        self.assertIsNotNone(self._remove_button(2, reopened))

    def test_points_are_per_file(self):
        self._toggle("Pick").set_active(True)
        self._pin(16.0, 12.0)
        self.page.open_files([str(self.src2)])
        self._pump(0.5)
        self.assertEqual(self._points(), [])
        self.assertEqual(self.page.canvas.get_measure_points(), [])
        self.page._select_path(str(self.src))
        self._pump(0.3)
        self.assertEqual(len(self._points()), 1)

    # --- one canvas tool at a time -------------------------------------------

    def test_pick_and_the_retouch_brush_share_the_canvas(self):
        self._toggle("Heal").set_active(True)
        self.assertEqual(self.page.canvas.get_tool(), "custom")
        self._toggle("Pick").set_active(True)
        self.assertTrue(self._toggle("Off").get_active())
        self.assertEqual(self.page.canvas.get_tool(), "pick")
        self.assertIsNone(self.page.canvas._custom_handler)
        self._toggle("Clone").set_active(True)
        self.assertFalse(self._toggle("Pick").get_active())
        self.assertEqual(self.page.canvas.get_tool(), "custom")
        self._toggle("Off").set_active(True)
        self.assertEqual(self.page.canvas.get_tool(), "pan")

    def test_turning_pick_off_returns_to_pan(self):
        # Pick off hands the click back to the page's own handler (the
        # pipettes', issue #80), never leaving the densitometer's behind.
        before = self.page.canvas.on_pick
        pick = self._toggle("Pick")
        pick.set_active(True)
        pick.set_active(False)
        self.assertEqual(self.page.canvas.get_tool(), "pan")
        self.assertEqual(self.page.canvas.on_pick, before)

    def test_a_pipette_armed_over_pick_takes_one_click_then_pick_resumes(self):
        # Issue #80's pipettes interrupt Pick for one click, as they do
        # the Retouch brush: the click samples for the pipette, not the
        # densitometer, and Pick then keeps working.
        neutral = self.page._panel.tools["neutral"]
        pick = self._toggle("Pick")
        pick.set_active(True)
        neutral.add_point_button.set_active(True)
        self.assertEqual(self.page._pipettes.armed, "neutral")
        self._pin(20.0, 20.0)  # Shift held: Pick alone would pin this
        self.assertEqual(len(neutral.points()), 1)
        self.assertEqual(self._points(), [])
        self.assertIsNone(self.page._pipettes.armed)
        self.assertTrue(pick.get_active())
        self.assertEqual(self.page.canvas.get_tool(), "pick")
        self._pin(10.0, 10.0)
        self.assertEqual(len(self._points()), 1)
        self.assertEqual(len(neutral.points()), 1)
        pick.set_active(False)
        self.assertEqual(self.page.canvas.get_tool(), "pan")

    def test_pick_turned_on_while_a_pipette_waits_stays_on(self):
        # Pick chosen while a pipette waits is the newer choice: turning
        # the pipette off leaves Pick on the pick tool with its clicks.
        neutral = self.page._panel.tools["neutral"]
        neutral.add_point_button.set_active(True)
        pick = self._toggle("Pick")
        pick.set_active(True)
        neutral.add_point_button.set_active(False)
        self.assertIsNone(self.page._pipettes.armed)
        self.assertTrue(pick.get_active())
        self.assertEqual(self.page.canvas.get_tool(), "pick")
        self._pin(10.0, 10.0)
        self.assertEqual(len(self._points()), 1)
        self.assertEqual(neutral.points(), [])
        pick.set_active(False)
        self.assertEqual(self.page.canvas.get_tool(), "pan")
        # The page's own pick handler is back: a pipette works again.
        neutral.add_point_button.set_active(True)
        self.page.canvas.on_pick(20.0, 20.0)
        self.assertEqual(len(neutral.points()), 1)


class DocumentedNoteTests(unittest.TestCase):
    """docs/USER_MANUAL.md quotes the section's note verbatim (no GTK needed)."""

    def test_the_manual_quotes_the_note(self):
        manual = " ".join(MANUAL.read_text(encoding="utf-8").split())
        self.assertIn(f"`{NOTE_TEXT}`", manual)


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita not available")
class MeasureLabelDrawingTests(unittest.TestCase):
    """``PreviewCanvas._draw_measure_points`` keeps the snapshot balanced."""

    @classmethod
    def setUpClass(cls):
        import gi

        gi.require_version("Gtk", "4.0")
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")

    class _Snapshot:
        """Counts save/restore; drawing the label text fails."""

        def __init__(self):
            self.saves = 0
            self.restores = 0

        def append_border(self, *_args):
            pass

        def append_color(self, *_args):
            pass

        def save(self):
            self.saves += 1

        def restore(self):
            self.restores += 1

        def translate(self, *_args):
            pass

        def append_layout(self, *_args):
            raise RuntimeError("label drawing failed")

    def test_a_failed_label_still_restores_the_snapshot(self):
        # Luz, PR #164 review: the restore must sit in a finally, so a
        # failed label never leaves its translation on what is drawn next.
        from studio.ui.preview_canvas import PreviewCanvas

        canvas = PreviewCanvas()
        canvas.set_measure_points([
            {"x": 10.0, "y": 10.0, "size": 3.0, "label": "1"},
            {"x": 20.0, "y": 20.0, "size": 3.0, "label": "2"},
        ])
        snapshot = self._Snapshot()
        canvas._draw_measure_points(snapshot, 1.0, (0.0, 0.0))  # never raises
        self.assertEqual(snapshot.saves, 2)
        self.assertEqual(snapshot.restores, 2)


@unittest.skipUnless(GTK_AVAILABLE, "GTK 4 / libadwaita not available")
class CanvasOwnerTests(unittest.TestCase):
    """``tools._common.claim_canvas`` / ``release_canvas`` (issue #81)."""

    class _Canvas:
        pass

    class _Owner:
        def __init__(self, canvas):
            self.canvas = canvas  # as a real tool does (owner -> page -> canvas)
            self.released = 0

        def release_canvas(self):
            self.released += 1

    def test_claiming_releases_the_previous_owner_only(self):
        from studio.ui.tools import _common

        canvas = self._Canvas()
        first, second = self._Owner(canvas), self._Owner(canvas)
        _common.claim_canvas(canvas, first)
        _common.claim_canvas(canvas, first)
        self.assertEqual(first.released, 0)
        _common.claim_canvas(canvas, second)
        self.assertEqual(first.released, 1)
        self.assertIs(_common.canvas_owner(canvas), second)
        _common.release_canvas(canvas, first)  # not the owner: no change
        self.assertIs(_common.canvas_owner(canvas), second)
        _common.release_canvas(canvas, second)
        self.assertIsNone(_common.canvas_owner(canvas))

    def test_a_discarded_canvas_and_its_owner_are_freed(self):
        # Luz, PR #164 review: a weak-keyed module map kept the canvas
        # alive, because its owner refers back to it.
        import gc
        import weakref

        from studio.ui.tools import _common

        canvas = self._Canvas()
        _common.claim_canvas(canvas, self._Owner(canvas))
        alive = weakref.ref(canvas)
        del canvas
        gc.collect()
        self.assertIsNone(alive())


if __name__ == "__main__":
    unittest.main()
