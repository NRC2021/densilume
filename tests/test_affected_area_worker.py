"""Issue #295: Show affected area is built on the live-preview worker.

With Selective colour's ``Show affected area`` on, the mask used to be
built on the GTK thread for every live result: the ops before
``selective_color`` (Smart Heal among them) were rendered again there, so
each Levels change froze the window for about 0.7 s on a 1200 px preview.
The mask is now built by the live-preview worker, alongside the preview it
belongs to, and handed back with it; the GTK thread only makes the texture.

Layers (no scanner, no installed tool):

1. ``LiveViewControllerTests`` (headless) -- ``LivePreviewController``
   runs a request's ``view`` on the worker after the render and delivers
   ``on_result(image, shown)``; a mask still arriving for an older preview
   is dropped like the preview itself; a view that fails is reported like
   a failed render; a request without a view is delivered as before.

2. ``WorkerMaskTests`` (display canary) -- the mask the worker draws from
   ``AdjustmentPanel.live_view()`` equals the mask built before #295 (a
   frozen copy of that code is below), for the same settings, on a second
   thread; the snapshot ignores later edits; Show clipping is drawn there
   too.

3. ``EditPaneWorkerTests`` / ``PreviewWindowWorkerTests`` (display
   canary) -- the real pages with a real controller, real worker threads
   and the real main loop: with the mask on and Smart Heal set, a Levels
   change (``set_value`` on the Black point row, as typing does) runs no
   render and no mask on the window thread, and the overlay shown is the
   mask built before #295.

Run from the repo root:

    GTK_A11Y=none python3 -m unittest tests.test_affected_area_worker -v
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.ops as ops  # noqa: E402
import studio.render as render_module  # noqa: E402
from studio.ops import selective_color as sc  # noqa: E402
from studio.recipe import Recipe  # noqa: E402
from studio.ui.live_preview import LivePreviewController  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041",
    model="Epson Perfection V550 Photo",
)


def _gtk_available():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


def make_scratch_dir():
    return Path(tempfile.mkdtemp(prefix="pn-rc295-", dir=_SCRATCH_BASE)).resolve()


def colour_fixture(width=120, height=80):
    """Six hue bands with a few dark specks (so Smart Heal has work)."""
    image = Image.new("RGB", (width, height))
    bands = [
        (200, 40, 40), (200, 200, 40), (40, 200, 40),
        (40, 200, 200), (40, 40, 200), (200, 40, 200),
    ]
    step = width // len(bands)
    for index, colour in enumerate(bands):
        image.paste(Image.new("RGB", (step, height), colour), (index * step, 0))
    for fx, fy in ((0.06, 0.11), (0.27, 0.51), (0.51, 0.27), (0.79, 0.87), (0.92, 0.15)):
        image.putpixel((int(fx * width), int(fy * height)), (5, 5, 5))
    return image


def mask_before_295(source, live, values, range_name, recipe):
    """FROZEN copy of the mask code before #295, for equality checks.

    ``SelectiveColorTool._upstream_image`` + ``affected_area_preview`` on
    main 934bd36/b8b537c: render the source through the ops BEFORE
    ``selective_color``, weigh the selected range, scale to the live size.
    """
    if source is None:
        base = live
    else:
        position = ops.CANONICAL_ORDER.index("selective_color")
        upstream = [
            op for op in recipe.ops if ops.CANONICAL_ORDER.index(op["op"]) < position
        ]
        base = render_module.render_proxy(source, Recipe(ops=upstream))
    shown = sc.mask_preview(base, values, ranges=(range_name,))
    if shown.size != live.size:
        shown = shown.resize(live.size)
    return shown


def pump_until(predicate, timeout=20.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


def pump_for(seconds):
    pump_until(lambda: False, timeout=seconds)


class ThreadRecorder:
    """Wraps the render and mask functions, noting the thread of each call."""

    def __init__(self, test_case):
        self.calls = []
        main = threading.main_thread()
        real_render = render_module.render
        real_mask = sc.mask_preview

        def recording(name, real):
            def wrapper(*args, **kwargs):
                self.calls.append((name, threading.current_thread() is main))
                return real(*args, **kwargs)

            return wrapper

        for target, name, real in (
            ("studio.render.render", "render", real_render),
            ("studio.ops.selective_color.mask_preview", "mask_preview", real_mask),
        ):
            patch = mock.patch(target, side_effect=recording(name, real))
            patch.start()
            test_case.addCleanup(patch.stop)

    def clear(self):
        del self.calls[:]

    def on_gtk_thread(self):
        return [name for name, is_main in self.calls if is_main]

    def on_worker(self):
        return {name for name, is_main in self.calls if not is_main}


# --- 1. the controller ------------------------------------------------------


class LiveViewControllerTests(unittest.TestCase):
    """A request's ``view`` runs on the worker; stale masks are dropped."""

    def setUp(self):
        self.timers = []
        self.workers = []
        self.results = []
        self.errors = []
        self.controller = LivePreviewController(
            lambda *args: self.results.append(args),
            self.errors.append,
            render_fn=lambda image, recipe: f"rendered:{image}",
            schedule=lambda ms, fn: self.timers.append(fn) or len(self.timers),
            cancel_timer=lambda handle: None,
            start_worker=self.workers.append,
            post_to_main=lambda fn, *args: fn(*args),
        )
        self.recipe = Recipe(ops=[{"op": "levels", "v": 1, "black": 10}])

    def fire(self):
        self.timers.pop(0)()

    def test_view_runs_on_the_worker_and_is_delivered_with_the_preview(self):
        seen = []

        def view(image):
            seen.append(image)
            return f"mask:{image}"

        self.controller.request("src", self.recipe, view=view)
        self.fire()
        self.assertEqual(seen, [])  # nothing drawn before the worker runs
        self.workers.pop(0)()
        self.assertEqual(seen, ["rendered:src"])
        self.assertEqual(self.results, [("rendered:src", "mask:rendered:src")])

    def test_mask_for_an_older_preview_is_dropped(self):
        self.controller.request("old", self.recipe, view=lambda image: "old-mask")
        self.fire()
        self.controller.request("new", self.recipe, view=lambda image: "new-mask")
        self.fire()
        self.workers.pop(0)()  # the older preview and its mask finish last-but-one
        self.assertEqual(self.results, [])
        self.assertEqual(self.controller.dropped, 1)
        self.workers.pop(0)()
        self.assertEqual(self.results, [("rendered:new", "new-mask")])

    def test_failing_view_is_reported_like_a_failed_render(self):
        def view(_image):
            raise ValueError("mask broke")

        self.controller.request("src", self.recipe, view=view)
        self.fire()
        self.workers.pop(0)()
        self.assertEqual(self.results, [])
        self.assertEqual(self.errors, ["mask broke"])

    def test_request_without_a_view_is_delivered_as_before(self):
        self.controller.request("src", self.recipe)
        self.fire()
        self.workers.pop(0)()
        self.assertEqual(self.results, [("rendered:src",)])


# --- 2. the panel snapshot --------------------------------------------------


class _DisplayTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not GTK_AVAILABLE:
            raise unittest.SkipTest("PyGObject/GTK4 unavailable")
        from gi.repository import Gtk

        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display: {exc}")


def run_on_thread(fn, *args):
    """``fn(*args)`` on a fresh thread; its result (re-raises its error)."""
    box = {}

    def target():
        try:
            box["value"] = fn(*args)
        except BaseException as exc:  # pragma: no cover - surfaced below
            box["error"] = exc

    thread = threading.Thread(target=target)
    thread.start()
    thread.join(30)
    if "error" in box:
        raise box["error"]
    return box["value"]


class WorkerMaskTests(_DisplayTestCase):
    """The worker's mask equals the mask built before #295."""

    def setUp(self):
        from studio.ui.adjust_panel import AdjustmentPanel
        from studio.ui.tools.selective_color_panel import RANGE_LABELS

        self.panel = AdjustmentPanel()
        self.tool = self.panel.tools["selective_color"]
        self.labels = RANGE_LABELS
        self.source = colour_fixture()

    def set_up_mask(self):
        self.panel.set_recipe(
            Recipe(
                ops=[
                    {"op": "defect_repair", "v": 1, "sensitivity": 60},
                    {"op": "levels", "v": 1, "black": 20, "mid": 1.2, "white": 230},
                    {"op": "selective_color", "v": 1, "yellow_hue": 12},
                ]
            )
        )
        self.panel.set_source_image(self.source)
        self.tool.mask_row.set_active(True)
        self.tool.range_row.set_selected(self.labels.index("Yellows"))
        self.tool.width_row.set_value(50)

    def test_worker_mask_equals_the_mask_built_before_295(self):
        self.set_up_mask()
        recipe = self.panel.get_recipe()
        live = render_module.render_proxy(self.source, recipe)
        view = self.panel.live_view()
        shown = run_on_thread(view, live)
        expected = mask_before_295(
            self.source, live, dict(self.tool._values), "yellow", recipe
        )
        self.assertEqual(shown.mode, expected.mode)
        self.assertEqual(shown.size, expected.size)
        self.assertEqual(shown.tobytes(), expected.tobytes())

    def test_worker_mask_at_a_different_live_size_is_scaled_the_same(self):
        self.set_up_mask()
        recipe = self.panel.get_recipe()
        live = Image.new("RGB", (60, 40), (9, 9, 9))  # a smaller stand-in result
        shown = run_on_thread(self.panel.live_view(), live)
        expected = mask_before_295(
            self.source, live, dict(self.tool._values), "yellow", recipe
        )
        self.assertEqual(shown.tobytes(), expected.tobytes())

    def test_without_a_source_the_live_result_itself_is_weighed(self):
        self.tool.mask_row.set_active(True)
        live = colour_fixture(30, 20)
        shown = run_on_thread(self.panel.live_view(), live)
        expected = mask_before_295(None, live, {}, "red", Recipe())
        self.assertEqual(shown.tobytes(), expected.tobytes())

    def test_snapshot_ignores_later_edits(self):
        """What the worker draws is fixed when the request is made."""
        self.set_up_mask()
        recipe = self.panel.get_recipe()
        live = render_module.render_proxy(self.source, recipe)
        view = self.panel.live_view()
        expected = mask_before_295(
            self.source, live, dict(self.tool._values), "yellow", recipe
        )
        # Edits made after the request (a newer request will follow them).
        self.tool.range_row.set_selected(self.labels.index("Blues"))
        self.panel.tools["levels"].black_row.set_value(60)
        self.panel.set_source_image(colour_fixture(40, 30))
        self.assertEqual(run_on_thread(view, live).tobytes(), expected.tobytes())

    def test_nothing_to_draw_gives_no_view(self):
        self.assertIsNone(self.panel.live_view())

    def test_show_clipping_is_drawn_by_the_view_too(self):
        fixture = Image.new("RGB", (2, 1))
        fixture.putdata([(255, 40, 40), (40, 40, 40)])
        self.panel.tools["levels"].clipping_toggle.set_active(True)
        shown = run_on_thread(self.panel.live_view(), fixture)
        self.assertEqual(
            shown.tobytes(), ops.levels.overlay_clipping(fixture).tobytes()
        )
        self.assertEqual(fixture.getpixel((0, 0)), (255, 40, 40))  # untouched

    def test_decorate_uses_the_worker_drawing_without_drawing_again(self):
        self.set_up_mask()
        live = render_module.render_proxy(self.source, self.panel.get_recipe())
        prepared = Image.new("RGB", live.size, (1, 2, 3))
        recorder = ThreadRecorder(self)
        shown = self.panel.decorate_live_result(live, prepared)
        self.assertIs(shown, prepared)
        self.assertEqual(recorder.calls, [])

    def test_engine_notes_come_from_the_render_not_from_the_mask(self):
        """While the mask is shown, the tools' notes still name the engine the
        render used: its record (#85) is on the live result, never on the
        worker's drawing."""
        self.set_up_mask()
        live = render_module.render_proxy(self.source, self.panel.get_recipe())
        live.info[ops.ENGINES_INFO_KEY] = {"adaptive_contrast": "pil-usm"}
        drawing = Image.new("RGB", live.size, (1, 2, 3))
        tool = self.panel.tools["adaptive_contrast"]
        with mock.patch.object(tool, "set_live_engines") as report:
            self.assertIs(self.panel.decorate_live_result(live, drawing), drawing)
        report.assert_called_once_with({"adaptive_contrast": "pil-usm"})


# --- 3. the real pages ------------------------------------------------------


LEVELS_START = 10


class _PageCase(_DisplayTestCase):
    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.shown = []
        self.texture_threads = []

    def record_textures(self, module):
        real = module.pil_to_texture

        def recording(image):
            self.texture_threads.append(threading.current_thread() is threading.main_thread())
            self.shown.append(image)
            return real(image)

        patch = mock.patch.object(module, "pil_to_texture", side_effect=recording)
        patch.start()
        self.addCleanup(patch.stop)

    def settle(self, live):
        """Pump until no render is pending or running, then a little more."""
        pump_for(0.2)
        self.assertTrue(pump_until(lambda: live._pending is None and live._timer is None))
        pump_for(0.3)

    def turn_on_heal_and_mask(self, panel):
        from studio.ui.tools.selective_color_panel import RANGE_LABELS

        panel.tools["defect_repair"].switch.set_active(True)
        panel.tools["levels"].black_row.set_value(LEVELS_START)
        panel.tools["selective_color"].range_row.set_selected(RANGE_LABELS.index("Greens"))
        panel.tools["selective_color"].mask_row.set_active(True)

    def assert_levels_change_renders_off_the_gtk_thread(self, panel, live, source_fn):
        recorder = ThreadRecorder(self)
        self.settle(live)
        recorder.clear()
        count = len(self.shown)
        panel.tools["levels"].black_row.set_value(LEVELS_START + 25)
        self.assertTrue(pump_until(lambda: len(self.shown) > count), "no live result")
        pump_for(0.3)
        self.assertEqual(recorder.on_gtk_thread(), [])
        self.assertEqual(recorder.on_worker(), {"render", "mask_preview"})
        self.assertTrue(all(self.texture_threads))  # textures stay on GTK
        # And it is the mask as it was built before #295.
        recipe = panel.get_recipe()
        live_image = render_module.render_proxy(source_fn(), recipe)
        expected = mask_before_295(
            panel.tools["selective_color"]._source,
            live_image,
            dict(panel.tools["selective_color"]._values),
            "green",
            recipe,
        )
        self.assertEqual(self.shown[-1].tobytes(), expected.tobytes())


class EditPaneWorkerTests(_PageCase):
    def test_levels_change_with_mask_and_heal_renders_nothing_on_the_gtk_thread(self):
        import studio.ui.edit_page as edit_page_module
        from studio.ui.edit_page import EditPage

        src = self.tmp / "scan.tiff"
        colour_fixture(240, 160).save(src)
        before = src.read_bytes()
        self.record_textures(edit_page_module)
        page = EditPage(presets_dir=self.tmp / "presets")
        self.addCleanup(page._live.cancel)
        page.open_files([str(src)])
        self.assertTrue(
            pump_until(lambda: page._current_doc()["base"] is not None), "never loaded"
        )
        self.turn_on_heal_and_mask(page._panel)
        self.assert_levels_change_renders_off_the_gtk_thread(
            page._panel, page._live, lambda: page._current_doc()["render_base"]
        )
        self.assertEqual(src.read_bytes(), before)


class PreviewWindowWorkerTests(_PageCase):
    def test_levels_change_with_mask_and_heal_renders_nothing_on_the_gtk_thread(self):
        import studio.ui.preview_window as preview_window_module
        import studio.ui.scan_page as scan_module
        from studio.settings import Settings
        from studio.ui.preview_window import PreviewWindow

        probe = mock.patch.object(
            scan_module, "list_scanners", lambda timeout=30: [HEALTHY_SCANNER]
        )
        probe.start()
        self.addCleanup(probe.stop)
        self.record_textures(preview_window_module)
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self.addCleanup(window.destroy)
        self.addCleanup(window._live.cancel)
        preview = colour_fixture(300, 200)
        window._preview_image = preview
        window._canvas.set_preview(None, preview.size, (200.0, 200.0))
        index = window._canvas.add_exposure_px((20, 10, 260, 170))
        window._canvas.set_selected(index)
        exposure = window._selected_exposure()
        self.turn_on_heal_and_mask(window._adjust_panel)
        self.assert_levels_change_renders_off_the_gtk_thread(
            window._adjust_panel,
            window._live,
            lambda: window._selected_crop(exposure),
        )


if __name__ == "__main__":
    unittest.main()
