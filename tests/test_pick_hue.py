"""Pick a custom range's hue from the picture (issue #179).

``Selective colour``'s ``Custom 1`` and ``Custom 2`` were centred by
typing degrees. ``Pick Hue`` on the ``Custom hue`` row reads them from a
click instead. These tests prove:

- a click on a patch of a known colour sets the range's hue within 1°,
  and only that range's;
- the colour is read where selective colour acts: with a white balance
  before it, the hue is the white-balanced colour's, while the range's
  own change and later steps have no say in it;
- it averages 5 x 5 pixels of the live preview, whatever the file's
  size, so grain does not decide the hue;
- a grey spot changes nothing and the status line says why;
- a pick is one undo step even before the range changes any colour, and
  the original file keeps its bytes;
- such a range, which changes nothing yet, does not cost a 16-bit save
  its depth, and a scan writes no adjusted file and no other pixel for it;
- the pick belongs to the range that was selected at the click, and a
  waiting pick ends when its button goes away.

GUI tests skip without a display. No scanner or installed converter is
touched.

Issue: https://github.com/NRC2021/densilume/issues/179

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_pick_hue -v
"""

import colorsys
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio import jobs, pipettes, recipe, render  # noqa: E402
from studio.ops import selective_color  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from tests import gui_harness  # noqa: E402
from tests.test_neutral_points import gtk_click  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

HEAL = {"op": "defect_repair", "v": 1, "sensitivity": 50}
WHITE_BALANCE = {"op": "neutral", "v": 1, "gains": [0.6, 1.0, 1.5]}
LEVELS = {"op": "levels", "v": 1, "g": [0, 1.0, 180]}
CURVES = {"op": "curves", "v": 1, "g": [[0, 0], [128, 170], [255, 255]]}
COLOUR_BALANCE = {"op": "color_balance", "v": 1, "midtones": [0, 60, 0]}
GREY_MIX = {"op": "to_grey", "v": 1}

#: Patches side by side, each PATCH pixels square.
PATCH = 40
ORANGE, TEAL, CRIMSON, GREY = (200, 133, 40), (40, 150, 170), (190, 30, 60), (128, 126, 125)
PATCHES = (ORANGE, TEAL, CRIMSON, GREY)


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def patches_image():
    image = Image.new("RGB", (PATCH * len(PATCHES), PATCH))
    for index, colour in enumerate(PATCHES):
        image.paste(colour, (index * PATCH, 0, (index + 1) * PATCH, PATCH))
    return image


def spot_on(colour):
    """The middle of ``colour``'s patch, in pixels."""
    return (PATCHES.index(colour) * PATCH + PATCH / 2, PATCH / 2)


def hue_of(rgb):
    """The hue in degrees by Python's own colour module, not the app's."""
    return colorsys.rgb_to_hsv(*(value / 255 for value in rgb))[0] * 360


def hue_gap(a, b):
    gap = abs(a - b) % 360
    return min(gap, 360 - gap)


def grainy(colour, size, grain, seed=7):
    """``colour`` under independent per-channel grain of ``grain`` levels."""
    rng = random.Random(seed)
    image = Image.new("RGB", size)
    image.putdata([
        tuple(min(255, max(0, round(rng.gauss(value, grain)))) for value in colour)
        for _ in range(size[0] * size[1])
    ])
    return image


# --- reading the hue (headless) ----------------------------------------------


class PickedHueTests(unittest.TestCase):
    def test_a_colour_gives_its_hue_in_whole_degrees(self):
        for rgb in (ORANGE, TEAL, CRIMSON, (20, 200, 30), (90, 60, 220), (250, 245, 200)):
            with self.subTest(rgb=rgb):
                hue = pipettes.picked_hue(rgb)
                self.assertIsInstance(hue, int)
                self.assertLessEqual(hue_gap(hue, hue_of(rgb)), 0.5)

    def test_a_hue_just_below_360_is_0(self):
        rgb = (200, 40, 41)  # 359.6 degrees
        self.assertGreater(hue_of(rgb), 359.5)
        self.assertEqual(pipettes.picked_hue(rgb), 0)

    def test_a_grey_has_no_hue(self):
        for rgb in ((0, 0, 0), (128, 128, 128), GREY, (255, 255, 255), (7, 0, 0), (100, 107.9, 101)):
            with self.subTest(rgb=rgb):
                self.assertIsNone(pipettes.picked_hue(rgb))
        self.assertEqual(pipettes.picked_hue((100, 108, 100)), 120)

    def test_value_error_contract(self):
        for bad in (None, 5, "red", (1, 2), (1, 2, 256), (1, 2, float("nan")), (True, 2, 3)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pipettes.picked_hue(bad)


class SampleTests(unittest.TestCase):
    """Where the colour is read, and over how many pixels."""

    def sample(self, image, *ops, spot=ORANGE):
        x, y = spot_on(spot)
        return pipettes.sample_for(
            image, Recipe(ops=list(ops)), "hue", x / image.width, y / image.height
        )

    def test_it_reads_the_picture_selective_colour_receives(self):
        image = patches_image()
        balanced = [min(255, round(v * g)) for v, g in zip(ORANGE, WHITE_BALANCE["gains"])]
        self.assertGreater(hue_gap(hue_of(balanced), hue_of(ORANGE)), 10)
        self.assertEqual(self.sample(image), [float(v) for v in ORANGE])
        self.assertEqual(self.sample(image, WHITE_BALANCE), [float(v) for v in balanced])

    def test_every_tool_before_it_that_shifts_the_hue_counts(self):
        image = patches_image()
        for op in (LEVELS, CURVES, COLOUR_BALANCE):
            with self.subTest(op=op["op"]):
                changed = render.render(image, Recipe(ops=[op]))[0].getpixel(
                    tuple(int(v) for v in spot_on(ORANGE))
                )
                self.assertGreater(hue_gap(hue_of(changed), hue_of(ORANGE)), 5)
                self.assertEqual(self.sample(image, op), [float(v) for v in changed])

    def test_its_own_change_and_later_steps_have_no_say(self):
        own = {"op": "selective_color", "v": 1, "custom1_hue": 30.0, "custom1_saturation": -1.0}
        image = patches_image()
        self.assertEqual(
            self.sample(image, WHITE_BALANCE, own, GREY_MIX), self.sample(image, WHITE_BALANCE)
        )

    def test_the_box_is_five_live_preview_pixels_wide(self):
        for size in ((300, 200), (1200, 800), (800, 1200)):
            self.assertEqual(pipettes.sample_radius("hue", size), 2, size)
        for scale in (2, 4, 6):
            for size in ((1200 * scale, 800), (800, 1200 * scale)):
                side = 2 * pipettes.sample_radius("hue", size) + 1
                self.assertLessEqual(abs(side - 5 * scale), 1, size)
        self.assertEqual(pipettes.sample_radius("hue", (10**6, 10)), pipettes.MAX_SAMPLE_RADIUS)
        for kind in ("neutral", "black", "white"):
            self.assertEqual(
                pipettes.sample_radius(kind, (9600, 6400)), pipettes.SAMPLE_RADIUS, kind
            )
        with self.assertRaises(ValueError):
            pipettes.sample_radius("purple", (10, 10))

    def test_grain_on_a_full_size_scan_does_not_decide_the_hue(self):
        muted = (150, 125, 105)
        patch = grainy(muted, (60, 60), grain=30)
        scan = Image.new("RGB", (4800, 60), muted)
        errors = {None: [], pipettes.SAMPLE_RADIUS: []}
        for left in range(0, 4800, 480):
            scan.paste(patch.rotate(90 * (left // 480)), (left, 0))
            for radius, found in errors.items():
                rgb = pipettes.sample_for(scan, Recipe(), "hue", (left + 30) / 4800, 0.5, radius)
                found.append(hue_gap(selective_color.rgb_hue(*rgb), hue_of(muted)))
        self.assertLess(max(errors[None]), 6)
        self.assertLess(max(errors[None]), max(errors[pipettes.SAMPLE_RADIUS]))


class ScanTests(unittest.TestCase):
    """River's review of PR #404: an unused hue is no adjustment."""

    SETTINGS = {"levels": (12, 1.2, 240), "wb_gains": (1.1, 1.0, 0.9)}
    HUE = {"op": "selective_color", "v": 1, "custom1_center": 40.0}
    IDLE = (
        HUE,
        {"op": "curves", "v": 1},
        {"op": "color_balance", "v": 1},
        {"op": "saturation", "v": 1},
        {"op": "sharpen", "v": 1, "radius": 3.0},
    )

    def scan(self, *extra, **settings):
        exposure = {**settings, "extra_ops": [dict(op) for op in extra]}
        image, steps = jobs.apply_exposure_adjustments(
            grainy(ORANGE, (120, 80), 30), exposure
        )
        self.assertEqual(jobs.adjustment_steps(exposure), steps)
        return image.tobytes(), steps

    def test_a_tool_that_changes_nothing_leaves_the_scan_as_it_was(self):
        for op in self.IDLE:
            with self.subTest(op=op["op"]):
                self.assertEqual(self.scan(op, **self.SETTINGS), self.scan(**self.SETTINGS))
                self.assertEqual(self.scan(op), self.scan())
                self.assertEqual(self.scan(op)[1], [])

    def test_a_tool_in_use_still_counts_beside_one_that_is_not(self):
        used = {**self.HUE, "custom1_saturation": -1.0}
        plain = self.scan(**self.SETTINGS)
        changed = self.scan(used, {"op": "saturation", "v": 1}, **self.SETTINGS)
        self.assertNotEqual(changed[0], plain[0])
        self.assertEqual(changed[1], [*plain[1], "selective colour"])

    def test_a_sharpen_radius_counts_with_the_amount_the_exposure_holds(self):
        radius = {"op": "sharpen", "v": 1, "radius": 3.0}
        with_radius = self.scan(radius, sharpen=1.5)
        self.assertEqual(with_radius[1], ["sharpen"])
        self.assertNotEqual(with_radius[0], self.scan(sharpen=1.5)[0])

    def test_a_scan_with_only_a_hue_writes_no_file_and_keeps_the_hue(self):
        folder = Path(tempfile.mkdtemp(prefix="pn-hue-scan-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        capture = folder / "scan.tiff"
        patches_image().save(capture)
        exposure = {"extra_ops": [dict(self.HUE)]}
        with Image.open(capture) as opened:
            image, steps = jobs.apply_exposure_adjustments(opened, exposure)
            written = jobs.write_adjusted_outputs(
                exposure, capture, image, folder / "scan_adjusted.tiff", steps
            )
        self.assertEqual(written, (None, None))
        self.assertEqual([path.name for path in folder.iterdir()], ["scan.tiff"])
        (kept,) = recipe.exposure_full_recipe(exposure).ops
        self.assertEqual(kept["custom1_center"], 40.0)


class DeepSaveTests(unittest.TestCase):
    """A picked range that changes no colour yet leaves a save as deep as it was."""

    def save(self, *ops):
        folder = Path(tempfile.mkdtemp(prefix="pn-pick-hue-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        source = folder / "scan.tiff"
        patches_image().save(source)
        reply = {"bits_per_sample": 16}
        with mock.patch("studio.venv_worker.request", return_value=reply) as request:
            result = render.render_file(source, Recipe(ops=list(ops)), folder / "o.tiff", "48")
        return result, request

    def test_a_hue_picked_but_not_used_yet_is_no_reason_to_save_8_bits(self):
        levels = {"op": "levels", "v": 1, "black": 10, "mid": 1.2, "white": 240}
        picked = {"op": "selective_color", "v": 1, "custom1_center": 190.0}
        plain, plain_request = self.save(levels)
        result, request = self.save(levels, picked)
        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["backend"], plain["backend"])
        self.assertEqual(result["bits_per_sample"], 16)
        self.assertEqual(
            request.call_args.kwargs["luts"], plain_request.call_args.kwargs["luts"]
        )

    def test_a_range_in_use_still_says_why_the_save_is_8_bits(self):
        used = {
            "op": "selective_color", "v": 1, "custom1_center": 190.0, "custom1_saturation": 0.5,
        }
        result, request = self.save(used)
        request.assert_not_called()
        self.assertEqual(result["bits_per_sample"], 8)
        self.assertIn("selective_color", result["error"])


# --- the two pages -----------------------------------------------------------


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class _PageCase(unittest.TestCase):
    """What a person does on either page, by the names on screen."""

    @classmethod
    def setUpClass(cls):
        from gi.repository import Adw, Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI tests: {exc}")
        Adw.init()

    def make_folder(self):
        folder = Path(tempfile.mkdtemp(prefix="pn-pick-hue-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        return folder

    def use_page(self, page, canvas):
        from studio.ui.adjust_panel import AdjustmentPanel

        self.page = page
        self.canvas = canvas
        self.panel = gui_harness.find_instance(page, AdjustmentPanel)
        self.tool = self.panel.tools["selective_color"]

    def choose_range(self, label):
        from studio.ui.tools.selective_color_panel import RANGE_LABELS

        self.tool.range_row.set_selected(RANGE_LABELS.index(label))

    @property
    def pick_button(self):
        return gui_harness.find(
            self.page, "toggle-button", "Pick Hue for selective colour", reachable=None
        )

    def start_pick(self):
        self.pick_button.set_active(True)
        self.assertEqual(self.canvas.get_tool(), "pick")

    def pick(self, colour):
        self.start_pick()
        self.click_on(colour)

    def click_on(self, colour):
        gtk_click(self.canvas, *spot_on(colour))

    def get_center(self, name="custom1"):
        """The centre in the recipe, or None when selective colour is not in it."""
        op = next(
            (op for op in self.panel.get_recipe().ops if op["op"] == "selective_color"), None
        )
        return op and op[f"{name}_center"]

    def assert_says(self, text):
        def is_shown():
            return any(text in shown for shown in gui_harness.visible_texts(self.page))

        gui_harness.wait_until(is_shown)
        self.assertTrue(is_shown(), f"nothing says {text!r}")


class EditPaneTests(_PageCase):
    def setUp(self):
        from studio.ui.edit_page import EditPage

        folder = self.make_folder()
        self.scan = folder / "scan.tiff"
        self.other = folder / "other.tiff"
        self.grey = folder / "grey.tiff"
        patches_image().save(self.scan)
        patches_image().transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(self.other)
        patches_image().convert("L").save(self.grey)
        self.bytes_before = self.scan.read_bytes()
        gui_harness.finish_work_before_cleanup(self, debounce=True)
        page = EditPage(presets_dir=folder / "presets")
        self.use_page(page, page.canvas)
        self.open(self.scan)
        self.choose_range("Custom 1")

    def tearDown(self):
        self.assertEqual(self.scan.read_bytes(), self.bytes_before, "the original was modified")

    def open(self, path):
        """Open ``path``, or click it in the file list when it is open already."""
        if not self.page.open_files([str(path)]):
            from gi.repository import Gtk

            row = next(
                widget for widget in gui_harness.walk(self.page)
                if isinstance(widget, Gtk.ListBoxRow) and gui_harness.shows_text(widget, path.name)
            )
            row.get_parent().select_row(row)
        gui_harness.wait_until(
            lambda: self.page.get_current_path() == str(path)
            and self.page.get_current_base() is not None
        )
        self.assertEqual(self.page.get_current_path(), str(path))
        self.assertIsNotNone(self.page.get_current_base())

    def test_a_click_centres_the_range_on_that_colour(self):
        tool_before = self.canvas.get_tool()
        for colour in (TEAL, CRIMSON, ORANGE):
            with self.subTest(colour=colour):
                self.pick(colour)
                self.assertLessEqual(hue_gap(self.get_center(), hue_of(colour)), 1)
                self.assertEqual(self.tool.center_row.get_value(), self.get_center())
                self.assert_says(
                    f"Custom 1 is now centred on hue {round(hue_of(colour))}°."
                )
                self.assertFalse(self.pick_button.get_active(), "one click, one pick")
                self.assertEqual(self.canvas.get_tool(), tool_before)
        self.assertEqual(self.get_center("custom2"), 210.0)

    def test_the_other_custom_range_is_picked_on_its_own(self):
        self.pick(TEAL)
        self.choose_range("Custom 2")
        self.pick(CRIMSON)
        self.assertLessEqual(hue_gap(self.get_center("custom1"), hue_of(TEAL)), 1)
        self.assertLessEqual(hue_gap(self.get_center("custom2"), hue_of(CRIMSON)), 1)

    def test_the_picked_colour_is_the_one_the_range_then_changes(self):
        self.pick(TEAL)
        self.tool.width_row.set_value(30)
        self.tool.saturation_row.set_value(-100)
        after = render.render(patches_image(), self.panel.get_recipe())[0]
        turned_grey = after.getpixel(tuple(int(v) for v in spot_on(TEAL)))
        self.assertLessEqual(max(turned_grey) - min(turned_grey), 2)
        for colour in (ORANGE, CRIMSON, GREY):
            self.assertEqual(after.getpixel(tuple(int(v) for v in spot_on(colour))), colour)

    def test_the_hue_is_the_one_after_the_white_balance(self):
        self.page.commit_recipe(Recipe(ops=[WHITE_BALANCE]))
        self.pick(ORANGE)
        self.assert_says("Custom 1 is now centred on hue")
        balanced = render.render(patches_image(), Recipe(ops=[WHITE_BALANCE]))[0].getpixel(
            tuple(int(v) for v in spot_on(ORANGE))
        )
        self.assertLessEqual(hue_gap(self.get_center(), hue_of(balanced)), 1)
        self.assertGreater(hue_gap(self.get_center(), hue_of(ORANGE)), 10)

    def test_a_grey_spot_changes_nothing_and_says_why(self):
        self.pick(TEAL)
        kept = self.get_center()
        self.page.undo()
        self.page.redo()
        recipe = self.panel.get_recipe().to_dict()
        self.pick(GREY)
        self.assert_says(
            f"That spot is grey, so it has no hue to pick. Custom 1 stays at {kept:.0f}°."
        )
        self.assertEqual(self.panel.get_recipe().to_dict(), recipe)
        self.assertFalse(self.pick_button.get_active())
        self.assertTrue(self.page.undo())  # the pick on TEAL, not the grey one
        self.assertIsNone(self.get_center())

    def test_a_pick_is_one_undo_step_before_the_range_changes_anything(self):
        self.page.commit_recipe(Recipe(ops=[WHITE_BALANCE]))
        self.pick(TEAL)
        self.assert_says("Custom 1 is now centred on hue")
        picked = self.get_center()
        self.assertTrue(self.page.undo())
        self.assertIsNone(self.get_center())
        self.assertEqual(self.tool.center_row.get_value(), 30)
        self.assertEqual([op["op"] for op in self.panel.get_recipe().ops], ["neutral"])
        self.assertTrue(self.page.redo())
        self.assertEqual(self.get_center(), picked)

    def test_the_picked_hue_is_still_there_after_looking_at_another_file(self):
        self.pick(TEAL)
        picked = self.get_center()
        self.open(self.other)
        self.assertIsNone(self.get_center())
        self.open(self.scan)
        self.assertEqual(self.get_center(), picked)

    def test_resetting_the_hue_leaves_no_trace_in_the_settings(self):
        self.pick(TEAL)
        gui_harness.click(self.tool.control_reset_buttons[self.tool.center_row])
        self.assertEqual(self.panel.get_recipe().ops, [])

    def test_a_click_beside_the_picture_keeps_waiting(self):
        self.start_pick()
        self.assert_says("Click a colour in the image to centre Custom 1 on it.")
        gtk_click(self.canvas, -5, 5)
        self.assert_says("Click inside the image")
        self.assertTrue(self.pick_button.get_active())
        self.click_on(TEAL)
        self.assertLessEqual(hue_gap(self.get_center(), hue_of(TEAL)), 1)

    def test_a_waiting_pick_ends_when_its_button_goes_away(self):
        def choose_beginner():
            self.panel.set_mode("beginner")
            self.addCleanup(self.panel.set_mode, "expert")

        for name, hide_button in {
            "another range": lambda: self.choose_range("Reds"),
            "the other custom range": lambda: self.choose_range("Custom 2"),
            "Beginner": choose_beginner,
            "a grey file": lambda: self.open(self.grey),
        }.items():
            with self.subTest(name):
                self.panel.set_mode("expert")
                self.choose_range("Custom 1")
                tool_before = self.canvas.get_tool()
                self.start_pick()
                hide_button()
                self.assertFalse(self.pick_button.get_active())
                self.assertEqual(self.canvas.get_tool(), tool_before)
                self.click_on(TEAL)
                self.assertIsNone(self.get_center())

    def test_a_slow_pick_goes_to_the_range_it_was_made_for(self):
        self.page.commit_recipe(Recipe(ops=[HEAL]))
        self.pick(TEAL)  # Smart Heal runs first, off the window thread
        self.assert_says("Reading the picked spot")
        self.choose_range("Custom 2")
        gui_harness.wait_until(lambda: self.get_center() is not None)
        self.assertLessEqual(hue_gap(self.get_center("custom1"), hue_of(TEAL)), 1)
        self.assertEqual(self.get_center("custom2"), 210.0)
        self.assertEqual(self.tool.center_row.get_value(), 210)
        self.assert_says("Custom 1 is now centred on hue")

    def test_only_a_custom_range_has_a_settable_hue(self):
        with self.assertRaises(ValueError):
            self.tool.set_range_center("red", 40)
        self.assertEqual(self.panel.get_recipe().ops, [])


class PreviewWindowTests(_PageCase):
    """The Preview window has the same panel, so the button works there too."""

    def test_a_click_in_the_exposure_centres_the_range(self):
        from studio.settings import Settings
        from studio.ui.preview_canvas import PreviewCanvas
        from studio.ui.preview_window import PreviewWindow

        folder = self.make_folder()
        path = folder / "preview.tiff"
        image = patches_image()
        image.save(path)
        window = PreviewWindow(settings=Settings(path=folder / "settings.json"))
        self.addCleanup(window.destroy)
        gui_harness.finish_work_before_cleanup(self, debounce=True)
        with mock.patch("studio.framedetect.detect_frames", return_value={"frames": []}):
            window.show_preview({
                "width": image.width, "height": image.height,
                "dpi": (25.4, 25.4), "output_path": str(path),
            })
        self.use_page(window, gui_harness.find_instance(window, PreviewCanvas))
        self.canvas.set_exposures([])
        self.canvas.add_exposure_px((PATCH, 0, PATCH * 3, PATCH))  # teal and crimson
        self.panel.set_mode("expert")
        self.choose_range("Custom 1")
        self.start_pick()
        self.click_on(ORANGE)  # beside the exposure
        self.assertIsNone(self.get_center())
        self.click_on(CRIMSON)
        self.assertLessEqual(hue_gap(self.get_center(), hue_of(CRIMSON)), 1)
        self.assert_says("Custom 1 is now centred on hue")


if __name__ == "__main__":
    unittest.main()
