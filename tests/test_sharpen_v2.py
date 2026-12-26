"""Issue #98 — Sharpening v2: radius, threshold, brightness-only, presets.

The ``sharpen`` op keeps ``VERSION`` 1 and gains three optional params
(``radius``, ``threshold``, ``mode``) whose absence means exactly the v1
behaviour (River, 2026-12-21). The Sharpen tool gets a preset menu, the
two rows and a ``Brightness only`` switch; the Edit pane renders the
whole file at full resolution when it is shown at pixel size or closer
(a grey file as grey, and never over Selective colour's ``Show affected
area`` view), one full-size render at a time, and an undo before one
ends keeps the full-size picture on screen (Luz's PR #307 review).
Preview-window scans carry the radius, threshold and mode
too (River's option A, 2026-12-22): ``tests/test_sharpen_preview_scan.py``.

Acceptance (the issue's "## Tests" boxes):

- Brightness-only mode changes chroma by at most 1 level on a
  coloured-edge fixture -- ``LuminanceChromaTests``.
- v1 recipes render unchanged -- ``V1UnchangedTests`` (with
  ``tests/test_exposure_golden.py``, which this issue leaves untouched).

GUI classes skip without a display. Nothing touches the scanner.

Run from the repo root:

    python3 -m unittest tests.test_sharpen_v2 -v
"""

import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests import gui_harness  # noqa: E402

from PIL import Image, ImageChops, ImageFilter  # noqa: E402

from studio import adjust, ops, recipe as recipes, render  # noqa: E402
from studio.ops import sharpen  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Coloured edges: two colours with a clear brightness step between them,
#: meeting at a slightly softened vertical edge.
EDGE_PAIRS = (
    ((150, 40, 30), (90, 170, 220)),
    ((40, 60, 140), (220, 180, 90)),
    ((30, 110, 50), (200, 120, 180)),
)

#: A light, saturated yellow against blue: strong sharpening pushes the
#: yellow side past 255, and only those clipped pixels change colour.
CLIPPING_PAIR = ((230, 200, 40), (30, 60, 140))

#: Everyday settings: the three presets and today's v1 radius/threshold.
EVERYDAY_SETTINGS = tuple(params for _name, params in sharpen.PRESETS) + (
    {"amount": 1.0, "radius": 2.0, "threshold": 3, "mode": "luminance"},
)

#: Stronger settings, where the overshoot can reach 0 or 255.
STRONG_SETTINGS = (
    {"amount": 3.0, "radius": 2.0, "threshold": 0, "mode": "luminance"},
    {"amount": 2.0, "radius": 5.0, "threshold": 0, "mode": "luminance"},
)


def coloured_edge(left, right, size=(96, 64)):
    width, height = size
    image = Image.new("RGB", size, left)
    image.paste(Image.new("RGB", (width // 2, height), right), (width // 2, 0))
    return image.filter(ImageFilter.GaussianBlur(0.8))


def chroma_change(before, after, skip_clipped=False):
    """Largest change in Cb or Cr (PIL's YCbCr), in levels.

    With ``skip_clipped``, pixels where sharpening pushed a channel to 0
    or 255 (and the input had none there) are left out.
    """
    a = before.convert("YCbCr").tobytes()
    b = after.convert("YCbCr").tobytes()
    rgb_in = before.convert("RGB").tobytes()
    rgb_out = after.convert("RGB").tobytes()
    worst = 0
    for i in range(0, len(a), 3):
        if skip_clipped:
            out_px, in_px = rgb_out[i:i + 3], rgb_in[i:i + 3]
            clipped = any(v in (0, 255) for v in out_px)
            if clipped and out_px != in_px and not any(v in (0, 255) for v in in_px):
                continue
        worst = max(worst, abs(a[i + 1] - b[i + 1]), abs(a[i + 2] - b[i + 2]))
    return worst


def luma_change(before, after):
    """Largest brightness change, in levels (> 0 means it sharpened)."""
    return ImageChops.difference(before.convert("L"), after.convert("L")).getextrema()[1]


def _gtk_ready():
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Gtk
    except Exception:
        return False
    if not Gtk.init_check():
        return False
    try:
        Gtk.Window()
    except RuntimeError:
        return False
    return True


GTK_READY = _gtk_ready()


def pump_until(predicate, timeout=10.0):
    """Pump the GLib main loop (non-blocking) until predicate() is true."""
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


def sharpen_recipe(amount):
    return recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": amount}])


class HeldFullRenders:
    """``studio.render.render`` patched: each call waits until the test releases it.

    It notes the sharpen amount of each render as it starts and the most
    renders that ran at once, and returns a flat picture whose red level
    is ``amount * 50``, so a test can tell which settings are on screen.
    """

    def __init__(self, test_case):
        self._lock = threading.Lock()
        self._gates = []
        self.started = []
        self.running = 0
        self.most_at_once = 0
        patch = mock.patch("studio.render.render", side_effect=self._render)
        patch.start()
        test_case.addCleanup(patch.stop)
        test_case.addCleanup(self.release_all)  # never leave a thread waiting

    def _render(self, image, recipe, upto=None):
        amount = recipe.ops[0]["amount"]
        gate = threading.Event()
        with self._lock:
            self._gates.append(gate)
            self.started.append(amount)
            self.running += 1
            self.most_at_once = max(self.most_at_once, self.running)
        try:
            gate.wait(30)
        finally:
            with self._lock:
                self.running -= 1
        return Image.new("RGB", image.size, (int(amount * 50), 0, 0)), ["sharpen"]

    def release(self, index):
        self._gates[index].set()

    def release_all(self):
        with self._lock:
            gates = list(self._gates)
        for gate in gates:
            gate.set()


# --- acceptance 1 -------------------------------------------------------------


class LuminanceChromaTests(unittest.TestCase):
    """Acceptance 1: brightness-only sharpening keeps chroma within 1 level."""

    def test_brightness_only_changes_chroma_by_at_most_one_level(self):
        """The criterion, on the whole image, at every everyday setting."""
        for left, right in EDGE_PAIRS:
            image = coloured_edge(left, right)
            for params in EVERYDAY_SETTINGS:
                with self.subTest(edge=(left, right), params=params):
                    out = sharpen.apply_pil(image, params)
                    self.assertLessEqual(chroma_change(image, out), 1)
                    self.assertGreater(luma_change(image, out), 0)

    def test_only_clipped_pixels_change_colour_at_strong_settings(self):
        """Stronger settings and a light yellow: the rest stays within 1 level."""
        for left, right in EDGE_PAIRS + (CLIPPING_PAIR,):
            image = coloured_edge(left, right)
            for params in EVERYDAY_SETTINGS + STRONG_SETTINGS:
                with self.subTest(edge=(left, right), params=params):
                    out = sharpen.apply_pil(image, params)
                    self.assertLessEqual(chroma_change(image, out, skip_clipped=True), 1)

    def test_the_fixture_shows_fringes_when_every_channel_is_sharpened(self):
        """The same settings on every channel shift chroma well past 1 level."""
        for left, right in EDGE_PAIRS:
            image = coloured_edge(left, right)
            params = {"amount": 1.5, "radius": 2.0, "threshold": 2, "mode": "rgb"}
            with self.subTest(edge=(left, right)):
                self.assertGreater(chroma_change(image, sharpen.apply_pil(image, params)), 10)

    def test_flat_areas_are_returned_unchanged(self):
        image = Image.new("RGB", (40, 30), (150, 90, 40))
        out = adjust.unsharp_mask_luminance(image, radius=2.0, amount=3.0, threshold=0)
        self.assertEqual(out.tobytes(), image.tobytes())

    def test_brightness_moves_by_the_sharpened_luma(self):
        image = coloured_edge(*EDGE_PAIRS[1])
        usm = ImageFilter.UnsharpMask(radius=2.0, percent=150, threshold=2)
        expected = image.convert("L").filter(usm)
        out = adjust.unsharp_mask_luminance(image, radius=2.0, amount=1.5, threshold=2)
        diff = ImageChops.difference(out.convert("L"), expected).getextrema()[1]
        self.assertLessEqual(diff, 1)

    def test_greyscale_is_sharpened_as_it_is(self):
        grey = coloured_edge(*EDGE_PAIRS[2]).convert("L")
        self.assertEqual(
            adjust.unsharp_mask_luminance(grey, 1.0, 1.0, 3).tobytes(),
            adjust.unsharp_mask(grey, 1.0, 1.0, 3).tobytes(),
        )

    def test_other_modes_come_back_rgb_and_the_input_is_untouched(self):
        image = coloured_edge(*EDGE_PAIRS[0]).convert("RGBA")
        before = image.tobytes()
        out = adjust.unsharp_mask_luminance(image, 2.0, 1.0, 3)
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(image.tobytes(), before)

    def test_bad_parameters_raise_value_error(self):
        image = Image.new("RGB", (8, 8))
        for kwargs in ({"radius": 0}, {"amount": 11}, {"threshold": 256}, {"threshold": 1.5}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    adjust.unsharp_mask_luminance(image, **kwargs)


# --- acceptance 2 -------------------------------------------------------------


class V1UnchangedTests(unittest.TestCase):
    """Acceptance 2: an amount-only (v1) op renders exactly as before."""

    def setUp(self):
        self.image = coloured_edge(*EDGE_PAIRS[0], size=(80, 60))

    @staticmethod
    def v1_reference(image, amount):
        """The v1 render, written out independently of the op code."""
        return image.filter(
            ImageFilter.UnsharpMask(radius=2.0, percent=int(round(amount * 100)), threshold=3)
        )

    def test_amount_only_matches_the_v1_filter_byte_for_byte(self):
        for amount in (0.5, 1.0, 1.5, 4.0, 10.0):
            with self.subTest(amount=amount):
                out = sharpen.apply_pil(self.image, {"amount": amount})
                self.assertEqual(out.tobytes(), self.v1_reference(self.image, amount).tobytes())

    def test_a_v1_recipe_renders_unchanged(self):
        rec = recipes.Recipe.from_dict(
            {
                "schema": recipes.SCHEMA,
                "ops": [{"op": "sharpen", "v": 1, "amount": 1.5}],
            }
        )
        out, steps = render.render(self.image, rec)
        self.assertEqual(steps, ["sharpen"])
        self.assertEqual(out.tobytes(), self.v1_reference(self.image, 1.5).tobytes())

    def test_an_amount_only_op_makes_the_v1_call(self):
        with mock.patch.object(adjust, "unsharp_mask", wraps=adjust.unsharp_mask) as call:
            sharpen.apply_pil(self.image, {"amount": 1.5})
        call.assert_called_once_with(self.image, amount=1.5)

    def test_spelling_out_the_v1_defaults_renders_the_same(self):
        explicit = {"amount": 1.5, "radius": 2.0, "threshold": 3, "mode": "rgb"}
        self.assertEqual(
            sharpen.apply_pil(self.image, explicit).tobytes(),
            sharpen.apply_pil(self.image, {"amount": 1.5}).tobytes(),
        )

    def test_the_version_stays_one(self):
        self.assertEqual(sharpen.VERSION, 1)
        self.assertEqual([p.name for p in sharpen.PARAMS], ["amount"])
        self.assertEqual(sharpen.validate({"amount": 1}), {"amount": 1.0})


# --- the op contract ---------------------------------------------------------


class OpParamTests(unittest.TestCase):
    """The optional params: validation, defaults and their effect."""

    def test_present_params_are_validated_and_kept_absent_ones_stay_absent(self):
        self.assertEqual(
            sharpen.validate({"amount": 2, "radius": 1, "mode": "luminance"}),
            {"amount": 2.0, "radius": 1.0, "mode": "luminance"},
        )
        self.assertEqual(
            sharpen.validate({"amount": 2, "threshold": 7.0}), {"amount": 2.0, "threshold": 7}
        )

    def test_bad_params_raise_value_error(self):
        for bad in (
            {"radius": 0.05},
            {"radius": 101},
            {"radius": True},
            {"threshold": -1},
            {"threshold": 2.5},
            {"mode": "chroma"},
            {"mode": None},
            {"sharpness": 1},
        ):
            with self.subTest(params=bad):
                with self.assertRaises(ValueError):
                    sharpen.validate(bad)
                with self.assertRaises(ValueError):
                    ops.validate_op({"op": "sharpen", "v": 1, **bad})

    def test_detail_fills_the_v1_defaults(self):
        self.assertEqual(
            sharpen.detail({"amount": 1}), {"radius": 2.0, "threshold": 3, "mode": "rgb"}
        )
        self.assertFalse(sharpen.has_detail({"amount": 1, "radius": 2.0}))
        self.assertTrue(sharpen.has_detail({"amount": 1, "mode": "luminance"}))

    def test_identity_at_amount_zero_whatever_the_rest(self):
        self.assertTrue(sharpen.is_identity({"radius": 5, "mode": "luminance"}))
        self.assertFalse(sharpen.is_identity({"amount": 0.1}))

    def test_radius_and_threshold_reach_the_filter(self):
        image = coloured_edge(*EDGE_PAIRS[0])
        with mock.patch.object(adjust, "unsharp_mask", wraps=adjust.unsharp_mask) as call:
            sharpen.apply_pil(image, {"amount": 1.0, "radius": 0.7, "threshold": 9})
        call.assert_called_once_with(image, radius=0.7, amount=1.0, threshold=9)
        with mock.patch.object(
            adjust, "unsharp_mask_luminance", wraps=adjust.unsharp_mask_luminance
        ) as call:
            sharpen.apply_pil(image, {"amount": 1.0, "mode": "luminance"})
        call.assert_called_once_with(image, radius=2.0, amount=1.0, threshold=3)

    def test_wider_radius_and_higher_threshold_change_the_result(self):
        image = coloured_edge(*EDGE_PAIRS[2])
        base = sharpen.apply_pil(image, {"amount": 2.0}).tobytes()
        self.assertNotEqual(sharpen.apply_pil(image, {"amount": 2.0, "radius": 4.0}).tobytes(), base)
        flat = sharpen.apply_pil(image, {"amount": 2.0, "threshold": 255})
        self.assertEqual(flat.tobytes(), image.tobytes())

    def test_the_original_is_never_modified(self):
        image = coloured_edge(*EDGE_PAIRS[2])
        before = image.tobytes()
        for params in EVERYDAY_SETTINGS + STRONG_SETTINGS:
            out = sharpen.apply_pil(image, params)
            self.assertIsNot(out, image)
        self.assertEqual(image.tobytes(), before)

    def test_a_recipe_round_trips_the_new_params(self):
        tmp = Path(tempfile.mkdtemp(prefix="pn-sharpen-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        op = {"op": "sharpen", "v": 1, "amount": 0.8, "radius": 1.0, "mode": "luminance"}
        path = tmp / "r.json"
        recipes.save(recipes.Recipe(ops=[op]), path)
        self.assertEqual(recipes.load(path).ops, [op])


class PresetTests(unittest.TestCase):
    """River's presets (2026-12-21), without Web since 2026-12-22."""

    def test_names_and_values(self):
        """No Web preset until output size (#101): on River's real scans its
        0.5-pixel radius moved edges by only 0.1-0.3 of 255 at full size
        (River, 2026-12-22)."""
        self.assertEqual(
            sharpen.PRESETS,
            (
                ("Scan default", {"amount": 0.8, "radius": 1.0, "threshold": 3, "mode": "luminance"}),
                ("Print", {"amount": 1.5, "radius": 2.0, "threshold": 2, "mode": "luminance"}),
            ),
        )

    def test_every_preset_is_a_valid_op(self):
        for name, params in sharpen.PRESETS:
            with self.subTest(preset=name):
                self.assertEqual(ops.validate_op({"op": "sharpen", "v": 1, **params})["v"], 1)


# --- the Sharpen tool ----------------------------------------------------------


@unittest.skipUnless(GTK_READY, "PyGObject/GTK4 with a display unavailable")
class SharpenToolTests(unittest.TestCase):
    def setUp(self):
        from studio.ui.tools.sharpen_tool import SharpenTool

        self.changes = []
        self.tool = SharpenTool(lambda: self.changes.append(1))

    def test_off_by_default_and_a_new_edit_is_brightness_only(self):
        self.assertIsNone(self.tool.get_op())
        self.assertTrue(self.tool.luminance_switch.get_active())
        self.assertFalse(self.tool.radius_row.get_sensitive())
        self.assertFalse(self.tool.note_label.get_visible())
        self.tool.row.set_value(1.0)
        self.assertEqual(self.changes, [1])
        self.assertEqual(
            self.tool.get_op(), {"op": "sharpen", "v": 1, "amount": 1.0, "mode": "luminance"}
        )
        self.assertTrue(self.tool.radius_row.get_sensitive())
        self.assertTrue(self.tool.note_label.get_visible())

    def test_the_note_follows_an_amount_changed_in_beginner(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        panel = AdjustmentPanel()
        panel.connect("changed", lambda *_: self.changes.append(1))
        tool = panel.tools["sharpen"]

        def by_hand(amount):
            tool.row.set_value(amount)

        def by_recipe(amount):  # an undo, a paste, a preset
            tool.set_params({"amount": amount} if amount else None)

        for change in (by_hand, by_recipe):
            for before, after in ((1.0, 0.0), (0.0, 1.0)):
                with self.subTest(change=change.__name__, before=before, after=after):
                    tool.set_expert(True)
                    change(before)
                    tool.set_expert(False)
                    change(after)
                    self.assertFalse(tool.note_label.get_visible())
                    self.changes.clear()
                    tool.set_expert(True)
                    self.assertEqual(tool.note_label.get_visible(), after > 0)
                    self.assertEqual(self.changes, [])

    def test_a_v1_op_loads_all_channel_and_writes_back_unchanged(self):
        self.tool.set_params({"amount": 1.5})
        self.assertEqual(self.changes, [])
        self.assertFalse(self.tool.luminance_switch.get_active())
        self.assertEqual(self.tool.radius_row.get_value(), 2.0)
        self.assertEqual(self.tool.threshold_row.get_value(), 3)
        self.assertEqual(self.tool.get_op(), {"op": "sharpen", "v": 1, "amount": 1.5})

    def test_choosing_a_preset_sets_every_row_in_one_change(self):
        self.tool.preset_row.set_selected(2)  # Print
        self.assertEqual(self.changes, [1])
        self.assertEqual(self.tool.radius_row.get_value(), 2.0)
        # Print's radius is v1's 2.0, so the op leaves it out (absent = default).
        self.assertEqual(
            self.tool.get_op(),
            {"op": "sharpen", "v": 1, "amount": 1.5, "threshold": 2, "mode": "luminance"},
        )

    def test_editing_a_row_after_a_preset_shows_custom(self):
        self.tool.preset_row.set_selected(1)  # Scan default
        self.tool.threshold_row.set_value(5)
        self.assertEqual(self.tool.preset_row.get_selected(), 0)
        self.tool.threshold_row.set_value(3)
        self.assertEqual(self.tool.preset_row.get_selected(), 1)

    def test_a_loaded_op_selects_its_matching_preset(self):
        self.tool.set_params(dict(sharpen.PRESETS[1][1]))
        self.assertEqual(self.tool.preset_row.get_selected(), 2)
        self.assertEqual(self.changes, [])

    def test_a_wide_radius_from_a_file_survives(self):
        self.tool.set_params({"amount": 1.0, "radius": 20.0, "threshold": 40})
        self.assertEqual(
            self.tool.get_op(),
            {"op": "sharpen", "v": 1, "amount": 1.0, "radius": 20.0, "threshold": 40},
        )

    def test_a_file_radius_is_kept_to_its_own_precision(self):
        self.tool.set_params({"amount": 1.0, "radius": 1.25})
        self.assertEqual(self.tool.get_op()["radius"], 1.25)

    def test_stepping_the_radius_lands_on_round_values(self):
        self.tool.set_params(dict(sharpen.PRESETS[0][1], radius=0.1))
        for _ in range(9):
            self.tool.radius_row.set_value(self.tool.radius_row.get_value() + 0.1)
        self.assertEqual(self.tool.get_op()["radius"], 1.0)
        self.assertEqual(self.tool.preset_row.get_selected(), 1)  # Scan default


@unittest.skipUnless(GTK_READY, "PyGObject/GTK4 with a display unavailable")
class ManualStringsTests(unittest.TestCase):
    """Every new UI string is quoted in docs/USER_MANUAL.md."""

    def test_the_manual_quotes_every_new_string(self):
        from studio.ui import edit_page, preview_window
        from studio.ui.tools.sharpen_tool import PRESET_NAMES, SHARPEN_NOTE, SharpenTool

        manual = " ".join((REPO_ROOT / "docs" / "USER_MANUAL.md").read_text().split())
        tool = SharpenTool(lambda: None)
        strings = [SHARPEN_NOTE, *PRESET_NAMES, edit_page.FULL_RES_RENDERING_TEXT, edit_page.FULL_RES_SHOWN_TEXT,
                   edit_page.FULL_RES_FAILED_TEXT.split("{")[0].strip()]
        # Save Settings to Capture naming the sharpening it keeps (PR #307 review).
        strings.append(preview_window.SAVED_KEPT_PART.format(
            tools=preview_window._sharpen_kept_label(
                {"radius": 5.0, "threshold": 0, "mode": "luminance"}
            )
        ))
        strings.append(preview_window._sharpen_kept_label({"radius": 5.0}))
        for row in (tool.row, tool.preset_row, tool.radius_row, tool.threshold_row,
                    tool.luminance_switch):
            strings.extend(
                text for text in (row.get_title(), row.get_subtitle(), row.get_tooltip_text())
                if text
            )
        for text in strings:
            with self.subTest(text=text):
                self.assertIn(" ".join(text.split()), manual)


# --- the full-resolution view in the Edit pane -----------------------------------


@unittest.skipUnless(GTK_READY, "PyGObject/GTK4 with a display unavailable")
class CanvasZoomListenerTests(unittest.TestCase):
    def setUp(self):
        from studio.ui.preview_canvas import PreviewCanvas

        self.canvas = PreviewCanvas()
        self.canvas.set_preview(None, (2000, 1500), (300, 300))
        self.seen = []
        self.canvas.add_zoom_listener(self.seen.append)

    def test_zoom_is_unknown_until_the_first_fit(self):
        self.assertIsNone(self.canvas.get_zoom())

    def test_every_zoom_change_is_reported(self):
        self.canvas._fit_pending = False
        self.canvas.zoom_out()
        self.canvas.zoom_in()
        self.canvas.zoom_fit()
        self.canvas.zoom_100()
        self.assertEqual(len(self.seen), 4)
        self.assertEqual(self.seen[-1], 1.0)
        self.assertEqual(self.canvas.get_zoom(), 1.0)

    def test_an_unchanged_zoom_is_not_reported(self):
        self.canvas._fit_pending = False
        self.canvas.zoom_100()
        self.assertEqual(self.seen, [])


@unittest.skipUnless(GTK_READY, "PyGObject/GTK4 with a display unavailable")
class FullResolutionViewTests(unittest.TestCase):
    """At pixel size the After view is the whole file rendered at full size."""

    def setUp(self):
        from studio.ui import edit_page
        from studio.ui.live_preview import LivePreviewController

        self.edit_page = edit_page
        self.tmp = Path(tempfile.mkdtemp(prefix="pn-sharpen-edit-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.big = self.tmp / "big.tiff"
        self.small = self.tmp / "small.tiff"
        coloured_edge(*EDGE_PAIRS[0], size=(1600, 1000)).save(self.big)
        coloured_edge(*EDGE_PAIRS[0], size=(800, 600)).save(self.small)
        self.before = {p: p.read_bytes() for p in (self.big, self.small)}
        proxy = mock.patch("studio.render.render_proxy", side_effect=self.fake_proxy)
        proxy.start()
        self.addCleanup(proxy.stop)
        # The page still loads the file and counts its histogram on worker
        # threads: let that land here, never in a later test (#403).
        gui_harness.finish_work_before_cleanup(self)
        self.full_calls = []
        self.full_modes = []
        self.page = edit_page.EditPage(presets_dir=self.tmp / "presets")
        #: The page's own worker-thread render for the full view, and its
        #: own controller (real threads, the page's ``start_worker``).
        self.page_full_render = self.page._full_live._render
        self.page_full_live = self.page._full_live
        sync = {
            "schedule": lambda _ms, fn: fn() or 1,
            "cancel_timer": lambda _timer: None,
            "start_worker": lambda fn: fn(),
            "post_to_main": lambda fn, *args: fn(*args),
            "debounce_ms": 0,
        }
        self.page._live = LivePreviewController(
            self.page._on_live_result, self.page._on_live_error, **sync
        )
        self.page._full_live = LivePreviewController(
            self.page._on_full_result,
            self.page._on_full_error,
            render_fn=self.fake_full,
            **sync,
        )

    def tearDown(self):
        for path, data in self.before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    @staticmethod
    def fake_proxy(image, recipe):
        copy = image.copy()
        copy.thumbnail((render.PROXY_MAX_EDGE, render.PROXY_MAX_EDGE))
        return copy

    def fake_full(self, image, recipe):
        self.full_calls.append((image.size, [op["op"] for op in recipe.ops]))
        self.full_modes.append(image.mode)
        return image.copy()

    def open_at(self, path, zoom_100):
        self.page.open_files([str(path)])
        with Image.open(path) as handle:
            base = handle.convert("RGB")
        self.page._on_load_done(self.page._load_generation, str(path), base, (300, 300), None)
        canvas = self.page._canvas
        canvas._fit_pending = False
        if zoom_100:
            canvas._zoom = 0.5
            canvas.zoom_100()
        else:
            canvas._zoom = 0.5
        self.page.commit_recipe(recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.0}]))
        self.page._request_render()

    def overlay_size(self):
        texture, box = self.page._canvas.get_overlay()
        return (texture.get_width(), texture.get_height()), box

    def test_pixel_size_renders_the_whole_file_at_full_resolution(self):
        self.open_at(self.big, zoom_100=True)
        self.assertEqual(self.full_calls[-1], ((1600, 1000), ["sharpen"]))
        size, box = self.overlay_size()
        self.assertEqual(size, (1600, 1000))
        self.assertEqual(box, (0.0, 0.0, 1600.0, 1000.0))
        self.assertEqual(self.page._full_res_label.get_label(), "Full resolution")
        self.assertTrue(self.page._full_res_label.get_visible())

    def test_the_fitted_view_keeps_the_fast_copy(self):
        self.open_at(self.big, zoom_100=False)
        self.assertEqual(self.full_calls, [])
        size, _box = self.overlay_size()
        self.assertEqual(max(size), render.PROXY_MAX_EDGE)
        self.assertFalse(self.page._full_res_label.get_visible())

    def test_zooming_back_out_puts_the_fast_copy_back(self):
        self.open_at(self.big, zoom_100=True)
        self.page._canvas.zoom_out()
        self.page._on_zoom_changed()
        size, _box = self.overlay_size()
        self.assertEqual(max(size), render.PROXY_MAX_EDGE)
        self.assertFalse(self.page._full_res_label.get_visible())

    def test_returning_to_pixel_size_reuses_the_render(self):
        self.open_at(self.big, zoom_100=True)
        calls = len(self.full_calls)
        self.page._canvas.zoom_out()
        self.page._on_zoom_changed()
        self.page._canvas.zoom_100()
        self.page._on_zoom_changed()
        self.assertEqual(len(self.full_calls), calls)
        self.assertEqual(self.overlay_size()[0], (1600, 1000))

    def test_a_settings_change_renders_again(self):
        self.open_at(self.big, zoom_100=True)
        calls = len(self.full_calls)
        self.page.commit_recipe(recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}]))
        self.page._request_render()
        self.assertEqual(len(self.full_calls), calls + 1)

    def test_a_newly_opened_file_waits_for_its_first_fit(self):
        """Before the canvas has fitted the file, no full render starts."""
        self.page.open_files([str(self.big)])
        with Image.open(self.big) as handle:
            base = handle.convert("RGB")
        self.page._on_load_done(self.page._load_generation, str(self.big), base, (300, 300), None)
        self.assertIsNone(self.page._canvas.get_zoom())
        self.page.commit_recipe(recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.0}]))
        self.page._request_render()
        self.assertEqual(self.full_calls, [])

    def test_switching_files_never_shows_the_previous_files_adjusted_copy(self):
        """Issue #203's rule holds for the copy kept for zooming back out."""
        self.open_at(self.big, zoom_100=False)
        self.open_at(self.small, zoom_100=False)  # its adjusted copy is now kept
        self.page._live.request = lambda image, recipe, view=None: None  # big's render never lands
        self.page._select_path(str(self.big))  # already loaded: shown at once
        self.assertIsNone(self.page._canvas.get_overlay())

    def test_a_file_no_larger_than_the_copy_needs_no_full_render(self):
        self.open_at(self.small, zoom_100=True)
        self.assertEqual(self.full_calls, [])

    def test_a_failed_full_render_is_reported(self):
        self.page._full_live._render = mock.Mock(side_effect=RuntimeError("out of memory"))
        statuses = []
        self.page._set_status = statuses.append
        self.open_at(self.big, zoom_100=True)
        self.assertIn("Full-resolution view failed: out of memory", statuses)
        self.assertFalse(self.page._full_res_label.get_visible())

    def test_show_clipping_is_marked_by_the_worker_not_the_gtk_thread(self):
        """Marking clipped pixels on a full-size render froze the window for
        about 0.3 s at 3200 dpi size (real-scan check, 2026-12-22), so the
        worker marks them; the GTK thread only makes the texture."""
        from studio.ops import levels
        from studio.ui.live_preview import LivePreviewController

        clip = self.tmp / "clip.tiff"
        coloured_edge((255, 255, 255), (20, 30, 40), size=(1600, 1000)).save(clip)
        self.before[clip] = clip.read_bytes()
        thread = {"now": "gtk"}
        posted = []

        def worker(fn):
            thread["now"] = "worker"
            try:
                fn()
            finally:
                thread["now"] = "gtk"

        real_overlay = levels.overlay_clipping
        marked = []

        def overlay_spy(image):
            marked.append((thread["now"], image.size))
            return real_overlay(image)

        real_texture = self.edit_page.pil_to_texture
        textures = []

        def texture_spy(image):
            textures.append(image.copy())
            return real_texture(image)

        self.page._full_live = LivePreviewController(
            self.page._on_full_result,
            self.page._on_full_error,
            render_fn=self.page_full_render,
            schedule=lambda _ms, fn: fn() or 1,
            cancel_timer=lambda _timer: None,
            start_worker=worker,
            post_to_main=lambda fn, *args: posted.append((fn, args)),
            debounce_ms=0,
        )
        with mock.patch.object(levels, "overlay_clipping", side_effect=overlay_spy), \
                mock.patch.object(self.edit_page, "pil_to_texture", side_effect=texture_spy):
            self.open_at(clip, zoom_100=True)
            self.page._panel.tools["levels"].clipping_toggle.set_active(True)
            while posted:
                fn, args = posted.pop(0)
                fn(*args)

        full = (1600, 1000)
        self.assertIn(("worker", full), marked)
        self.assertNotIn(("gtk", full), marked)
        with Image.open(clip) as handle:
            base = handle.convert("RGB")
        rec = recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.0}])
        plain = render.render(base, rec)[0]
        expected = real_overlay(plain)
        self.assertNotEqual(expected.tobytes(), plain.tobytes())  # pixels really are marked
        shown = [image for image in textures if image.size == full]
        self.assertEqual(shown[-1].tobytes(), expected.tobytes())
        self.assertEqual(self.page._full_res_label.get_label(), "Full resolution")

    def test_a_grey_file_renders_grey_at_full_resolution(self):
        """The full view renders a grey file's one grey channel, as the live
        preview and the saved file do (#194/#196), not its RGB display copy."""
        grey = self.tmp / "grey.tiff"
        coloured_edge(*EDGE_PAIRS[0], size=(1600, 1000)).convert("L").save(grey)
        self.before[grey] = grey.read_bytes()
        self.page.open_files([str(grey)])
        with Image.open(grey) as handle:
            single = handle.convert("L")
        self.page._on_load_done(
            self.page._load_generation, str(grey), single.convert("RGB"), (300, 300),
            None, True, single,
        )
        canvas = self.page._canvas
        canvas._fit_pending = False
        canvas._zoom = 0.5
        canvas.zoom_100()
        self.page.commit_recipe(recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.0}]))
        self.page._request_render()
        self.assertEqual(self.full_calls[-1], ((1600, 1000), ["sharpen"]))
        self.assertEqual(self.full_modes[-1], "L")
        # The worker hands the GTK thread an RGB image, ready for the texture.
        out = self.edit_page._render_full(single, recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.0}]))
        self.assertEqual(out.mode, "RGB")
        self.assertEqual(out.size, (1600, 1000))

    def test_the_full_view_steps_aside_for_show_affected_area(self):
        """Selective colour's mask view is never covered by the full render."""
        self.open_at(self.big, zoom_100=True)
        self.assertEqual(self.overlay_size()[0], (1600, 1000))
        calls = len(self.full_calls)
        self.page._panel.tools["selective_color"].mask_row.set_active(True)
        self.assertEqual(len(self.full_calls), calls)  # no full render for the mask
        size, _box = self.overlay_size()
        self.assertEqual(max(size), render.PROXY_MAX_EDGE)
        self.assertFalse(self.page._full_res_label.get_visible())
        self.page.commit_recipe(recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}]))
        self.page._request_render()
        self.assertEqual(len(self.full_calls), calls)  # still aside while it is on
        self.assertEqual(max(self.overlay_size()[0]), render.PROXY_MAX_EDGE)
        # Off again: the full view comes back.
        self.page._panel.tools["selective_color"].mask_row.set_active(False)
        self.assertEqual(len(self.full_calls), calls + 1)
        self.assertEqual(self.overlay_size()[0], (1600, 1000))
        self.assertEqual(self.page._full_res_label.get_label(), "Full resolution")

    def test_the_real_full_render_is_render_render(self):
        image = coloured_edge(*EDGE_PAIRS[0], size=(40, 30))
        rec = recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.0}])
        self.assertEqual(
            self.edit_page._render_full(image, rec).tobytes(),
            render.render(image, rec)[0].tobytes(),
        )

    def test_the_full_render_records_its_engines_for_the_notes(self):
        """The full view records the engines its render ran, as the live
        preview does (#85 review), and its result sets each tool's engine
        note on the GTK thread, with the clipping marks kept intact."""
        image = coloured_edge(*EDGE_PAIRS[0], size=(40, 30))
        rec = recipes.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.0}])
        real_render = render.render

        def recording_render(img, recipe, upto=None):
            ops.record_engine("noise_reduction", "pil-median")
            return real_render(img, recipe, upto)

        with mock.patch("studio.render.render", side_effect=recording_render):
            out = self.edit_page._render_full(image, rec, show_clipping=True)
        self.assertEqual(out.info[ops.ENGINES_INFO_KEY], {"noise_reduction": "pil-median"})
        self.assertNotIn(ops.ENGINES_INFO_KEY, image.info)
        self.assertEqual(
            out.tobytes(), ops.levels.overlay_clipping(real_render(image, rec)[0]).tobytes()
        )
        # No engine ran: nothing is attached.
        self.assertNotIn(ops.ENGINES_INFO_KEY, self.edit_page._render_full(image, rec).info)

        self.open_at(self.big, zoom_100=True)
        from studio.ops import levels

        tool = self.page._panel.tools["noise_reduction"]
        result = Image.new("RGB", (1600, 1000))
        result.info[ops.ENGINES_INFO_KEY] = {"noise_reduction": "pil-median"}
        self.page._full_pending = self.page._full_view_key()
        with mock.patch.object(tool, "set_live_engines") as report, \
                mock.patch.object(levels, "overlay_clipping") as draw:
            self.page._on_full_result(result)
        report.assert_called_once_with({"noise_reduction": "pil-median"})
        draw.assert_not_called()  # nothing is drawn on the GTK thread
        self.assertEqual(self.overlay_size()[0], (1600, 1000))

    def test_quick_changes_at_pixel_size_run_one_full_render_at_a_time(self):
        """Luz's PR #307 review: every change at pixel size started its own
        full-size render while the older, already stale ones kept running;
        five side by side froze the window for 5.9 s. With the page's own
        controller, real worker threads and the real main loop: while one
        render runs the changes wait, only the newest starts when it ends,
        and its render is what ends up on screen."""
        held = HeldFullRenders(self)
        live = self.page._full_live = self.page_full_live
        self.addCleanup(live.cancel)
        real_texture = self.edit_page.pil_to_texture
        textures = []

        def texture_spy(image):
            texture = real_texture(image)
            textures.append((image.copy(), texture))
            return texture

        spy = mock.patch.object(self.edit_page, "pil_to_texture", side_effect=texture_spy)
        spy.start()
        self.addCleanup(spy.stop)
        with mock.patch.object(self.page, "_start_load"):  # no load thread lands later
            self.open_at(self.big, zoom_100=True)
        self.assertTrue(pump_until(lambda: held.started == [1.0]), held.started)
        for amount in (2.0, 3.0, 4.0):  # quick changes, each its own request
            self.page.commit_recipe(sharpen_recipe(amount))
            self.assertTrue(pump_until(lambda: live._timer is None))
        pump_for(0.3)  # time for any render started meanwhile to begin
        self.assertEqual(held.started, [1.0])
        self.assertEqual(
            self.page._full_res_label.get_label(), self.edit_page.FULL_RES_RENDERING_TEXT
        )
        held.release(0)  # its result is stale and dropped; only the newest starts
        self.assertTrue(pump_until(lambda: len(held.started) == 2), held.started)
        held.release(1)
        self.assertTrue(pump_until(self.page._full_view_current))
        pump_for(0.3)
        self.assertEqual(held.started, [1.0, 4.0])
        self.assertEqual(held.most_at_once, 1)
        # The newest settings' full-size render is what is on screen.
        overlay, box = self.page._canvas.get_overlay()
        self.assertEqual(box, (0.0, 0.0, 1600.0, 1000.0))
        shown = [image for image, texture in textures if texture is overlay]
        self.assertEqual(shown[0].size, (1600, 1000))
        self.assertEqual(shown[0].getpixel((0, 0)), (200, 0, 0))  # amount 4.0
        self.assertEqual(
            self.page._full_res_label.get_label(), self.edit_page.FULL_RES_SHOWN_TEXT
        )
        # Nothing is left waiting: the next change starts at once.
        self.page.commit_recipe(sharpen_recipe(5.0))
        self.assertTrue(pump_until(lambda: len(held.started) == 3), held.started)
        held.release(2)
        self.assertTrue(pump_until(self.page._full_view_current))
        self.assertEqual(held.started, [1.0, 4.0, 5.0])
        self.assertEqual(held.most_at_once, 1)

    def test_an_undo_before_the_full_render_ends_keeps_the_full_size_picture(self):
        """Luz's PR #307 review: undoing back to the picture already rendered
        at full size left the newer render running. When it ended it
        replaced the remembered picture, and the next live-preview result
        put the reduced copy on screen under the ``Full resolution`` label.
        Here each render runs only when the test lets it."""
        from studio.ui.live_preview import LivePreviewController

        live_jobs, full_jobs = [], []
        hold = {
            "schedule": lambda _ms, fn: fn() or 1,
            "cancel_timer": lambda _timer: None,
            "post_to_main": lambda fn, *args: fn(*args),
            "debounce_ms": 0,
        }
        self.page._live = LivePreviewController(
            self.page._on_live_result, self.page._on_live_error,
            start_worker=live_jobs.append, **hold,
        )
        self.page._full_live = LivePreviewController(
            self.page._on_full_result, self.page._on_full_error,
            render_fn=self.fake_full, start_worker=full_jobs.append, **hold,
        )

        def finish(jobs):
            while jobs:
                jobs.pop(0)()

        label = self.page._full_res_label
        self.open_at(self.big, zoom_100=True)
        finish(live_jobs)
        finish(full_jobs)
        self.assertEqual(self.overlay_size()[0], (1600, 1000))
        self.page.commit_recipe(sharpen_recipe(2.0))  # a new full render starts...
        finish(live_jobs)  # ...and the change's reduced copy shows meanwhile
        self.assertEqual(max(self.overlay_size()[0]), render.PROXY_MAX_EDGE)
        self.assertEqual(label.get_label(), self.edit_page.FULL_RES_RENDERING_TEXT)
        self.assertEqual(len(full_jobs), 1)
        self.assertTrue(self.page.undo())  # back to the picture already rendered
        self.assertEqual(self.overlay_size()[0], (1600, 1000))
        self.assertEqual(label.get_label(), self.edit_page.FULL_RES_SHOWN_TEXT)
        finish(full_jobs)  # the newer full render ends now...
        finish(live_jobs)  # ...and then the undo's live preview lands
        self.assertEqual(self.overlay_size()[0], (1600, 1000))
        self.assertEqual(label.get_label(), self.edit_page.FULL_RES_SHOWN_TEXT)
        self.assertTrue(self.page._full_view_current())


if __name__ == "__main__":
    unittest.main()
