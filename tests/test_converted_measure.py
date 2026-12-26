"""Issue #177: with a negative conversion on, tools measure the converted picture.

Levels, Curves, Adaptive contrast and white balance all run after
``Negative conversion``, but their histograms, ``Auto`` and
``Use as white balance`` read the raw negative. These tests cover the
issue's acceptance criteria:

- the Levels and Curves histograms are those of the picture rendered up
  to ``levels`` / ``curves``, counted off the window thread;
- Adaptive contrast's ``Auto`` writes ``suggest_params`` of the picture
  rendered up to ``adaptive_contrast``;
- ``Use as white balance`` makes the picked spot neutral in the render,
  inside and outside the exposure's box;
- without a conversion all three behave exactly as before.

No scanner and no filmscan venv; scratch files only. The GUI tests need
a display.

Issue: https://github.com/NRC2021/densilume/issues/177

Run from the repo root:

    python3 -m unittest tests.test_converted_measure -v
"""

import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from studio import adjust, pipettes, recipe as recipes  # noqa: E402
from studio.ops import adaptive_contrast, invert  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from studio.render import proxy_image, render  # noqa: E402
from studio.ui import stage_histograms  # noqa: E402
from tests import gui_harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

HEAL = {"op": "defect_repair", "v": 1, "sensitivity": 50}
WHITE_BALANCE = {"op": "neutral", "v": 1, "gains": [1.1, 1.0, 0.8]}
LEVELS = {"op": "levels", "v": 1, "black": 20, "mid": 1.3, "white": 230}
CURVES = {"op": "curves", "v": 1, "master": [[0, 0], [128, 150], [255, 255]]}


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def colour_negative(size=(96, 64)):
    """A colour negative's scan: dark, flat and orange, every pixel usable."""
    width, height = size
    image = Image.new("RGB", size)
    image.putdata(
        [
            (120 + x * 90 // width, 60 + y * 80 // height, 30 + (x + y) * 50 // (width + height))
            for y in range(height)
            for x in range(width)
        ]
    )
    return image


def conversion_for(image):
    """The ``invert`` op the tool's own Auto writes for ``image``."""
    params = invert.suggest_params(image, kind="negative-color")
    return {"op": invert.ID, "v": 1, **params}


def rendered_up_to(image, recipe, op_id):
    """``image`` through the ops before ``op_id``: what that tool receives."""
    return render(image, recipe, upto=pipettes.ops_before(recipe, op_id))[0]


def rgb_only(histogram):
    return {key: histogram[key] for key in ("red", "green", "blue")}


def is_window_thread():
    return threading.current_thread() is threading.main_thread()


class ThreadSpy:
    """Wraps a function; ``threads`` says for each call: on the window thread?"""

    def __init__(self, real):
        self.real = real
        self.threads = []

    def __call__(self, *args, **kwargs):
        self.threads.append(is_window_thread())
        return self.real(*args, **kwargs)


# --- the counts themselves (headless) ----------------------------------------


class CountTests(unittest.TestCase):
    """What :class:`StageHistograms` counts, with its seams made synchronous."""

    def setUp(self):
        self.delivered = []
        self.timers = []
        self.jobs = []
        self.histograms = stage_histograms.StageHistograms(
            self.delivered.append,
            schedule=lambda _delay, fire, job: self.timers.append((fire, job)) or len(self.timers),
            cancel_timer=lambda number: self.timers.__setitem__(number - 1, None),
            start_worker=self.jobs.append,
            post_to_main=lambda deliver, *args: deliver(*args),
        )
        self.negative = colour_negative()

    def fire_timers(self):
        timers, self.timers[:] = list(self.timers), []
        for timer in timers:
            if timer is not None:
                fire, job = timer
                fire(job)

    def run_jobs(self):
        jobs, self.jobs[:] = list(self.jobs), []
        for job in jobs:
            job()

    def count(self, source, recipe, single_band=False):
        self.histograms.request_converted(source, recipe, single_band)
        self.fire_timers()
        self.run_jobs()
        return self.delivered[-1]

    def assert_counts(self, counts, source, recipe):
        for op_id in ("levels", "curves"):
            expected = adjust.histogram(rendered_up_to(source, recipe, op_id))
            self.assertEqual(counts[op_id], expected, op_id)

    def test_each_tool_gets_the_picture_rendered_up_to_it(self):
        conversion = conversion_for(self.negative)
        cases = {
            "conversion only": [conversion],
            "white balance and levels": [conversion, WHITE_BALANCE, LEVELS, CURVES],
            "Smart Heal first": [HEAL, conversion, WHITE_BALANCE, LEVELS],
        }
        raw = adjust.histogram(self.negative)
        for name, ops in cases.items():
            with self.subTest(name):
                recipe = Recipe(ops=ops)
                counts = self.count(self.negative, recipe)
                self.assert_counts(counts, self.negative, recipe)
                self.assertNotEqual(counts["levels"], raw)

    def test_a_grey_file_is_converted_as_one_channel(self):
        grey = self.negative.convert("L")
        recipe = Recipe(ops=[{
            "op": invert.ID, "v": 1, **invert.suggest_params(grey, kind="negative-bw"),
        }])
        counts = self.count(grey.convert("RGB"), recipe, single_band=True)
        self.assert_counts(counts, grey, recipe)

    def test_a_large_file_is_counted_on_the_live_previews_copy(self):
        large = colour_negative((96, 64)).resize((2400, 1600))
        recipe = Recipe(ops=[conversion_for(self.negative)])
        counts = self.count(large, recipe)
        self.assertEqual(sum(counts["levels"]["luma"]), 1200 * 800)
        self.assert_counts(counts, proxy_image(large), recipe)

    def test_smart_heal_runs_again_only_when_it_has_to(self):
        conversion = conversion_for(self.negative)
        with mock.patch("studio.adjust.smart_heal", side_effect=adjust.smart_heal) as heal:
            self.count(self.negative, Recipe(ops=[HEAL, conversion]))
            self.count(self.negative, Recipe(ops=[HEAL, conversion, LEVELS]))
            self.assertEqual(heal.call_count, 1, "a Levels edit healed the picture again")
            stronger = Recipe(ops=[{**HEAL, "sensitivity": 80}, conversion])
            counts = self.count(self.negative, stronger)
            self.assertEqual(heal.call_count, 2)
            other = colour_negative((40, 40))
            self.count(other, stronger)
            self.assertEqual(heal.call_count, 3, "another picture got this one's counts")
        self.assert_counts(counts, self.negative, stronger)

    def test_only_the_newest_request_is_shown(self):
        conversion = conversion_for(self.negative)
        newest = Recipe(ops=[conversion, WHITE_BALANCE])
        self.histograms.request_converted(self.negative, Recipe(ops=[conversion]))
        self.fire_timers()
        self.histograms.request_converted(self.negative, Recipe(ops=[conversion, LEVELS]))
        self.histograms.request_converted(self.negative, newest)
        self.fire_timers()
        self.run_jobs()
        self.assertEqual(len(self.delivered), 1)
        self.assert_counts(self.delivered[0], self.negative, newest)

        self.histograms.request_converted(self.negative, newest)
        self.fire_timers()
        self.histograms.cancel()
        self.run_jobs()
        self.assertEqual(len(self.delivered), 1, "a cancelled count was shown")

    def test_a_picture_that_cannot_be_rendered_has_no_counts(self):
        # Different curves per channel cannot convert a one-channel file.
        counts = self.count(
            self.negative, Recipe(ops=[conversion_for(self.negative)]), single_band=True
        )
        self.assertIsNone(counts)


class ConvertColourTests(unittest.TestCase):
    """``pipettes.convert_colour``: one colour through the conversion alone."""

    def test_it_is_the_conversion_of_that_pixel(self):
        negative = colour_negative()
        recipe = Recipe(ops=[HEAL, conversion_for(negative), WHITE_BALANCE, LEVELS])
        converted = render(negative, Recipe(ops=[conversion_for(negative)]))[0]
        for spot in ((0, 0), (50, 20), (95, 63)):
            self.assertEqual(
                pipettes.convert_colour(negative.getpixel(spot), recipe),
                converted.getpixel(spot),
            )

    def test_without_a_conversion_it_is_the_colour_itself(self):
        self.assertEqual(
            pipettes.convert_colour((10, 20, 30), Recipe(ops=[WHITE_BALANCE])), (10, 20, 30)
        )


# --- the panel ---------------------------------------------------------------


class _DisplayTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")

    def spy_on(self, target):
        """Record on which thread ``target`` runs."""
        module, name = target.rsplit(".", 1)
        spy = ThreadSpy(getattr(sys.modules[module], name))
        patcher = mock.patch(target, spy)
        patcher.start()
        self.addCleanup(patcher.stop)
        return spy

    def shown(self, panel):
        """The counts Levels and Curves show."""
        return (
            panel.tools["levels"].histogram.get_counts(),
            panel.tools["curves"].widget.get_counts(),
        )

    def assert_shows(self, panel, levels, curves):
        """Wait until the two histograms are those of these two pictures."""
        expected = (adjust.histogram(levels), rgb_only(adjust.histogram(curves)))
        gui_harness.wait_until(lambda: self.shown(panel) == expected)
        self.assertEqual(self.shown(panel), expected)

    def assert_shows_stages(self, panel, source):
        recipe = panel.get_recipe()
        self.assert_shows(
            panel,
            rendered_up_to(source, recipe, "levels"),
            rendered_up_to(source, recipe, "curves"),
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PanelHistogramTests(_DisplayTestCase):
    """The Levels and Curves histograms on the real panel."""

    def setUp(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        self.negative = colour_negative()
        self.conversion = conversion_for(self.negative)
        self.panel = AdjustmentPanel()
        self.changes = []
        self.panel.connect("changed", lambda _panel: self.changes.append(1))

    def test_the_histograms_are_those_of_the_converted_picture(self):
        self.panel.set_recipe(Recipe(ops=[self.conversion]))
        self.panel.set_source_image(self.negative)
        self.assert_shows_stages(self.panel, self.negative)
        self.assertNotEqual(self.shown(self.panel)[0], adjust.histogram(self.negative))
        self.assertEqual(self.changes, [])

    def test_the_negatives_own_counts_never_show_meanwhile(self):
        self.panel.set_recipe(Recipe(ops=[self.conversion]))
        self.panel.set_source_image(self.negative)
        self.assertEqual(self.shown(self.panel), (None, None))
        # Counts the Edit pane made of the file land while it is converted.
        self.panel.set_source_image(self.negative, histogram=None)
        self.panel.set_source_histogram(adjust.histogram(self.negative))
        self.assertEqual(self.shown(self.panel), (None, None))
        self.assert_shows_stages(self.panel, self.negative)

    def test_they_follow_the_settings_before_each_tool(self):
        self.panel.set_recipe(Recipe(ops=[self.conversion]))
        self.panel.set_source_image(self.negative)
        self.assert_shows_stages(self.panel, self.negative)
        levels_before, curves_before = self.shown(self.panel)
        self.panel.tools["levels"].black_row.set_value(40)
        self.assert_shows_stages(self.panel, self.negative)
        levels_after, curves_after = self.shown(self.panel)
        self.assertEqual(levels_after, levels_before)
        self.assertNotEqual(curves_after, curves_before)

    def test_counting_a_converted_picture_stays_off_the_window_thread(self):
        spy = self.spy_on("studio.adjust.histogram")
        self.panel.set_recipe(Recipe(ops=[HEAL, self.conversion]))
        self.panel.set_source_image(self.negative)
        self.panel.tools["levels"].black_row.set_value(40)
        gui_harness.wait_until(lambda: None not in self.shown(self.panel))
        self.assertNotIn(None, self.shown(self.panel))
        self.assertIn(False, spy.threads)
        self.assertNotIn(True, spy.threads, "counted on the window thread")

    def test_without_a_conversion_they_are_the_source_images_at_once(self):
        """Exactly as before, whatever other tools are on."""
        raw = adjust.histogram(self.negative)
        self.panel.set_recipe(Recipe(ops=[WHITE_BALANCE, LEVELS]))
        self.panel.set_source_image(self.negative)
        self.assertEqual(self.shown(self.panel), (raw, rgb_only(raw)))
        self.panel.tools["levels"].black_row.set_value(40)
        gui_harness.wait_until(lambda: False, timeout=0.3)
        self.assertEqual(self.shown(self.panel), (raw, rgb_only(raw)))

    def test_switching_the_conversion_off_brings_the_source_images_back(self):
        for from_page in (False, True):
            with self.subTest(counted_by_the_page=from_page):
                counts = {"histogram": adjust.histogram(self.negative)} if from_page else {}
                self.panel.set_recipe(Recipe(ops=[self.conversion]))
                self.panel.set_source_image(self.negative, **counts)
                self.assert_shows_stages(self.panel, self.negative)
                self.panel.set_recipe(Recipe())
                self.assert_shows(self.panel, self.negative, self.negative)

    def test_no_image_shows_no_histogram(self):
        self.panel.set_recipe(Recipe(ops=[self.conversion]))
        self.panel.set_source_image(self.negative)
        self.panel.set_source_image(None)
        gui_harness.wait_until(lambda: False, timeout=0.3)
        self.assertEqual(self.shown(self.panel), (None, None))


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AdaptiveAutoTests(_DisplayTestCase):
    """Adaptive contrast's ``Auto``."""

    def setUp(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        self.negative = colour_negative()
        self.panel = AdjustmentPanel()
        self.changes = []
        self.panel.connect("changed", lambda _panel: self.changes.append(1))
        self.tool = self.panel.tools["adaptive_contrast"]
        # The stage histograms' debounced count lands here, never in a
        # later test (#403).
        gui_harness.finish_work_before_cleanup(self, debounce=True)

    def show(self, ops):
        self.panel.set_recipe(Recipe(ops=ops))
        self.panel.set_source_image(self.negative)

    def click_auto(self):
        self.tool.auto_button.emit("clicked")

    def wait_for_change(self):
        gui_harness.wait_until(lambda: self.changes)
        self.assertEqual(len(self.changes), 1)

    def assert_wrote(self, picture):
        expected = adaptive_contrast.suggest_params(picture)
        written = self.tool.get_op()
        for key, value in expected.items():
            self.assertAlmostEqual(written[key], value, places=6, msg=key)

    def test_it_measures_the_picture_the_tool_receives(self):
        spy = self.spy_on("studio.ops.adaptive_contrast.suggest_params")
        self.show([conversion_for(self.negative), WHITE_BALANCE, LEVELS, CURVES])
        expected = rendered_up_to(self.negative, self.panel.get_recipe(), "adaptive_contrast")
        self.assertNotEqual(
            adaptive_contrast.suggest_params(expected),
            adaptive_contrast.suggest_params(self.negative),
            "the fixture must tell the two pictures apart",
        )
        spy.threads.clear()
        self.click_auto()
        self.assertFalse(self.tool.auto_button.get_sensitive())
        self.assertEqual(self.tool.auto_row.get_subtitle(), "Measuring this image…")
        self.wait_for_change()
        self.assertEqual(spy.threads, [False], "measured on the window thread")
        self.assert_wrote(expected)
        self.assertTrue(self.tool.auto_button.get_sensitive())
        self.assertIn("wrote explicit values", self.tool.auto_row.get_subtitle())

    def test_without_a_conversion_it_measures_the_source_image_at_once(self):
        self.show([WHITE_BALANCE, LEVELS])
        self.click_auto()
        self.assertEqual(len(self.changes), 1)
        self.assert_wrote(self.negative)

    def test_a_setting_changed_meanwhile_drops_the_measurement(self):
        self.show([conversion_for(self.negative)])
        self.click_auto()
        self.panel.tools["levels"].black_row.set_value(40)
        gui_harness.wait_until(lambda: False, timeout=0.3)
        self.assertEqual(len(self.changes), 1, "only the Levels edit")
        self.assertIsNone(self.tool.get_op())
        self.assertIn("was cancelled", self.tool.auto_row.get_subtitle())
        self.assertTrue(self.tool.auto_button.get_sensitive())

    def test_a_failed_measurement_changes_nothing_and_says_so(self):
        self.show([conversion_for(self.negative)])
        with mock.patch(
            "studio.ops.adaptive_contrast.suggest_params", side_effect=ValueError("stubbed")
        ):
            self.click_auto()
            gui_harness.wait_until(self.tool.auto_button.get_sensitive)
        self.assertEqual(self.changes, [])
        self.assertIsNone(self.tool.get_op())
        self.assertEqual(
            self.tool.auto_row.get_subtitle(),
            "Auto contrast could not measure this image: stubbed",
        )


# --- the two pages -----------------------------------------------------------


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class EditPaneTests(_DisplayTestCase):
    """The Edit pane opens a real file and converts it."""

    def test_an_open_negative_shows_the_converted_histograms(self):
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.edit_page import EditPage

        folder = Path(tempfile.mkdtemp(prefix="pn-converted-", dir=_SCRATCH_BASE)).resolve()
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        # The last live render and stage count land here, never in a
        # later test (#403).
        gui_harness.finish_work_before_cleanup(self, debounce=True)
        path = folder / "negative.tiff"
        negative = colour_negative()
        negative.save(path)
        before = path.read_bytes()
        page = EditPage(presets_dir=folder / "presets")
        panel = gui_harness.find_instance(page, AdjustmentPanel)
        page.open_files([str(path)])
        self.assert_shows(panel, negative, negative)
        page.commit_recipe(Recipe(ops=[conversion_for(negative), WHITE_BALANCE]))
        self.assert_shows_stages(panel, negative)
        page.undo()
        self.assert_shows(panel, negative, negative)
        self.assertEqual(path.read_bytes(), before, "the original was modified")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class UseAsWhiteBalanceTests(_DisplayTestCase):
    """The Preview window's ``Pick Color`` → ``Use as white balance``."""

    BOX = (10, 10, 50, 50)
    INSIDE = (30.0, 20.0)
    OUTSIDE = (60.0, 30.0)

    def setUp(self):
        from studio.settings import Settings
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.preview_canvas import PreviewCanvas
        from studio.ui.preview_window import PreviewWindow

        self.folder = Path(
            tempfile.mkdtemp(prefix="pn-converted-", dir=_SCRATCH_BASE)
        ).resolve()
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.negative = colour_negative()
        path = self.folder / "preview.tiff"
        self.negative.save(path)
        self.window = PreviewWindow(settings=Settings(path=self.folder / "settings.json"))
        self.addCleanup(self.window.destroy)
        # The live preview's and the stage histograms' debounced work
        # lands before the window goes, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self, debounce=True)
        with mock.patch("studio.framedetect.detect_frames", return_value={"frames": []}):
            self.window.show_preview({
                "width": self.negative.width,
                "height": self.negative.height,
                "dpi": (25.4, 25.4),
                "output_path": str(path),
            })
        self.canvas = gui_harness.find_instance(self.window, PreviewCanvas)
        self.panel = gui_harness.find_instance(self.window, AdjustmentPanel)
        self.canvas.set_exposures([])
        self.canvas.add_exposure_px(self.BOX)
        self.exposure = self.canvas.selected_exposure()
        self.assertIsNotNone(self.exposure)
        conversion = Recipe(ops=[conversion_for(self.negative)])
        for spot in (self.INSIDE, self.OUTSIDE):  # a cast to remove, nothing clipped
            pixel = self.negative.getpixel(tuple(int(v) for v in spot))
            colour = pipettes.convert_colour(pixel, conversion)
            self.assertGreater(max(colour) - min(colour), 5)
            self.assertTrue(20 < min(colour) and max(colour) < 200)

    def set_tools(self, *ops):
        """Switch tools on as an edit does, so the exposure gets them."""
        self.panel.set_recipe(Recipe(ops=list(ops)))
        self.panel.emit("changed")

    def use_as_white_balance(self, spot, wait=True):
        from gi.repository import Gtk

        self.canvas.on_pick(*spot)
        # By the words it shows: #384 changes the button's hidden name.
        gui_harness.click(next(
            widget for widget in gui_harness.walk(self.window)
            if isinstance(widget, Gtk.Button) and widget.get_label() == "Use as white balance"
        ))
        if wait:
            gui_harness.wait_until(lambda: self.exposure.get("wb_gains") is not None)
            self.assertIsNotNone(self.exposure.get("wb_gains"))

    def assert_says(self, part):
        """Wait until a label on the window says ``part``."""

        def texts():
            return [text for text in gui_harness.visible_texts(self.window) if part in text]

        gui_harness.wait_until(texts)
        self.assertTrue(texts(), f"nothing says {part!r}")

    def assert_neutral(self, colour):
        self.assertLessEqual(max(colour) - min(colour), 1, f"not grey: {colour}")

    def test_the_picked_spot_is_neutral_in_the_converted_picture(self):
        self.set_tools(conversion_for(self.negative))
        self.use_as_white_balance(self.INSIDE)
        crop = self.negative.crop(self.BOX)
        result = render(crop, recipes.exposure_full_recipe(self.exposure))[0]
        spot = (int(self.INSIDE[0]) - self.BOX[0], int(self.INSIDE[1]) - self.BOX[1])
        self.assert_neutral(result.getpixel(spot))
        self.assertEqual(len(self.exposure["wb_points"]), 1)
        self.assert_says("stored on Exposure 1.")

    def test_a_spot_outside_the_box_is_neutral_too(self):
        self.set_tools(conversion_for(self.negative))
        self.use_as_white_balance(self.OUTSIDE)
        whole = render(self.negative, recipes.exposure_full_recipe(self.exposure))[0]
        self.assert_neutral(whole.getpixel(tuple(int(v) for v in self.OUTSIDE)))
        self.assertIsNone(self.exposure.get("wb_points"))

    def test_without_a_conversion_the_gains_are_the_picked_pixels(self):
        for spot in (self.INSIDE, self.OUTSIDE):
            with self.subTest(spot=spot):
                self.use_as_white_balance(spot)
                pixel = self.negative.getpixel(tuple(int(v) for v in spot))
                self.assertEqual(
                    tuple(self.exposure["wb_gains"]), adjust.white_balance_gains(pixel)
                )

    def test_a_pick_that_needs_smart_heal_stays_off_the_window_thread(self):
        self.set_tools(HEAL, conversion_for(self.negative))
        gui_harness.wait_until(lambda: False, timeout=0.5)  # the live preview's own heal
        spy = self.spy_on("studio.adjust.smart_heal")
        self.use_as_white_balance(self.INSIDE)
        self.assertIn(False, spy.threads)
        self.assertNotIn(True, spy.threads, "Smart Heal ran on the window thread")

    def test_a_pick_is_dropped_when_another_exposure_is_selected_meanwhile(self):
        self.set_tools(conversion_for(self.negative))
        other = self.canvas.add_exposure_px(self.BOX)  # the same box, to be nasty
        self.set_tools(conversion_for(self.negative))
        self.canvas.set_selected(0)
        self.use_as_white_balance(self.INSIDE, wait=False)
        self.canvas.set_selected(other)
        self.assert_says("The picture changed before the pick was read")
        self.assertEqual(
            [exposure.get("wb_gains") for exposure in self.canvas.exposures], [None, None]
        )


if __name__ == "__main__":
    unittest.main()
