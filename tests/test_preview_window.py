"""Issue #55 — the SilverFast-style preview window.

Layers, all with the scanner stubbed (a hard project constraint — no
test may ever touch the real V550):

1. ``AdjustmentTests`` — the pure software-adjustment pipeline:
   the FIXED apply order (smart heal -> white balance -> film profile
   -> levels -> grain reduction -> sharpen), each step conditional on
   being set, no adjustments -> no steps and no file, and the
   "originals are never modified" guarantee (inputs byte-identical
   after the pipeline).

2. ``PreviewWindowTests`` — construction headless (title, 1280x800,
   the canvas contained in a Gtk.ScrolledWindow), "+ Add Exposure"
   (36x24 mm box centered in the view, selectable), the exposure
   count label ALWAYS equalling the list length, the ALWAYS-visible
   per-exposure settings group, and the pick pipette / white balance
   flow.

3. ``DetectionTests`` — ``show_preview`` lands the preview and runs
   ``framedetect`` v2 with ``dpi=(xdpi, ydpi)`` and the sensitivity
   scale's value; real detection on a synthetic strip; the honest
   "no exposures" message.

4. ``TestScanTests`` — Test Scan calls ``acquire.scan_frame`` with
   ONLY the selected exposure's mm box + settings, applies that
   exposure's adjustments to the ``_test.tiff`` cache product and
   shows a result window that says "originals are never modified".

5. ``ScanSessionTests`` — "Scan Selected Exposures…" (the issue #46
   flow, moved here in #55): ``{stem}_exposureNN.tiff`` naming,
   ``_capture8`` convention, multi-pass merge, per-exposure
   adjustments to ``*_adjusted.tiff`` (captures untouched), failure
   isolation, honest Stop between items, and completion routing.

6. ``ScanPageQualityTests`` — the Scan page's Preview Quality combo:
   Ultra (800 dpi) sends ``quality="ultra"`` and the preview lands in
   the (created-once) preview window.

7. ``BatchNamingTests`` (headless, pure) — issue #105 named batches:
   ``sanitize_batch_name`` (traversal/separators/unicode/cap/empty),
   the single ``reserve_batch_index`` counter and the shared
   ``<name>_<index:03d>`` base.

8. ``BatchSessionTests`` / ``ScanAndArchiveTests`` — batch folder +
   numbering that continues across runs, auxiliary files sharing the
   index, and Scan & Archive (stubbed scanner AND stubbed converter:
   no test may ever touch the real V550 or an installed tool).

9. ``ScanPageBatchTests`` — the Scan page's batch-name field:
   persistence and single-scan ``<name>_001.tiff`` naming.

10. ``MmBoxToPxTests`` (headless, pure) — issue #107's mm -> px
    mapping helper: the capture-geometry formula and its
    ``ValueError`` contract on bad parameters.

11. ``SplitScanSessionTests`` — issue #107 "Scan once, split into
    exposures": exactly ONE scanner call over the union of the ticked
    exposures' mm boxes, each crop matching its box within 1 px
    (coordinate-marker captures), the kept ``_splitsource`` capture
    never modified, batch AND legacy naming seams (``_capture8`` /
    ``_adjusted`` included), stale per-exposure capture settings,
    multi-pass and multi-sampling hard-ignored, the disabled capture
    controls, honest Stop before/during the capture, and Scan &
    Archive on the crops.

12. ``MultiSampleSessionTests`` — issue #106 multi-sampling ("noise
    reduction by averaging N passes"): one ``scan_frames`` call with
    ``passes=(0,)*N`` per exposure, ``<base>_pN.tiff`` pass files kept
    (batch + legacy seams), ``hdr.average_passes`` merging into the
    session's target, the merge report surfaced per exposure in the
    session info, multi-pass superseded (controls greyed, stale values
    hard-ignored), the ``Off`` path byte-identical to before. Issue
    #336: with a deeper output the deep file is averaged from the
    passes (``hdr.average_passes_deep``), and when that can't run
    (no venv) the session falls back to today's depth conversion.

13. ``LayoutsWiringTests`` — issue #102 saved frame layouts: the
    toolbar's ``Layouts`` controls wired onto ``studio/layouts.py`` —
    ``Save…`` records the exposures' mm boxes, ``Load`` replaces them
    with the clamped frames (per-exposure settings reset), no preview
    refuses honestly, zero exposures saves nothing, rename/delete
    refresh the dropdown, and bad layout files never crash the app.

14. ``RecipeSharingTests`` — issue #75 the copy/paste/presets toolbar
    above the Adjustments panel: copying one exposure's settings and
    pasting them onto another updates only the pasted exposure, and a
    preset changes only the selected exposure (decision E6: no undo
    here — the Edit pane owns undo/redo).

Issue: https://github.com/NRC2021/densilume/issues/55
Issue: https://github.com/NRC2021/densilume/issues/105
Issue: https://github.com/NRC2021/densilume/issues/107
Issue: https://github.com/NRC2021/densilume/issues/102
Issue: https://github.com/NRC2021/densilume/issues/75
Issue: https://github.com/NRC2021/densilume/issues/285

Run from the repo root:

    python3 -m unittest tests.test_preview_window -v
"""

import hashlib
import json
import math
import os
import random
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

from tests import gui_harness  # noqa: E402

# Pure batch-naming helpers (issue #105) are headless-testable: no
# GTK, no display, no scanner — they run in every environment.
from studio.export import (  # noqa: E402
    batch_base_name,
    reserve_batch_index,
    sanitize_batch_name,
)

# The pure mm -> px mapping (issue #107) is headless the same way.
from studio import depth as studio_depth  # noqa: E402
from studio.framedetect import mm_box_to_px  # noqa: E402

# The recipe sidecar API (issue #74) is headless the same way.
from studio import metadata as metadata_module  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402

# Finds controls by role and accessible name (issue #254); GTK loads lazily.
from tests import gui_harness  # noqa: E402
from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Synthetic strip geometry (same construction as the old flow tests).
STRIP_LONG = 600
STRIP_SHORT = 300
FRAME_COUNT = 3
FRAME_SPAN = 150
GAP_SPAN = 50
MARGIN = 25
GAP_COLOUR = (128, 128, 128)
PREVIEW_DPI = 150.0

HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041",
    model="Epson Perfection V550 Photo",
)


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-preview-window-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def wait_until(predicate, timeout=10.0):
    """Pump the main loop (non-blocking) until predicate() is true."""
    import gi

    gi.require_version("GLib", "2.0")
    from gi.repository import GLib

    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


def stub_scanner_probes(test_case):
    """House rule: every test that pumps the main loop stubs the probe.

    Pumping dispatches leftover idle device probes from OTHER tests'
    ScanPages (e.g. tests/test_icc.py's StudioWindow) — they must hit
    a stub here, never the real `scanimage -L`.
    """
    for name, stub in (
        ("list_scanners", lambda timeout=30: [HEALTHY_SCANNER]),
    ):
        probe = mock.patch.object(scan_module, name, stub)
        probe.start()
        test_case.addCleanup(probe.stop)


def stub_folder_case(test_case, ignores_case):
    """Issue #285: stub whether output folders ignore letter case.

    Mounting a real case-insensitive folder needs root, so the tests
    use ``jobs._folder_ignores_case``, the seam the naming code reads.
    """
    from studio import jobs as jobs_module

    patcher = mock.patch.object(
        jobs_module, "_folder_ignores_case", return_value=ignores_case
    )
    patcher.start()
    test_case.addCleanup(patcher.stop)


def write_earlier_scan(path) -> Path:
    """An earlier scan whose bytes no stubbed scan writes (issue #285)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"an earlier scan, never overwritten")
    return path


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Graphene", "1.0")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


if GTK_AVAILABLE:
    import studio.adjust as adjust_module
    import studio.filmprofiles as filmprofiles_module
    import studio.acquire as acquire_module
    import studio.depth as depth_module
    import studio.framedetect as framedetect_module
    import studio.hdr as hdr_module
    import studio.ui.preview_window as preview_window_module
    import studio.ui.scan_page as scan_module
    from studio.acquire import AcquisitionError
    from studio.adapters.base import ConversionResult
    from studio.settings import Settings
    from studio.ui.preview_window import (
        PreviewWindow,
        adjustment_steps,
        apply_exposure_adjustments,
    )
    from studio.ui.scan_page import ScanPage


def build_strip(path) -> Path:
    """Write a deterministic synthetic 3-frame strip preview scan."""
    size = (STRIP_LONG, STRIP_SHORT)
    im = Image.new("RGB", size, GAP_COLOUR)
    rng = random.Random(42)
    for index in range(FRAME_COUNT):
        start = MARGIN + index * (FRAME_SPAN + GAP_SPAN)
        base = (30 + 30 * index, 60 + 20 * index, 90 + 10 * index)
        pixels = [
            tuple(
                max(0, min(255, base[channel] + rng.randrange(64) - 32))
                for channel in range(3)
            )
            for _ in range(FRAME_SPAN * STRIP_SHORT)
        ]
        frame = Image.new("RGB", (FRAME_SPAN, STRIP_SHORT))
        frame.putdata(pixels)
        im.paste(frame, (start, 0))
    im.save(path, format="TIFF")
    return Path(path)


def write_frame_tiff(path) -> Path:
    """A tiny real TIFF (>= 1000 bytes) standing in for one scan."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (40, 30), (100, 120, 140)).save(path, format="TIFF")
    return path


def default_exposure(**overrides):
    """An exposure dict exactly as PreviewCanvas.make_exposure builds it."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "multisample": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
    }
    exposure.update(overrides)
    return exposure


def write_marker_tiff(path, size, dpi=None) -> Path:
    """A synthetic capture whose every pixel encodes its own (x, y).

    RGBA: R/G hold x big-endian 16-bit, B/A hold y likewise. The
    split-crop tests decode a crop's ``(0, 0)`` pixel to prove which
    region of the capture it was actually cut from (issue #107).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = size
    im = Image.new("RGBA", (width, height))
    im.putdata(
        [
            (x >> 8, x & 0xFF, y >> 8, y & 0xFF)
            for y in range(height)
            for x in range(width)
        ]
    )
    extra = {"dpi": dpi} if dpi else {}
    im.save(path, format="TIFF", **extra)
    return path


def read_marker_crop(path):
    """(x0, y0, x1, y1) capture coordinates a marker crop came from.

    The crop's ``(0, 0)`` pixel gives its origin inside the capture
    and its size gives the extent — the ground truth the crop-accuracy
    assertions compare against (issue #107).
    """
    with Image.open(path) as im:
        width, height = im.size
        r, g, b, a = im.getpixel((0, 0))
    x0 = (r << 8) | g
    y0 = (b << 8) | a
    return (x0, y0, x0 + width, y0 + height)


class _DisplayTestCase(unittest.TestCase):
    """Shared display canary for widget-building test classes."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()
        except RuntimeError as exc:
            raise unittest.SkipTest(f"no usable display for GUI wiring tests: {exc}")
        cls.Gtk = Gtk


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class AdjustmentTests(unittest.TestCase):
    """The fixed-order software adjustment pipeline (pure)."""

    def test_adjustment_order_is_fixed(self):
        """smart heal -> wb -> profile -> levels -> grain -> sharpen."""
        calls = []

        def recorder(name):
            def fn(image, *args, **kwargs):
                calls.append((name, args, kwargs))
                return image.copy()

            return fn

        exposure = default_exposure(
            heal=True,
            heal_sensitivity=80,
            wb_gains=(1.1, 1.0, 0.9),
            profile="portra-400",
            levels=(10, 2.0, 240),
            grain=3,
            sharpen=1.5,
        )
        image = Image.new("RGB", (20, 10), (120, 120, 120))
        with mock.patch.object(
            adjust_module, "smart_heal", recorder("smart heal")
        ), mock.patch.object(
            adjust_module, "apply_white_balance", recorder("white balance")
        ), mock.patch.object(
            filmprofiles_module, "apply_profile", recorder("film profile")
        ), mock.patch.object(
            adjust_module, "levels", recorder("levels")
        ), mock.patch.object(
            adjust_module, "reduce_grain", recorder("grain reduction")
        ), mock.patch.object(
            adjust_module, "unsharp_mask", recorder("sharpen")
        ):
            result, steps = apply_exposure_adjustments(image, exposure)

        self.assertEqual(
            steps,
            [
                "smart heal",
                "white balance",
                "film profile",
                "levels",
                "grain reduction",
                "sharpen",
            ],
        )
        self.assertEqual([name for name, _a, _k in calls], steps)
        self.assertIsNot(result, image)
        # Parameters flow through: heal sensitivity and sharpen amount.
        self.assertEqual(calls[0][1], (80,))
        self.assertEqual(calls[-1][2], {"amount": 1.5})

    def test_no_adjustments_returns_the_input_and_no_steps(self):
        exposure = default_exposure()
        image = Image.new("RGB", (20, 10), (120, 120, 120))
        result, steps = apply_exposure_adjustments(image, exposure)
        self.assertEqual(steps, [])
        self.assertIs(result, image)   # nothing ran -> NO _adjusted file
        self.assertEqual(adjustment_steps(exposure), [])

    def test_levels_apply_only_when_non_default(self):
        image = Image.new("RGB", (20, 10), (120, 120, 120))
        identity = default_exposure(levels=(0, 1.0, 255))
        _result, steps = apply_exposure_adjustments(image, identity)
        self.assertEqual(steps, [])

        moved = default_exposure(levels=(0, 0.5, 255))
        _result, steps = apply_exposure_adjustments(image, moved)
        self.assertEqual(steps, ["levels"])
        self.assertEqual(adjustment_steps(moved), ["levels"])

    def test_each_step_is_conditional(self):
        image = Image.new("RGB", (20, 10), (120, 120, 120))
        cases = [
            (default_exposure(heal=True), ["smart heal"]),
            (default_exposure(wb_gains=(1.2, 1.0, 0.8)), ["white balance"]),
            (default_exposure(profile="hp5-plus"), ["film profile"]),
            (default_exposure(grain=3), ["grain reduction"]),
            (default_exposure(sharpen=2.0), ["sharpen"]),
        ]
        for exposure, expected in cases:
            _result, steps = apply_exposure_adjustments(image, exposure)
            self.assertEqual(steps, expected, exposure)

    def test_smart_heal_uses_the_exposure_sensitivity(self):
        seen = []
        original = adjust_module.smart_heal

        def spy(image, sensitivity=50):
            seen.append(sensitivity)
            return original(image, sensitivity)

        exposure = default_exposure(heal=True, heal_sensitivity=75)
        with mock.patch.object(adjust_module, "smart_heal", spy):
            apply_exposure_adjustments(
                Image.new("RGB", (20, 10), (120, 120, 120)), exposure
            )
        self.assertEqual(seen, [75])

    def test_original_image_is_never_modified(self):
        """The real pipeline leaves the input bytes untouched."""
        rng = random.Random(7)
        pixels = [
            (
                rng.randrange(256),
                rng.randrange(256),
                rng.randrange(256),
            )
            for _ in range(40 * 30)
        ]
        image = Image.new("RGB", (40, 30))
        image.putdata(pixels)
        before = image.tobytes()

        exposure = default_exposure(
            heal=True,
            wb_gains=(1.15, 0.95, 0.9),
            profile="portra-400",
            levels=(5, 1.2, 250),
            grain=3,
            sharpen=1.0,
        )
        result, steps = apply_exposure_adjustments(image, exposure)
        self.assertEqual(len(steps), 6)
        self.assertEqual(image.tobytes(), before)
        self.assertIsNot(result, image)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowTests(_DisplayTestCase):
    """Window construction, Add Exposure, count label, settings, pick."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self._windows = []
        self.threads_before = gui_harness.running_threads()

    def tearDown(self):
        # A pick arms the live preview's debounce: its render lands before
        # the windows go, never in a later test (#403).
        gui_harness.finish_work(self, self.threads_before, debounce=True)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self, settings=None):
        if settings is None:
            settings = Settings(path=self.tmp / "settings.json")
        window = PreviewWindow(settings=settings)
        self._windows.append(window)
        return window

    def make_preview(self, window, size=(2000, 1000), dpi=(200.0, 200.0)):
        window._canvas.set_preview(None, size, dpi)
        window._canvas.zoom_fit()

    # -- construction -----------------------------------------------------

    def test_window_constructs_headless_with_the_spec_frame(self):
        from gi.repository import Gtk

        from studio.ui import screen_fit

        # On a large screen (stubbed: the real one may be small) the
        # window opens at its full size (issue #406).
        with mock.patch.object(screen_fit, "screen_size", return_value=(2560, 1440)):
            window = self.make_window()
        self.assertEqual(window.get_title(), "Preview — Lumenosity")
        self.assertEqual(window.get_default_size(), (1280, 800))

        # The canvas lives inside a ScrolledWindow — the preview can
        # never draw outside its container (issue #55 complaint #1).
        self.assertIsNotNone(window._canvas.get_ancestor(Gtk.ScrolledWindow))

        # The settings group is ALWAYS visible (issue #55 complaint #3).
        self.assertTrue(window._settings_group.get_visible())

    def test_settings_group_is_visible_but_insensitive_without_selection(self):
        window = self.make_window()
        self.make_preview(window)
        self.assertIsNone(window._canvas.get_selected_index())
        self.assertTrue(window._settings_group.get_visible())
        self.assertFalse(window._settings_group.get_sensitive())
        self.assertFalse(window._adjust_panel.is_editable())  # issue #73
        self.assertIn(
            "Select an exposure", window._settings_group.get_description()
        )

        window._canvas.add_exposure_px((100, 100, 300, 300))
        self.assertTrue(window._settings_group.get_visible())
        self.assertTrue(window._settings_group.get_sensitive())

    # -- Add Exposure + count label --------------------------------------

    def test_add_exposure_creates_a_selectable_36x24_box(self):
        window = self.make_window()
        self.make_preview(window)  # view centered in the middle of the image

        window._on_add_exposure(None)
        self.assertEqual(len(window._canvas.exposures), 1)
        index = window._canvas.get_selected_index()
        self.assertEqual(index, 0)  # added -> selected
        exposure = window._canvas.exposures[index]
        _left, _top, width, height = exposure["mm"]
        self.assertAlmostEqual(width, 36.0, delta=0.01)
        self.assertAlmostEqual(height, 24.0, delta=0.01)

        # Selectable via the row too.
        window._canvas.set_selected(None)
        window._exposure_rows[0]["row"].activate()
        self.assertEqual(window._canvas.get_selected_index(), 0)

    def test_count_label_always_equals_the_list_length(self):
        """The "2 exposures detected" vs 3 rows bug (issue #55 #8)."""
        window = self.make_window()
        self.make_preview(window)
        self.assertEqual(window._count_label.get_text(), "0 exposures")

        for expected in (1, 2, 3):
            window._on_add_exposure(None)
            count = len(window._canvas.exposures)
            self.assertEqual(count, expected)
            self.assertEqual(
                window._count_label.get_text(),
                f"{expected} exposures" if expected != 1 else "1 exposure",
            )

        window._canvas.remove_exposure(1)
        self.assertEqual(window._count_label.get_text(), "2 exposures")
        window._canvas.remove_exposure(0)
        window._canvas.remove_exposure(0)
        self.assertEqual(window._count_label.get_text(), "0 exposures")

    def test_row_checkboxes_toggle_checked(self):
        window = self.make_window()
        self.make_preview(window)
        window._on_add_exposure(None)
        window._on_add_exposure(None)

        window._exposure_rows[1]["check"].set_active(False)
        self.assertFalse(window._canvas.exposures[1]["checked"])
        window._exposure_rows[1]["check"].set_active(True)
        self.assertTrue(window._canvas.exposures[1]["checked"])

    # -- per-exposure settings -------------------------------------------

    def test_settings_controls_update_the_exposure_dict_immediately(self):
        window = self.make_window()
        self.make_preview(window)
        index = window._canvas.add_exposure_px((100, 100, 300, 300))
        exposure = window._canvas.exposures[index]

        window._brightness_row.set_value(5)
        self.assertEqual(exposure["brightness"], 5)
        window._contrast_row.set_value(-10)
        self.assertEqual(exposure["contrast"], -10)

        window._multi_switch.set_active(True)
        self.assertIsNotNone(exposure["multipass"])
        window._offset_row.set_value(-55)
        self.assertEqual(exposure["multipass"], -55)
        window._multi_switch.set_active(False)
        self.assertIsNone(exposure["multipass"])

        # The six software adjustments now live in the reusable
        # Adjustments panel (issue #73) and reach the exposure dict
        # through its "changed" signal — each control still writes
        # the dict immediately.
        histogram = window._adjust_panel.tools["levels"].histogram
        histogram.set_levels(20, 1.5, 240)        # a marker drag moves
        histogram.on_levels_changed(20, 1.5, 240)  # state, then fires
        self.assertEqual(exposure["levels"], (20, 1.5, 240))

        window._adjust_panel.tools["film_look"].dropdown.set_selected(
            1
        )  # first real profile
        self.assertEqual(exposure["profile"], "portra-400")
        window._adjust_panel.tools["film_look"].dropdown.set_selected(0)  # None
        self.assertIsNone(exposure["profile"])

        window._adjust_panel.tools["sharpen"].row.set_value(2.5)
        self.assertEqual(exposure["sharpen"], 2.5)
        window._adjust_panel.tools["grain"].row.set_value(4)
        self.assertEqual(exposure["grain"], 4)

        window._adjust_panel.tools["defect_repair"].switch.set_active(True)
        self.assertIs(exposure["heal"], True)
        window._adjust_panel.tools["defect_repair"].sensitivity_row.set_value(70)
        self.assertEqual(exposure["heal_sensitivity"], 70)

        # Per-exposure values are runtime state: nothing persisted.
        disk = self.tmp / "settings.json"
        if disk.exists():
            text = disk.read_text()
            self.assertNotIn('"brightness"', text)
            self.assertNotIn('"sharpen"', text)

    def test_histogram_levels_land_in_the_exposure(self):
        window = self.make_window()
        self.make_preview(window)
        index = window._canvas.add_exposure_px((100, 100, 300, 300))
        # The levels markers moved into the Adjustments panel (issue
        # #73); a drag updates the widget's levels, then fires the hook.
        histogram = window._adjust_panel.tools["levels"].histogram
        histogram.set_levels(10, 2.0, 200)
        histogram.on_levels_changed(10, 2.0, 200)
        self.assertEqual(window._canvas.exposures[index]["levels"], (10, 2.0, 200))

    def test_multiexposure_defaults_seed_new_exposures(self):
        settings = Settings(path=self.tmp / "settings.json")
        settings.set("multiexposure_enabled", True)
        settings.set("multiexposure_offset", -55)
        window = self.make_window(settings=settings)
        self.make_preview(window)

        window._on_add_exposure(None)
        self.assertEqual(window._canvas.exposures[0]["multipass"], -55)
        self.assertEqual(int(window._offset_row.get_value()), -55)

        settings.set("multiexposure_enabled", False)
        second = self.make_window(settings=Settings(path=self.tmp / "settings.json"))
        self.make_preview(second)
        second._on_add_exposure(None)
        self.assertIsNone(second._canvas.exposures[0]["multipass"])
        self.assertEqual(second._offset_default, -55)

    # -- pick tool / white balance ---------------------------------------

    def install_preview_image(self, window, colour=(200, 100, 50)):
        """A tiny in-memory preview: 1 px == 1 mm for easy assertions."""
        window._preview_image = Image.new("RGB", (100, 80), colour)
        window._canvas.set_preview(None, (100, 80), (25.4, 25.4))

    def test_pick_reports_rgb_and_mm_and_sets_wb_on_the_selection(self):
        window = self.make_window()
        self.install_preview_image(window)
        index = window._canvas.add_exposure_px((0, 0, 50, 50))

        window._on_pick(10.0, 20.0)
        self.assertEqual(
            window._readout_label.get_text(),
            "RGB(200, 100, 50) at (10.0 mm, 20.0 mm)",
        )
        self.assertTrue(window._use_wb_button.get_sensitive())

        window._on_use_wb(None)
        gains = window._canvas.exposures[index]["wb_gains"]
        self.assertIsNotNone(gains)
        luma = 0.299 * 200 + 0.587 * 100 + 0.114 * 50
        for gain, sample in zip(gains, (200, 100, 50)):
            self.assertAlmostEqual(gain, luma / sample, places=3)
        self.assertIn(
            "R", window._adjust_panel.tools["neutral"].row.get_subtitle()
        )

    def test_pick_without_selection_sets_the_window_default(self):
        window = self.make_window()
        self.install_preview_image(window)

        window._on_pick(10.0, 20.0)
        window._on_use_wb(None)
        self.assertIsNotNone(window._default_wb_gains)

        # The default seeds NEW exposures.
        window._on_add_exposure(None)
        self.assertEqual(
            window._canvas.exposures[0]["wb_gains"], window._default_wb_gains
        )

    def test_wb_reset_clears_the_gains(self):
        window = self.make_window()
        self.install_preview_image(window)
        index = window._canvas.add_exposure_px((0, 0, 50, 50))
        window._on_pick(10.0, 20.0)
        window._on_use_wb(None)
        self.assertIsNotNone(window._canvas.exposures[index]["wb_gains"])

        window._adjust_panel.tools["neutral"].reset_button.emit("clicked")
        self.assertIsNone(window._canvas.exposures[index]["wb_gains"])

    def test_pick_outside_the_preview_is_honest(self):
        window = self.make_window()
        self.install_preview_image(window)
        window._on_pick(500.0, 500.0)
        self.assertIsNone(window._picked)
        self.assertFalse(window._use_wb_button.get_sensitive())
        self.assertIn("No preview pixel", window._status_label.get_text())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class RecipeSharingTests(_DisplayTestCase):
    """The RecipeToolbar above the Adjustments panel (issue #75).

    Copy one exposure's settings, paste them onto another; apply a
    preset to the selected exposure only. The clipboard is the
    app-wide one (shared with the Edit pane) and is cleared around
    every test; presets live in a temp directory, never ~/.config.
    """

    def setUp(self):
        self.tmp = make_scratch_dir()
        self._windows = []
        from studio.recipe_edit import CLIPBOARD

        CLIPBOARD.clear()
        self._clipboard = CLIPBOARD

    def tearDown(self):
        self._clipboard.clear()
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            presets_dir=self.tmp / "presets",
        )
        self._windows.append(window)
        window._canvas.set_preview(None, (2000, 1000), (200.0, 200.0))
        window._canvas.zoom_fit()
        return window

    def _set_levels(self, window, index, levels):
        """Select exposure ``index`` and drag its levels there."""
        window._canvas.set_selected(index)
        histogram = window._adjust_panel.tools["levels"].histogram
        histogram.set_levels(*levels)        # a marker drag moves
        histogram.on_levels_changed(*levels)  # state, then fires

    def test_copy_paste_moves_settings_between_exposures(self):
        """Copy exposure 1, select exposure 2, paste: 2 has 1's ops."""
        window = self.make_window()
        window._on_add_exposure(None)
        window._on_add_exposure(None)
        self._set_levels(window, 0, (20, 1.5, 240))
        self.assertEqual(window._canvas.exposures[0]["levels"], (20, 1.5, 240))
        self.assertEqual(window._canvas.exposures[1]["levels"], (0, 1.0, 255))

        self.assertEqual(window._recipe_toolbar.copy_all(), 1)
        window._canvas.set_selected(1)
        self.assertTrue(window._recipe_toolbar.paste())

        # Exposure 2 now has exposure 1's ops; exposure 1 is untouched.
        self.assertEqual(window._canvas.exposures[1]["levels"], (20, 1.5, 240))
        self.assertEqual(window._canvas.exposures[0]["levels"], (20, 1.5, 240))
        pasted = recipe_module.exposure_to_recipe(window._canvas.exposures[1])
        self.assertEqual([op["op"] for op in pasted.ops], ["levels"])

    def test_preset_changes_only_the_selected_exposure(self):
        """A preset merges into the selected exposure, not the others."""
        from studio import presets

        presets_dir = self.tmp / "presets"
        presets.save_preset(
            presets_dir,
            "Grainy",
            [{"op": "grain", "v": 1, "strength": 3}],
        )
        window = self.make_window()
        window._on_add_exposure(None)
        window._on_add_exposure(None)
        self._set_levels(window, 0, (20, 1.5, 240))
        self._set_levels(window, 1, (10, 1.0, 200))

        window._canvas.set_selected(1)
        self.assertTrue(window._recipe_toolbar.apply_preset("Grainy"))

        selected = window._canvas.exposures[1]
        self.assertEqual(selected["grain"], 3)
        self.assertEqual(selected["levels"], (10, 1.0, 200))  # merge, not replace
        other = window._canvas.exposures[0]
        self.assertEqual(other["grain"], 0)
        self.assertEqual(other["levels"], (20, 1.5, 240))

    def test_toolbar_is_insensitive_without_a_selection(self):
        """With no exposure selected the toolbar is greyed out."""
        window = self.make_window()
        self.assertFalse(window._recipe_toolbar.get_sensitive())
        window._on_add_exposure(None)
        self.assertTrue(window._recipe_toolbar.get_sensitive())
        window._canvas.set_selected(None)
        self.assertFalse(window._recipe_toolbar.get_sensitive())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class DetectionTests(_DisplayTestCase):
    """show_preview + framedetect v2 wiring (dpi + sensitivity)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.strip = build_strip(self.tmp / "strip.tiff")
        self._windows = []
        stub_scanner_probes(self)  # this class pumps the main loop

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json")
        )
        self._windows.append(window)
        return window

    def make_result(self, image=None, dpi=(PREVIEW_DPI, PREVIEW_DPI)):
        image = Path(image or self.strip)
        with Image.open(image) as im:
            width, height = im.size
        return {
            "output_path": str(image),
            "width": width,
            "height": height,
            "dpi": dpi,
            "requested_mm": (0.0, 0.0, 215.9, 297.18),
        }

    def test_show_preview_detects_the_strip_and_counts_the_rows(self):
        window = self.make_window()
        window.show_preview(self.make_result())

        exposures = window._canvas.exposures
        self.assertEqual(len(exposures), 3)
        self.assertEqual(window._canvas.get_dpi(), (PREVIEW_DPI, PREVIEW_DPI))
        self.assertEqual(
            window._canvas.get_preview_px_size(), (STRIP_LONG, STRIP_SHORT)
        )
        self.assertIn("3 exposures detected", window._status_label.get_text())
        self.assertEqual(window._count_label.get_text(), "3 exposures")

    def test_detection_receives_dpi_and_the_sensitivity_scale(self):
        calls = []

        def fake_detect(image_path, options=None):
            calls.append((str(image_path), dict(options or {})))
            return {
                "frames": [{"x0": 0, "y0": 0, "x1": 50, "y1": 50}],
                "axis": "vertical",
                "width": 600,
                "height": 300,
                "count": 1,
                "error": None,
                "note": None,
                "strips": 1,
            }

        window = self.make_window()
        with mock.patch.object(
            framedetect_module, "detect_frames", fake_detect
        ):
            window.show_preview(self.make_result(dpi=(299.3, 319.9)))
            self.assertEqual(len(calls), 1)
            self.assertEqual(
                calls[0][1], {"dpi": (299.3, 319.9), "sensitivity": 50}
            )

            # The Sensitivity scale (0..100, default 50) feeds the
            # next detection run when the button is pressed.
            window._sensitivity_scale.set_value(80)
            window._on_detect_frames(None)
            self.assertEqual(calls[1][1]["sensitivity"], 80)
            self.assertEqual(
                window._sensitivity_button.get_label(), "Sensitivity: 80"
            )

        # Both runs replaced the list; the count label always matches.
        self.assertEqual(len(window._canvas.exposures), 1)
        self.assertEqual(window._count_label.get_text(), "1 exposure")

    def test_detection_failure_and_no_frames_is_honest(self):
        window = self.make_window()
        flat = self.tmp / "flat.tiff"
        Image.new("RGB", (STRIP_LONG, STRIP_SHORT), (100, 100, 100)).save(
            flat, format="TIFF"
        )
        window.show_preview(self.make_result(image=flat))
        self.assertEqual(window._canvas.exposures, [])
        status = window._status_label.get_text()
        self.assertIn("No exposures detected", status)
        self.assertIn("draw boxes by hand", status)

    def test_detect_without_a_preview_is_honest(self):
        window = self.make_window()
        window._on_detect_frames(None)
        self.assertIn(
            "No preview yet", window._status_label.get_text()
        )

    def test_bad_preview_result_is_honest(self):
        window = self.make_window()
        window.show_preview({"width": 0, "height": 0, "dpi": (1.0, 1.0)})
        [banner] = harness.banner_texts(window)
        self.assertIn("no usable image", banner)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class TestScanTests(_DisplayTestCase):
    """Test Scan: one exposure's box at its settings + adjustments."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self._windows = []
        stub_scanner_probes(self)  # this class pumps the main loop

        for name, path in (
            ("TEST_SCAN_CAPTURE", self.tmp / "test_scan_capture.tiff"),
            ("TEST_SCAN_RESULT", self.tmp / "scan_test.tiff"),
        ):
            patcher = mock.patch.object(preview_window_module, name, path)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.threads_before = gui_harness.running_threads()

    def tearDown(self):
        # The test scan and the live preview's debounced render land
        # before the windows go, never in a later test (#403).
        gui_harness.finish_work(self, self.threads_before, debounce=True)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_scan_stub(self, fail=False):
        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append(
                {
                    "path": str(output_path),
                    "area_mm": tuple(area_mm),
                    "brightness": brightness,
                    "contrast": contrast,
                    "resolution": resolution,
                    "source": source,
                    "film_type": film_type,
                }
            )
            if fail:
                raise AcquisitionError("test scan exploded (stubbed)")
            write_frame_tiff(output_path)
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "clamped": False,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_window(self, exposure=None):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json")
        )
        self._windows.append(window)
        window.set_scan_config(
            {
                "resolution": 800,
                "source": "Transparency Unit",
                "film_type": "Negative Film",
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        window._preview_image = Image.new("RGB", (500, 300), (120, 110, 100))
        window._canvas.set_preview(None, (500, 300), (200.0, 200.0))
        window._canvas.zoom_fit()
        window._on_add_exposure(None)
        if exposure:
            window._canvas.exposures[0].update(exposure)
        return window

    def run_test_scan(self, window):
        window._test_scan_button.emit("clicked")
        self.assertTrue(window._test_running)
        ok = wait_until(lambda: not window._test_running)
        self.assertTrue(ok, "the stubbed test scan never completed")

    def test_test_scan_scans_only_the_exposure_box_with_its_settings(self):
        self.install_scan_stub()
        window = self.make_window(
            exposure={"brightness": 5, "contrast": -3, "levels": (10, 1.5, 250)}
        )
        self.run_test_scan(window)

        self.assertEqual(len(self.scan_calls), 1)
        call = self.scan_calls[0]
        # Only the exposure's mm box, with its own brightness/contrast
        # and the Scan page's resolution/source/film type.
        self.assertAlmostEqual(call["area_mm"][2], 36.0, delta=0.01)
        self.assertAlmostEqual(call["area_mm"][3], 24.0, delta=0.01)
        self.assertEqual(call["brightness"], 5)
        self.assertEqual(call["contrast"], -3)
        self.assertEqual(call["resolution"], 800)
        self.assertEqual(call["source"], "Transparency Unit")
        self.assertEqual(call["film_type"], "Negative Film")

        # Adjustments applied to the _test.tiff product in the cache.
        self.assertTrue(Path(str(preview_window_module.TEST_SCAN_RESULT)).is_file())
        self.assertIsNotNone(window._test_window)  # result window shown
        self.assertIn("originals are never modified", window._test_window.get_content().get_last_child().get_text().lower())

    def test_test_scan_without_adjustments_shows_the_capture(self):
        self.install_scan_stub()
        window = self.make_window()
        self.run_test_scan(window)

        self.assertFalse(
            Path(str(preview_window_module.TEST_SCAN_RESULT)).exists()
        )
        self.assertTrue(
            Path(str(preview_window_module.TEST_SCAN_CAPTURE)).is_file()
        )

    def test_test_scan_failure_is_honest_and_recovers(self):
        self.install_scan_stub(fail=True)
        window = self.make_window()
        window._test_scan_button.emit("clicked")
        self.assertTrue(wait_until(lambda: harness.banner_texts(window)))
        [banner] = harness.banner_texts(window)
        self.assertIn("Test scan failed", banner)
        self.assertIn("stubbed", banner)
        self.assertTrue(banner.endswith(preview_window_module.SCAN_FAILED_NEXT_STEP))
        self.assertTrue(window._test_scan_button.get_sensitive())
        self.assertFalse(window._test_running)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanSessionTests(_DisplayTestCase):
    """Scan Selected Exposures… (issue #46 flow, moved here in #55)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.merge_calls = []
        self.convert_calls = []
        self.routed = []
        self._windows = []
        stub_scanner_probes(self)  # this class pumps the main loop

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- stubs ------------------------------------------------------------

    def install_scan_stub(self, window=None, stop_after_call=None, fail_on_call=None):
        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append(
                {
                    "path": str(output_path),
                    "area_mm": tuple(area_mm),
                    "brightness": brightness,
                    "contrast": contrast,
                    "resolution": resolution,
                    "source": source,
                    "film_type": film_type,
                }
            )
            if fail_on_call is not None and len(self.scan_calls) == fail_on_call:
                raise AcquisitionError("scan exploded (stubbed)")
            write_frame_tiff(output_path)
            self.scan_calls[-1]["md5"] = hashlib.md5(
                Path(output_path).read_bytes()
            ).hexdigest()
            if (
                stop_after_call is not None
                and len(self.scan_calls) == stop_after_call
                and window is not None
            ):
                window._stop_requested = True  # the user pressed Stop
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "clamped": False,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_merge_stub(self):
        def fake_merge_passes(input_paths, output_path):
            self.merge_calls.append((list(input_paths), str(output_path)))
            shutil.copyfile(input_paths[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "report": {"rms_between_passes": 0.0},
            }

        patcher = mock.patch.object(hdr_module, "merge_passes", fake_merge_passes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_convert_stub(self):
        def fake_convert_depth(input_path, output_path, depth_id):
            self.convert_calls.append((str(input_path), str(output_path), depth_id))
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth_id,
                "backend": "stub",
                "bits_per_sample": 16,
                "output_path": str(output_path),
                "input_unchanged": True,
            }

        patcher = mock.patch.object(
            depth_module, "convert_depth", fake_convert_depth
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers ----------------------------------------------------------

    def make_window(self, output_name="roll.tiff", dpi=(200.0, 300.0)):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            on_scan_completed=self.routed.append,
        )
        self._windows.append(window)
        window.set_scan_config(
            {
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / output_name),
            }
        )
        window._canvas.set_preview(None, (600, 300), dpi)
        return window

    def add_exposure(self, window, px, **values):
        index = window._canvas.add_exposure_px(px)
        window._canvas.exposures[index].update(values)
        return index

    def run_session(self, window):
        window._scan_exposures_button.emit("clicked")
        self.assertTrue(window._session_running)
        ok = wait_until(lambda: not window._session_running)
        self.assertTrue(ok, "the stubbed exposure session never completed")

    # -- the tests --------------------------------------------------------

    def test_two_exposures_scan_with_their_own_settings_and_paths(self):
        self.install_scan_stub()
        self.install_merge_stub()
        self.install_convert_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100), brightness=5, contrast=10)
        self.add_exposure(window, (0, 150, 100, 250), brightness=-20, contrast=0)

        self.run_session(window)

        self.assertEqual(len(self.scan_calls), 2)
        first, second = self.scan_calls
        self.assertEqual(first["brightness"], 5)
        self.assertEqual(first["contrast"], 10)
        self.assertEqual(second["brightness"], -20)
        self.assertEqual(second["contrast"], 0)

        out = self.tmp
        self.assertEqual(first["path"], str(out / "roll_exposure01.tiff"))
        self.assertEqual(second["path"], str(out / "roll_exposure02.tiff"))
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertTrue((out / "roll_exposure02.tiff").is_file())

        # Per-axis mm reached the stub: 100 px at 200x300 dpi.
        self.assertAlmostEqual(first["area_mm"][2], 12.7)
        self.assertAlmostEqual(first["area_mm"][3], 100 * 25.4 / 300.0)

        # Depth 8, single pass: no merge, no conversion, no adjustments.
        self.assertEqual(self.merge_calls, [])
        self.assertEqual(self.convert_calls, [])
        self.assertFalse((out / "roll_exposure01_adjusted.tiff").exists())

        # Completion callback routes the outputs (Convert/Queue).
        self.assertEqual(
            self.routed,
            [[str(out / "roll_exposure01.tiff"), str(out / "roll_exposure02.tiff")]],
        )

        status = window._status_label.get_text()
        self.assertIn("2 exposures scanned to", status)
        self.assertIn("brightness +5, contrast +10", status)

    def test_adjustments_write_adjusted_files_and_captures_stay_untouched(self):
        self.install_scan_stub()
        window = self.make_window()
        self.add_exposure(
            window,
            (0, 0, 100, 100),
            levels=(10, 1.5, 250),
            heal=True,
            grain=3,
        )
        self.add_exposure(window, (0, 150, 100, 250))

        self.run_session(window)

        out = self.tmp
        capture1 = out / "roll_exposure01.tiff"
        adjusted1 = out / "roll_exposure01_adjusted.tiff"
        capture2 = out / "roll_exposure02.tiff"

        # Exposure 1's adjustments went to a NEW file; the capture is
        # byte-identical to what the scanner wrote (originals sacred).
        self.assertTrue(adjusted1.is_file())
        self.assertEqual(
            hashlib.md5(capture1.read_bytes()).hexdigest(),
            self.scan_calls[0]["md5"],
        )
        # Exposure 2 sets nothing -> NO adjusted file.
        self.assertTrue(capture2.is_file())
        self.assertFalse((out / "roll_exposure02_adjusted.tiff").exists())

        # The adjusted product is what gets routed.
        self.assertEqual(self.routed, [[str(adjusted1), str(capture2)]])

        status = window._status_label.get_text()
        self.assertIn("adjustments: smart heal, levels, grain reduction", status)

    def test_adjusted_file_feeds_the_depth_conversion(self):
        self.install_scan_stub()
        self.install_convert_stub()
        window = self.make_window()
        window.set_scan_config({"depth_id": "16-gray"})
        self.add_exposure(window, (0, 0, 100, 100), levels=(0, 0.5, 255))

        self.run_session(window)

        out = self.tmp
        capture = out / "roll_exposure01_capture8.tiff"
        adjusted = out / "roll_exposure01_adjusted.tiff"
        final = out / "roll_exposure01.tiff"

        self.assertTrue(capture.is_file())
        self.assertTrue(adjusted.is_file())
        self.assertEqual(
            self.convert_calls, [(str(adjusted), str(final), "16-gray")]
        )
        self.assertEqual(self.routed, [[str(final)]])

    def test_multipass_scans_two_passes_and_merges(self):
        self.install_scan_stub()
        self.install_merge_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100), brightness=5, contrast=10)
        self.add_exposure(window, (0, 150, 100, 250))
        window._canvas.exposures[0]["multipass"] = -40
        window._canvas.exposures[1]["checked"] = False

        self.run_session(window)

        self.assertEqual(len(self.scan_calls), 2)
        first, second = self.scan_calls
        self.assertEqual(first["brightness"], 5)
        self.assertEqual(second["brightness"], -35)  # 5 + (-40)
        self.assertEqual(first["path"], str(self.tmp / "roll_exposure01_p1.tiff"))
        self.assertEqual(second["path"], str(self.tmp / "roll_exposure01_p2.tiff"))

        stem = self.tmp / "roll_exposure01"
        self.assertEqual(
            self.merge_calls,
            [
                (
                    [f"{stem}_p1.tiff", f"{stem}_p2.tiff"],
                    f"{stem}.tiff",
                )
            ],
        )
        for path in (f"{stem}_p1.tiff", f"{stem}_p2.tiff", f"{stem}.tiff"):
            self.assertTrue(Path(path).is_file(), f"{path} must stay on disk")
        self.assertEqual(self.convert_calls, [])  # depth 8
        self.assertIn("auto-aligned and merged", window._status_label.get_text())

    def test_multipass_plus_depth_uses_capture8_convention(self):
        self.install_scan_stub()
        self.install_merge_stub()
        self.install_convert_stub()
        window = self.make_window()
        window.set_scan_config({"depth_id": "16-gray"})
        self.add_exposure(window, (0, 0, 100, 100))
        window._canvas.exposures[0]["multipass"] = -40

        self.run_session(window)

        stem = self.tmp / "roll_exposure01"
        self.assertEqual(
            self.merge_calls,
            [([f"{stem}_p1.tiff", f"{stem}_p2.tiff"], f"{stem}_capture8.tiff")],
        )
        self.assertEqual(
            self.convert_calls,
            [(f"{stem}_capture8.tiff", f"{stem}.tiff", "16-gray")],
        )
        for suffix in ("_p1.tiff", "_p2.tiff", "_capture8.tiff", ".tiff"):
            self.assertTrue(Path(f"{stem}{suffix}").is_file())
        self.assertIn("capture8", window._status_label.get_text())

    def test_scan_settings_reach_the_stub_and_mm_clamps_by_source(self):
        self.install_scan_stub()
        window = self.make_window(dpi=(200.0, 300.0))
        window.set_scan_config(
            {
                "resolution": 800,
                "source": "Transparency Unit",
                "film_type": "Negative Film",
            }
        )
        # The whole 600px-wide preview maps to 76.2 mm — wider than
        # the TPU's 68.58 mm, so the scan area must clamp.
        self.add_exposure(window, (0, 0, 600, 300))

        self.run_session(window)

        call = self.scan_calls[0]
        self.assertEqual(call["resolution"], 800)
        self.assertEqual(call["source"], "Transparency Unit")
        self.assertEqual(call["film_type"], "Negative Film")
        self.assertAlmostEqual(call["area_mm"][2], 68.58)  # TPU_MAX_X_MM

    def test_failure_is_isolated_and_later_exposures_continue(self):
        self.install_scan_stub(fail_on_call=2)
        window = self.make_window()
        for top in (0, 100, 200):
            self.add_exposure(window, (0, top, 100, top + 80))

        self.run_session(window)

        self.assertEqual(len(self.scan_calls), 3)
        out = self.tmp
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertFalse((out / "roll_exposure02.tiff").exists())
        self.assertTrue((out / "roll_exposure03.tiff").is_file())

        self.assertEqual(
            self.routed,
            [[str(out / "roll_exposure01.tiff"), str(out / "roll_exposure03.tiff")]],
        )
        status = window._status_label.get_text()
        self.assertIn("1 of 3 exposure(s) failed", status)
        self.assertIn("exposure 2", status)
        self.assertIn("scan exploded (stubbed)", status)
        [banner] = harness.banner_texts(window)
        self.assertTrue(banner.startswith("1 of 3 exposure(s) failed — exposure 2: "))
        self.assertTrue(banner.endswith(preview_window_module.SCAN_FAILED_NEXT_STEP))

    def test_stop_flag_prevents_later_exposures(self):
        window = self.make_window()
        self.install_scan_stub(window=window, stop_after_call=1)
        for top in (0, 100, 200):
            self.add_exposure(window, (0, top, 100, top + 80))

        self.run_session(window)

        self.assertEqual(len(self.scan_calls), 1)
        out = self.tmp
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertFalse((out / "roll_exposure02.tiff").exists())

        self.assertEqual(
            self.routed, [[str(out / "roll_exposure01.tiff")]]
        )
        status = window._status_label.get_text()
        self.assertIn("stopped early", status)
        self.assertFalse(window._stop_button.get_sensitive())
        self.assertTrue(window._scan_exposures_button.get_sensitive())

    def test_stop_during_pass_one_finishes_the_exposure_then_stops(self):
        """Issue #313: a multi-pass exposure in progress finishes.

        Stop pressed during its first pass: the second pass still scans
        and the passes merge, then the session stops before the next
        exposure.
        """
        window = self.make_window()
        self.install_scan_stub(window=window, stop_after_call=1)
        self.install_merge_stub()
        self.add_exposure(window, (0, 0, 100, 100), multipass=-40)
        self.add_exposure(window, (0, 150, 100, 250))

        self.run_session(window)

        out = self.tmp
        self.assertEqual(len(self.scan_calls), 2)
        self.assertEqual(
            self.merge_calls,
            [
                (
                    [
                        str(out / "roll_exposure01_p1.tiff"),
                        str(out / "roll_exposure01_p2.tiff"),
                    ],
                    str(out / "roll_exposure01.tiff"),
                )
            ],
        )
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertEqual(list(out.glob("roll_exposure02*")), [])
        self.assertIn("stopped early", window._status_label.get_text())

    def test_scan_with_no_selection_is_an_honest_noop(self):
        self.install_scan_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100))
        window._canvas.exposures[0]["checked"] = False

        window._scan_exposures_button.emit("clicked")

        self.assertEqual(self.scan_calls, [])
        self.assertFalse(window._session_running)
        self.assertIn("No exposures selected", window._status_label.get_text())

    def test_stop_button_and_escape_request_stop(self):
        window = self.make_window()
        window._session_running = True
        window.request_stop()
        self.assertTrue(window._stop_requested)
        self.assertIn("Stopping", window._status_label.get_text())

        from gi.repository import Gdk

        window._stop_requested = False
        window._session_running = False
        self.assertFalse(window._on_key_pressed(None, Gdk.KEY_Escape, 0, 0))
        self.assertFalse(window._stop_requested)

        window._session_running = True
        self.assertTrue(window._on_key_pressed(None, Gdk.KEY_Escape, 0, 0))
        self.assertTrue(window._stop_requested)

    def test_progress_narration_names_each_exposure(self):
        observed = []
        holder = {}

        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append({"path": str(output_path)})
            window = holder["window"]
            expected = f"Scanning exposure {len(self.scan_calls)} of 2…"
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                text = window._status_label.get_text()
                if expected in text:
                    break
                time.sleep(0.005)
            observed.append(window._status_label.get_text())
            write_frame_tiff(output_path)
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "file_size": Path(output_path).stat().st_size,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        window = self.make_window()
        holder["window"] = window
        self.add_exposure(window, (0, 0, 100, 100))
        self.add_exposure(window, (0, 150, 100, 250))

        self.run_session(window)

        self.assertEqual(len(self.scan_calls), 2)
        for text in observed:
            self.assertIn("Scanning exposure", text)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class MultiSampleSessionTests(_DisplayTestCase):
    """Issue #106 multi-sampling: noise reduction by averaging N passes.

    The scanner is always stubbed (``acquire.scan_frames`` records the
    call and writes real small TIFFs per pass through the real
    ``acquire._frame_output_path`` naming seam; ``hdr.average_passes``
    records the merge). No test may ever touch the real V550.
    """

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.scan_frames_calls = []
        self.merge_calls = []
        self.average_calls = []
        self.deep_calls = []
        self.deep_succeeds = False
        self.convert_calls = []
        self.routed = []
        self.session_info = []
        self._windows = []
        stub_scanner_probes(self)  # this class pumps the main loop

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- stubs ------------------------------------------------------------

    def install_scan_frames_stub(self, fail=False):
        def fake_scan_frames(
            frames_mm,
            output_pattern,
            passes=(0,),
            resolution=400,
            source="Flatbed",
            film_type=None,
            on_frame_start=None,
            on_frame_done=None,
            frame_timeout=600,
            stop_check=None,
        ):
            self.scan_frames_calls.append(
                {
                    "frames_mm": [tuple(mm) for mm in frames_mm],
                    "output_pattern": str(output_pattern),
                    "passes": tuple(passes),
                    "resolution": resolution,
                    "source": source,
                    "film_type": film_type,
                }
            )
            if fail:
                raise AcquisitionError("multi-sampling scan exploded (stubbed)")
            multi_pass = len(tuple(passes)) != 1
            files = []
            for index, _area_mm in enumerate(frames_mm, start=1):
                for pass_no in range(1, len(tuple(passes)) + 1):
                    path = acquire_module._frame_output_path(
                        output_pattern, index, pass_no, multi_pass
                    )
                    write_frame_tiff(path)
                    files.append(path)
            self.scan_frames_calls[-1]["files"] = list(files)
            self.scan_frames_calls[-1]["md5"] = [
                hashlib.md5(Path(path).read_bytes()).hexdigest()
                for path in files
            ]
            return {
                "frames": [
                    {
                        "index": 1,
                        "area_mm": tuple(frames_mm[0]),
                        "files": files,
                        "error": None,
                        "duration": 0.01,
                    }
                ],
                "stopped": False,
                "total": len(frames_mm),
                "completed": len(frames_mm),
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frames", fake_scan_frames
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_scan_stub(self):
        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append(
                {
                    "path": str(output_path),
                    "brightness": brightness,
                    "contrast": contrast,
                }
            )
            write_frame_tiff(output_path)
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "clamped": False,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_merge_stub(self):
        def fake_merge_passes(input_paths, output_path):
            self.merge_calls.append((list(input_paths), str(output_path)))
            shutil.copyfile(input_paths[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "report": {"rms_between_passes": 0.0},
            }

        patcher = mock.patch.object(hdr_module, "merge_passes", fake_merge_passes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_average_stub(self):
        def fake_average_passes(input_paths, output_path, mode="mean"):
            inputs = list(input_paths)
            self.average_calls.append((inputs, str(output_path), mode))
            shutil.copyfile(inputs[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "report": {
                    "mode": mode,
                    "pass_count": len(inputs),
                    "alignments": [
                        {
                            "index": index,
                            "dx": 0.0,
                            "dy": 0.0,
                            "method": "stub",
                            "converged": True,
                        }
                        for index in range(len(inputs))
                    ],
                    "noise_single_pass": 2.5,
                    "noise_expected_merged": 2.5 / math.sqrt(len(inputs)),
                },
            }

        patcher = mock.patch.object(
            hdr_module, "average_passes", fake_average_passes
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        # Issue #336: the deep output made from the passes. By default
        # it answers as it does without the venv (CI), so the session
        # falls back to today's depth conversion.
        def fake_average_passes_deep(input_paths, output_path, depth):
            inputs = list(input_paths)
            self.deep_calls.append((inputs, str(output_path), depth))
            if not self.deep_succeeds:
                return {
                    "success": False,
                    "error": "needs the filmscan venv (stubbed)",
                    "method": None,
                    "depth": depth,
                    "output_path": None,
                    "report": {},
                }
            shutil.copyfile(inputs[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "depth": depth,
                "output_path": str(output_path),
                "report": {"depth": depth, "pass_count": len(inputs)},
            }

        patcher = mock.patch.object(
            hdr_module, "average_passes_deep", fake_average_passes_deep
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_convert_stub(self):
        def fake_convert_depth(input_path, output_path, depth_id):
            self.convert_calls.append((str(input_path), str(output_path), depth_id))
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth_id,
                "backend": "stub",
                "bits_per_sample": 16,
                "output_path": str(output_path),
                "input_unchanged": True,
            }

        patcher = mock.patch.object(
            depth_module, "convert_depth", fake_convert_depth
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers ----------------------------------------------------------

    def make_window(self, output_name="roll.tiff", batch_name=""):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            on_scan_completed=self.routed.append,
        )
        self._windows.append(window)
        window.set_scan_config(
            {
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / output_name),
                "batch_name": batch_name,
            }
        )
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        return window

    def add_exposure(self, window, px, **values):
        index = window._canvas.add_exposure_px(px)
        window._canvas.exposures[index].update(values)
        return index

    def install_info_recorder(self, window):
        """Record the session info dict the worker hands to the UI."""
        original = window._exposure_session_done

        def recording(outputs, errors, info):
            self.session_info.append(dict(info))
            return original(outputs, errors, info)

        window._exposure_session_done = recording

    def run_session(self, window):
        window._scan_exposures_button.emit("clicked")
        self.assertTrue(window._session_running)
        ok = wait_until(lambda: not window._session_running)
        self.assertTrue(ok, "the stubbed multi-sampling session never completed")

    # -- the tests --------------------------------------------------------

    def test_multisample_scans_n_identical_passes_and_averages(self):
        self.install_scan_frames_stub()
        self.install_average_stub()
        window = self.make_window()
        self.install_info_recorder(window)
        self.add_exposure(window, (0, 0, 100, 100), multisample=4)

        self.run_session(window)

        # Exactly ONE scan_frames call with 4 IDENTICAL passes.
        self.assertEqual(len(self.scan_frames_calls), 1)
        call = self.scan_frames_calls[0]
        self.assertEqual(call["passes"], tuple(0 for _ in range(4)))
        self.assertEqual(len(call["frames_mm"]), 1)

        # Naming seam: <base>_p1.._pN.tiff kept, merged into <base>.tiff.
        stem = self.tmp / "roll_exposure01"
        pass_paths = [f"{stem}_p{i}.tiff" for i in (1, 2, 3, 4)]
        for path in pass_paths:
            self.assertTrue(Path(path).is_file(), path)
        self.assertEqual(
            self.average_calls,
            [(pass_paths, f"{stem}.tiff", "mean")],
        )
        self.assertTrue(Path(f"{stem}.tiff").is_file())

        # Originals are sacred: the pass files survive byte-identical.
        for path, md5 in zip(call["files"], call["md5"]):
            self.assertEqual(
                hashlib.md5(Path(path).read_bytes()).hexdigest(), md5, path
            )

        self.assertEqual(self.routed, [[f"{stem}.tiff"]])
        status = window._status_label.get_text()
        self.assertIn("noise reduction: averaged 4 passes", status)

        # The merge report surfaces per exposure in the session info.
        entry = self.session_info[0]["multisample"][0]
        self.assertEqual(entry["exposure"], 1)
        self.assertEqual(entry["mode"], "mean")
        self.assertEqual(entry["pass_count"], 4)
        self.assertEqual(len(entry["alignments"]), 4)
        self.assertIn("noise_single_pass", entry)
        self.assertIn("noise_expected_merged", entry)

    def test_multisample_uses_the_batch_naming_seam(self):
        self.install_scan_frames_stub()
        self.install_average_stub()
        window = self.make_window(output_name="roll.tiff", batch_name="Gig 2026")
        self.add_exposure(window, (0, 0, 100, 100), multisample=2)

        self.run_session(window)

        folder = self.tmp / "Gig-2026"
        pass_paths = [
            str(folder / f"Gig-2026_001_p{i}.tiff") for i in (1, 2)
        ]
        for path in pass_paths:
            self.assertTrue(Path(path).is_file(), path)
        self.assertEqual(
            self.average_calls,
            [(pass_paths, str(folder / "Gig-2026_001.tiff"), "mean")],
        )
        self.assertTrue((folder / "Gig-2026_001.tiff").is_file())

    def test_multisample_plus_depth_uses_the_capture8_convention(self):
        self.install_scan_frames_stub()
        self.install_average_stub()
        self.install_convert_stub()
        window = self.make_window()
        window.set_scan_config({"depth_id": "16-gray"})
        self.add_exposure(window, (0, 0, 100, 100), multisample=2)

        self.run_session(window)

        stem = self.tmp / "roll_exposure01"
        self.assertEqual(
            self.average_calls,
            [([f"{stem}_p1.tiff", f"{stem}_p2.tiff"], f"{stem}_capture8.tiff", "mean")],
        )
        self.assertEqual(
            self.deep_calls,
            [([f"{stem}_p1.tiff", f"{stem}_p2.tiff"], f"{stem}.tiff", "16-gray")],
        )
        self.assertEqual(
            self.convert_calls,
            [(f"{stem}_capture8.tiff", f"{stem}.tiff", "16-gray")],
        )
        self.assertIn("capture8", window._status_label.get_text())

    def test_multisample_plus_depth_writes_the_deep_output_from_the_passes(self):
        # Issue #336: with the venv, the 16-bit output is averaged from
        # the passes themselves; today's upconversion is not run.
        self.install_scan_frames_stub()
        self.install_average_stub()
        self.install_convert_stub()
        self.deep_succeeds = True
        window = self.make_window()
        window.set_scan_config({"depth_id": "48-rgb"})
        self.add_exposure(window, (0, 0, 100, 100), multisample=4)

        self.run_session(window)

        stem = self.tmp / "roll_exposure01"
        passes = [f"{stem}_p{n}.tiff" for n in range(1, 5)]
        self.assertEqual(
            self.average_calls, [(passes, f"{stem}_capture8.tiff", "mean")]
        )
        self.assertEqual(self.deep_calls, [(passes, f"{stem}.tiff", "48-rgb")])
        self.assertEqual(self.convert_calls, [])
        self.assertTrue(Path(f"{stem}.tiff").is_file())
        self.assertTrue(Path(f"{stem}_capture8.tiff").is_file())
        self.assertIn("capture8", window._status_label.get_text())

    def test_multisample_passes_keep_the_exposure_capture_settings(self):
        """The N passes are identical — at the exposure's OWN settings."""
        self.install_scan_frames_stub()
        self.install_average_stub()
        window = self.make_window()
        self.add_exposure(
            window, (0, 0, 100, 100), brightness=5, contrast=10, multisample=2
        )

        self.run_session(window)

        call = self.scan_frames_calls[0]
        self.assertEqual(
            call["passes"],
            tuple({"brightness": 5, "contrast": 10} for _ in range(2)),
        )
        self.assertIn(
            "brightness +5, contrast +10",
            window._status_label.get_text(),
        )

    def test_multisample_supersedes_multipass_and_greys_its_controls(self):
        self.install_scan_frames_stub()
        self.install_average_stub()
        self.install_merge_stub()
        window = self.make_window()
        index = self.add_exposure(
            window, (0, 0, 100, 100), multisample=2, multipass=-40
        )
        window._canvas.set_selected(index)
        window._update_exposure_settings()

        # The multi-pass controls are greyed out and say why.
        self.assertFalse(window._multi_switch.get_sensitive())
        self.assertIn("supersedes", window._multi_switch.get_tooltip_text())
        self.assertFalse(window._offset_row.get_sensitive())
        self.assertIn("supersedes", window._offset_row.get_tooltip_text())

        self.run_session(window)

        # Stale multipass is hard-ignored: no scan_frame calls, no
        # merge_passes — scan_frames at IDENTICAL passes, average only.
        self.assertEqual(self.scan_calls, [])
        self.assertEqual(self.merge_calls, [])
        self.assertEqual(self.scan_frames_calls[0]["passes"], (0, 0))
        self.assertEqual(len(self.average_calls), 1)

        # Back to Off: multi-pass behaves exactly as before again.
        window._multisample_row.set_selected(0)
        self.assertIsNone(window._canvas.exposures[index]["multisample"])
        self.assertTrue(window._multi_switch.get_sensitive())
        self.assertIsNone(window._multi_switch.get_tooltip_text())
        self.assertTrue(window._offset_row.get_sensitive())  # stale -40 back

    def test_multisample_row_updates_the_exposure_dict(self):
        window = self.make_window()
        index = self.add_exposure(window, (0, 0, 100, 100))
        window._canvas.set_selected(index)
        window._update_exposure_settings()

        window._multisample_row.set_selected(2)  # 4 passes
        self.assertEqual(window._canvas.exposures[index]["multisample"], 4)
        window._multisample_row.set_selected(3)  # 8 passes
        self.assertEqual(window._canvas.exposures[index]["multisample"], 8)
        window._multisample_row.set_selected(1)  # 2 passes
        self.assertEqual(window._canvas.exposures[index]["multisample"], 2)
        window._multisample_row.set_selected(0)  # Off
        self.assertIsNone(window._canvas.exposures[index]["multisample"])

    def test_off_keeps_the_old_flow_and_never_calls_scan_frames(self):
        self.install_scan_stub()
        self.install_merge_stub()
        self.install_scan_frames_stub()
        self.install_average_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100), multipass=-40)

        self.run_session(window)

        # Byte-identical to today: two scan_frame passes + merge_passes.
        self.assertEqual(len(self.scan_calls), 2)
        self.assertEqual(self.scan_calls[1]["brightness"], -40)
        self.assertEqual(len(self.merge_calls), 1)
        self.assertEqual(self.scan_frames_calls, [])
        self.assertEqual(self.average_calls, [])

    def test_single_frame_output_pattern_lands_on_the_naming_seam(self):
        """The {index} field validates scan_frames but renders empty."""
        pattern = preview_window_module.single_frame_output_pattern(
            self.tmp, "Gig-2026_003"
        )
        self.assertIn("{index", pattern)  # scan_frames' validation
        self.assertEqual(
            pattern.format(index=1), str(self.tmp / "Gig-2026_003.tiff")
        )
        for pass_no in (1, 2, 8):
            self.assertEqual(
                acquire_module._frame_output_path(pattern, 1, pass_no, True),
                str(self.tmp / f"Gig-2026_003_p{pass_no}.tiff"),
            )
        self.assertEqual(
            acquire_module._frame_output_path(pattern, 1, 1, False),
            str(self.tmp / "Gig-2026_003.tiff"),
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanPageQualityTests(_DisplayTestCase):
    """The Scan page's Preview Quality combo drives acquire.preview_scan."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.preview_calls = []
        self._windows = []
        self._pages = []
        stub_scanner_probes(self)  # this class pumps the main loop

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        for page in self._pages:
            if page._preview_window is not None:
                page._preview_window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_preview_stub(self):
        image = build_strip(self.tmp / "strip.tiff")

        def fake_preview_scan(
            output_path,
            device=None,
            source="Flatbed",
            film_type=None,
            quality="detailed",
            timeout=300,
        ):
            self.preview_calls.append(
                {
                    "source": source,
                    "film_type": film_type,
                    "quality": quality,
                }
            )
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(image, path)
            with Image.open(image) as im:
                width, height = im.size
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(path),
                "command": "stubbed preview",
                "stdout": "",
                "stderr": "",
                "file_size": path.stat().st_size,
                "dpi": (PREVIEW_DPI, PREVIEW_DPI),
                "dpi_tag": (400.0, 400.0),
                "requested_mm": (0.0, 0.0, 215.9, 297.18),
                "width": width,
                "height": height,
            }

        patcher = mock.patch.object(
            acquire_module, "preview_scan", fake_preview_scan
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(
            scan_module, "PREVIEW_FILE", self.tmp / "preview.tiff"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_page(self):
        class FakeRoot(self.Gtk.Window):
            def on_scan_complete(self, scan_path):
                pass

        root = FakeRoot()
        self._windows.append(root)
        page = ScanPage(settings=Settings(path=self.tmp / "settings.json"))
        self._pages.append(page)
        root.set_child(page)
        page.apply_scanner_result(scan_module.create_scanner_probe()())
        return page

    def test_ultra_sends_quality_ultra(self):
        """Ultra (800 dpi) — the owner's "so I can pinpoint" request."""
        self.install_preview_stub()
        page = self.make_page()
        self.assertEqual(page._quality_row.get_model().get_n_items(), 3)

        page._quality_row.set_selected(2)   # Ultra (800 dpi)
        self.assertEqual(page._preview_quality, "ultra")
        page._preview_button.emit("clicked")
        ok = wait_until(lambda: not page._preview_running)
        self.assertTrue(ok, "the stubbed preview never completed")

        self.assertEqual(self.preview_calls[0]["quality"], "ultra")

    def test_preview_lands_in_the_created_once_window(self):
        self.install_preview_stub()
        page = self.make_page()
        page._source_row.set_selected(1)   # Transparency Unit
        page._film_row.set_selected(0)     # Negative Film

        page._preview_button.emit("clicked")
        ok = wait_until(lambda: not page._preview_running)
        self.assertTrue(ok)

        call = self.preview_calls[0]
        self.assertEqual(call["source"], "Transparency Unit")
        self.assertEqual(call["film_type"], "Negative Film")
        self.assertEqual(call["quality"], "detailed")

        window = page._preview_window
        self.assertIsNotNone(window)
        # Detection ran on the strip: 3 exposures + matching count.
        self.assertEqual(len(window._canvas.exposures), 3)
        self.assertEqual(window._count_label.get_text(), "3 exposures")
        self.assertEqual(
            window._canvas.get_preview_px_size(), (STRIP_LONG, STRIP_SHORT)
        )

        # Created once, reused.
        page._preview_button.emit("clicked")
        ok = wait_until(lambda: not page._preview_running)
        self.assertTrue(ok)
        self.assertIs(page._preview_window, window)

    def test_ultra_quality_round_trips_through_settings(self):
        self.install_preview_stub()
        page = self.make_page()
        page._quality_row.set_selected(2)
        disk = json.loads((self.tmp / "settings.json").read_text())
        self.assertEqual(disk["preview_quality"], "ultra")

        second = self.make_page()
        self.assertEqual(second._quality_row.get_selected(), 2)
        self.assertEqual(second._preview_quality, "ultra")

    def test_start_scan_refuses_while_the_preview_window_scans(self):
        """The single-scanner contract spans both windows (issue #55)."""
        self.install_preview_stub()
        page = self.make_page()
        window = page._get_preview_window()
        window._session_running = True

        page._scan_button.emit("clicked")

        self.assertFalse(page._scan_running)
        self.assertIn(
            "preview window is scanning", page._status_label.get_text()
        )


class BatchNamingTests(unittest.TestCase):
    """Pure batch-naming helpers (issue #105) — headless, no GTK."""

    def test_traversal_names_never_survive(self):
        """`..`, separators and absolute paths can never escape."""
        self.assertEqual(sanitize_batch_name(".."), "")
        self.assertEqual(sanitize_batch_name("../x"), "x")
        self.assertEqual(sanitize_batch_name("..\\x"), "x")
        self.assertEqual(sanitize_batch_name("/etc/passwd"), "etc-passwd")
        for raw in ("..", "../x", "/etc/passwd", "a\\..\\b", "C:/evil"):
            name = sanitize_batch_name(raw)
            self.assertNotIn("/", name, raw)
            self.assertNotIn("\\", name, raw)
            self.assertNotIn(os.sep, name, raw)
            self.assertNotIn(name, ("..", "."), raw)

    def test_separators_and_odd_characters_become_single_dashes(self):
        self.assertEqual(sanitize_batch_name("a/b"), "a-b")
        self.assertEqual(sanitize_batch_name("a////b"), "a-b")
        self.assertEqual(sanitize_batch_name("a\\b"), "a-b")
        self.assertEqual(sanitize_batch_name("a - b"), "a-b")
        self.assertEqual(sanitize_batch_name("a--b"), "a-b")

    def test_unicode_and_spaces_become_dashes(self):
        self.assertEqual(sanitize_batch_name("Björk Gígja"), "Bj-rk-G-gja")
        self.assertEqual(sanitize_batch_name("café 2026"), "caf-2026")
        self.assertEqual(sanitize_batch_name("  spaced  "), "spaced")

    def test_empty_results_disable_the_batch(self):
        for raw in ("", "   ", "-", "--", "..", "...", ".-.-.", "\t\n"):
            self.assertEqual(sanitize_batch_name(raw), "", repr(raw))
        # Not a string? Sanitises to "disabled" rather than raising.
        self.assertEqual(sanitize_batch_name(None), "")

    def test_hidden_and_edge_junk_never_survive(self):
        self.assertEqual(sanitize_batch_name(".hidden"), "hidden")
        self.assertEqual(sanitize_batch_name("-leading"), "leading")
        self.assertEqual(sanitize_batch_name("trailing."), "trailing")
        self.assertEqual(sanitize_batch_name("trailing-"), "trailing")

    def test_length_cap(self):
        self.assertEqual(sanitize_batch_name("x" * 100), "x" * 64)
        # The cap never leaves a trailing '.' or '-' behind.
        self.assertEqual(sanitize_batch_name("x" * 63 + ".y"), "x" * 63)

    def test_realistic_batch_name(self):
        """The issue's example: band name + date."""
        self.assertEqual(
            sanitize_batch_name("Band 2026-04-12"), "Band-2026-04-12"
        )

    def test_reserve_batch_index_is_one_small_helper(self):
        counters = {}
        self.assertEqual(reserve_batch_index(counters, "Band"), 1)
        self.assertEqual(reserve_batch_index(counters, "Band"), 2)
        self.assertEqual(reserve_batch_index(counters, "Other"), 1)
        self.assertEqual(counters, {"Band": 2, "Other": 1})
        self.assertEqual(reserve_batch_index({"Band": 5}, "Band"), 6)

    def test_reserve_batch_index_rejects_bad_parameters(self):
        with self.assertRaises(ValueError):
            reserve_batch_index({}, "")
        with self.assertRaises(ValueError):
            reserve_batch_index("not a dict", "Band")
        with self.assertRaises(ValueError):
            reserve_batch_index({}, None)

    def test_batch_base_name_format(self):
        self.assertEqual(batch_base_name("Band", 3), "Band_003")
        self.assertEqual(batch_base_name("Band", 999), "Band_999")
        self.assertEqual(batch_base_name("Band", 1000), "Band_1000")
        with self.assertRaises(ValueError):
            batch_base_name("", 1)
        for bad in (0, -1, "1", 1.5, True):
            with self.assertRaises(ValueError):
                batch_base_name("Band", bad)


class StubAdapter:
    """A converter stub for Scan & Archive tests (issue #105).

    Stands in for a real engine: copies the scan into the output dir
    as ``<stem>_positive.tiff``, or fails like a missing tool. No
    installed tool is ever touched by these tests.
    """

    def __init__(self, name="stubconv", fail=False):
        self.name = name
        self.description = "stub converter"
        self.tool_path = "/stub/bin/stubconv"
        self.fail = fail
        self.calls = []

    def is_available(self):
        return True

    def convert(self, input_path, output_dir, options=None):
        self.calls.append((str(input_path), str(output_dir)))
        if self.fail:
            return ConversionResult(
                adapter_name=self.name,
                tool_version="0",
                command="stubconv (stubbed)",
                exit_code=1,
                duration_seconds=0.01,
                warnings=["tool not found: stubconv (stubbed)"],
            )
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        positive = out / f"{Path(input_path).stem}_positive.tiff"
        shutil.copyfile(input_path, positive)
        return ConversionResult(
            adapter_name=self.name,
            tool_version="0",
            command="stubconv (stubbed)",
            exit_code=0,
            duration_seconds=0.01,
            outputs=[str(positive)],
        )


class FixedNameAdapter:
    """A converter stub that names its output like minilab (issue #287).

    minilab always writes ``minilab.tif`` and Negative Vibes always
    ``negative_vibes.<ext>``, and the real adapters report only the
    files that are NEW in their output folder (``_common.new_files``).
    This stub does the same, so a shared folder reproduces the bug: the
    second scan overwrites the first one's positive and reports no
    output. It writes the scan's own pixels, so each positive can be
    traced back to its scan. No installed tool is touched.
    """

    def __init__(self, name="minilab", filename="minilab.tif"):
        self.name = name
        self.filename = filename
        self.description = "stub converter with a fixed output name"
        self.tool_path = f"/stub/bin/{name}"
        self.calls = []

    def is_available(self):
        return True

    def convert(self, input_path, output_dir, options=None):
        from studio.adapters._common import new_files, snapshot_files

        self.calls.append((str(input_path), str(output_dir)))
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        before = snapshot_files(out)
        shutil.copyfile(input_path, out / self.filename)
        outputs = [str(path) for path in new_files(out, before)]
        return ConversionResult(
            adapter_name=self.name,
            tool_version="0",
            command=f"{self.name} (stubbed)",
            exit_code=0,
            duration_seconds=0.01,
            outputs=outputs,
            warnings=[] if outputs else ["exited successfully but produced no output files"],
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class BatchSessionTests(_DisplayTestCase):
    """Named batches (issue #105): folder, numbering, aux suffixes."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.merge_calls = []
        self.convert_calls = []
        self.routed = []
        self._windows = []
        stub_scanner_probes(self)  # this class pumps the main loop

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- stubs ------------------------------------------------------------

    def install_scan_stub(self):
        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append({"path": str(output_path)})
            write_frame_tiff(output_path)
            self.scan_calls[-1]["md5"] = hashlib.md5(
                Path(output_path).read_bytes()
            ).hexdigest()
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "clamped": False,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_merge_stub(self):
        def fake_merge_passes(input_paths, output_path):
            self.merge_calls.append((list(input_paths), str(output_path)))
            shutil.copyfile(input_paths[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "report": {"rms_between_passes": 0.0},
            }

        patcher = mock.patch.object(hdr_module, "merge_passes", fake_merge_passes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_convert_stub(self):
        def fake_convert_depth(input_path, output_path, depth_id):
            self.convert_calls.append((str(input_path), str(output_path), depth_id))
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth_id,
                "backend": "stub",
                "bits_per_sample": 16,
                "output_path": str(output_path),
                "input_unchanged": True,
            }

        patcher = mock.patch.object(
            depth_module, "convert_depth", fake_convert_depth
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers ----------------------------------------------------------

    def make_window(self, output_name="roll.tiff", batch_name=""):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            on_scan_completed=self.routed.append,
        )
        self._windows.append(window)
        window.set_scan_config(
            {
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / output_name),
                "batch_name": batch_name,
            }
        )
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        return window

    def add_exposure(self, window, px, **values):
        index = window._canvas.add_exposure_px(px)
        window._canvas.exposures[index].update(values)
        return index

    def run_session(self, window):
        window._scan_exposures_button.emit("clicked")
        self.assertTrue(window._session_running)
        ok = wait_until(lambda: not window._session_running)
        self.assertTrue(ok, "the stubbed exposure session never completed")

    # -- the tests --------------------------------------------------------

    def test_batch_folder_and_numbering_continue_across_two_runs(self):
        """The issue's acceptance: name a batch, files land numbered
        in a matching folder, and the counter continues across runs."""
        self.install_scan_stub()
        window = self.make_window(batch_name="Band 2026")
        self.add_exposure(window, (0, 0, 100, 100))
        self.add_exposure(window, (0, 150, 100, 250))

        self.run_session(window)

        folder = self.tmp / "Band-2026"   # sanitised folder name
        first = folder / "Band-2026_001.tiff"
        second = folder / "Band-2026_002.tiff"
        self.assertTrue(folder.is_dir(), "the batch folder must be created")
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())
        self.assertEqual(self.scan_calls[0]["path"], str(first))
        self.assertEqual(self.scan_calls[1]["path"], str(second))
        self.assertEqual(self.routed, [[str(first), str(second)]])

        # Originals are never modified — on the new batch paths too.
        for path, call in (
            (first, self.scan_calls[0]),
            (second, self.scan_calls[1]),
        ):
            self.assertEqual(
                hashlib.md5(path.read_bytes()).hexdigest(), call["md5"]
            )

        # Run two (a fresh window over the same settings) continues.
        second_window = self.make_window(batch_name="Band 2026")
        self.add_exposure(second_window, (0, 0, 100, 100))
        self.run_session(second_window)

        third = folder / "Band-2026_003.tiff"
        self.assertTrue(third.is_file())
        self.assertEqual(self.scan_calls[2]["path"], str(third))
        self.assertEqual(self.routed[1], [str(third)])
        counters = json.loads((self.tmp / "settings.json").read_text())[
            "batch_counters"
        ]
        self.assertEqual(counters, {"Band-2026": 3})

    def test_auxiliary_files_share_the_batch_index(self):
        """Passes, capture8 and adjusted keep the SAME index (issue #105)."""
        self.install_scan_stub()
        self.install_merge_stub()
        self.install_convert_stub()
        window = self.make_window(batch_name="Gig")
        window.set_scan_config({"depth_id": "16-gray"})
        self.add_exposure(window, (0, 0, 100, 100), levels=(0, 0.5, 255))
        window._canvas.exposures[0]["multipass"] = -40

        self.run_session(window)

        folder = self.tmp / "Gig"
        for suffix in (
            "_p1.tiff",
            "_p2.tiff",
            "_capture8.tiff",
            "_adjusted.tiff",
            ".tiff",
        ):
            self.assertTrue(
                (folder / f"Gig_001{suffix}").is_file(), suffix
            )
        self.assertEqual(self.routed, [[str(folder / "Gig_001.tiff")]])

    def test_no_batch_name_keeps_todays_naming(self):
        self.install_scan_stub()
        window = self.make_window(batch_name="")
        self.add_exposure(window, (0, 0, 100, 100))
        self.add_exposure(window, (0, 150, 100, 250))

        self.run_session(window)

        out = self.tmp
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertTrue((out / "roll_exposure02.tiff").is_file())
        self.assertEqual(
            self.scan_calls[0]["path"], str(out / "roll_exposure01.tiff")
        )
        self.assertFalse((out / "roll").exists())
        disk = self.tmp / "settings.json"
        counters = (
            json.loads(disk.read_text()).get("batch_counters", {})
            if disk.exists()
            else {}
        )
        self.assertEqual(counters, {})

    def test_a_second_session_never_overwrites_the_first(self):
        """Issue #193: no batch name, the next strip scanned into the
        same folder and name takes the next free numbers, and every
        file of the first session stays byte-identical."""
        self.install_scan_stub()
        window = self.make_window(batch_name="")
        self.add_exposure(window, (0, 0, 100, 100))
        self.add_exposure(window, (0, 150, 100, 250))
        self.run_session(window)
        out = self.tmp
        first = {
            path.name: hashlib.md5(path.read_bytes()).hexdigest()
            for path in out.glob("roll_exposure*")
        }
        self.assertIn("roll_exposure02.tiff", first)

        self.run_session(window)  # the next strip, same output path

        third = str(out / "roll_exposure03.tiff")
        fourth = str(out / "roll_exposure04.tiff")
        self.assertEqual(
            [call["path"] for call in self.scan_calls[2:]], [third, fourth]
        )
        self.assertEqual(self.routed[1], [third, fourth])
        for name, digest in first.items():
            self.assertEqual(
                hashlib.md5((out / name).read_bytes()).hexdigest(), digest, name
            )

    def test_batch_numbering_starts_after_files_already_in_the_folder(self):
        """Issue #193: a batch folder that Scan Jobs filled (or one left
        from before the settings were reset) continues after its highest
        index instead of starting again at 001."""
        self.install_scan_stub()
        folder = self.tmp / "Gig"
        folder.mkdir()
        for index in (1, 2, 3):
            write_frame_tiff(folder / f"Gig_{index:03d}.tiff")
        before = {
            path.name: hashlib.md5(path.read_bytes()).hexdigest()
            for path in folder.iterdir()
        }
        window = self.make_window(batch_name="Gig")
        self.add_exposure(window, (0, 0, 100, 100))

        self.run_session(window)

        fourth = str(folder / "Gig_004.tiff")
        self.assertEqual(self.scan_calls[0]["path"], fourth)
        self.assertEqual(self.routed, [[fourth]])
        for name, digest in before.items():
            self.assertEqual(
                hashlib.md5((folder / name).read_bytes()).hexdigest(),
                digest,
                name,
            )
        counters = json.loads((self.tmp / "settings.json").read_text())[
            "batch_counters"
        ]
        self.assertEqual(counters, {"Gig": 4})

    def test_batch_continues_past_a_name_differing_only_in_case(self):
        """Issue #285: on a folder that ignores letter case, batch
        ``gig`` beside ``Gig_001.tiff`` continues at ``_002`` (the
        stored counter too) and the earlier file stays byte-identical."""
        stub_folder_case(self, True)
        self.install_scan_stub()
        folder = self.tmp / "gig"
        earlier = write_earlier_scan(folder / "Gig_001.tiff")
        before = earlier.read_bytes()
        window = self.make_window(batch_name="gig")
        self.add_exposure(window, (0, 0, 100, 100))

        self.run_session(window)

        second = str(folder / "gig_002.tiff")
        self.assertEqual(self.scan_calls[0]["path"], second)
        self.assertEqual(self.routed, [[second]])
        self.assertEqual(earlier.read_bytes(), before)
        counters = json.loads((self.tmp / "settings.json").read_text())[
            "batch_counters"
        ]
        self.assertEqual(counters, {"gig": 2})

    def test_no_batch_name_skips_a_name_differing_only_in_case(self):
        """Issue #285: on a folder that ignores letter case, scanning
        ``roll`` beside ``Roll_exposure01.tiff`` takes the next free
        name instead of overwriting it."""
        stub_folder_case(self, True)
        self.install_scan_stub()
        earlier = write_earlier_scan(self.tmp / "Roll_exposure01.tiff")
        before = earlier.read_bytes()
        window = self.make_window(batch_name="")
        self.add_exposure(window, (0, 0, 100, 100))

        self.run_session(window)

        second = str(self.tmp / "roll_exposure02.tiff")
        self.assertEqual(self.scan_calls[0]["path"], second)
        self.assertEqual(self.routed, [[second]])
        self.assertEqual(earlier.read_bytes(), before)

    def test_a_case_sensitive_folder_keeps_todays_names(self):
        """Issue #285, Assumption 1: on a case-sensitive folder ``roll``
        and ``Roll`` are different files, so the names are today's."""
        stub_folder_case(self, False)
        self.install_scan_stub()
        write_frame_tiff(self.tmp / "Roll_exposure01.tiff")
        write_frame_tiff(self.tmp / "gig" / "Gig_001.tiff")
        plain = self.make_window(batch_name="")
        self.add_exposure(plain, (0, 0, 100, 100))
        self.run_session(plain)
        batch = self.make_window(batch_name="gig")
        self.add_exposure(batch, (0, 0, 100, 100))
        self.run_session(batch)

        self.assertEqual(
            [call["path"] for call in self.scan_calls],
            [
                str(self.tmp / "roll_exposure01.tiff"),
                str(self.tmp / "gig" / "gig_001.tiff"),
            ],
        )

    @unittest.skipIf(os.geteuid() == 0, "root lists any folder")
    def test_unlistable_batch_folder_gives_a_status(self):
        """Issue #193: the counter seed runs in the worker, so a batch
        folder that cannot be listed ends the session with a status
        instead of a click that does nothing and says nothing."""
        self.install_scan_stub()
        folder = self.tmp / "Gig"
        folder.mkdir()
        os.chmod(folder, 0o300)  # writable, not listable
        self.addCleanup(os.chmod, folder, 0o700)
        window = self.make_window(batch_name="Gig")
        self.add_exposure(window, (0, 0, 100, 100))
        window.set_status("")

        self.run_session(window)

        self.assertIn("session error", window._status_label.get_text())
        self.assertEqual(self.scan_calls, [])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanAndArchiveTests(_DisplayTestCase):
    """Scan & Archive (issue #105): scanner AND converter stubbed."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.routed = []
        self._windows = []
        stub_scanner_probes(self)  # this class pumps the main loop

        # Stub the engine discovery exactly as the contract says —
        # no real adapter and no installed tool is ever touched.
        self.engine = StubAdapter()
        patcher = mock.patch.object(
            preview_window_module, "get_all_adapters", lambda: [self.engine]
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_scan_stub(self):
        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append({"path": str(output_path)})
            write_frame_tiff(output_path)
            self.scan_calls[-1]["md5"] = hashlib.md5(
                Path(output_path).read_bytes()
            ).hexdigest()
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "clamped": False,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_window(self, batch_name="Gig 2026"):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            on_scan_completed=self.routed.append,
        )
        self._windows.append(window)
        window.set_scan_config(
            {
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
                "batch_name": batch_name,
            }
        )
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        return window

    def add_exposure(self, window, px, **values):
        index = window._canvas.add_exposure_px(px)
        window._canvas.exposures[index].update(values)
        return index

    def run_archive(self, window):
        window._scan_archive_button.emit("clicked")
        self.assertTrue(window._session_running)
        ok = wait_until(lambda: not window._session_running)
        self.assertTrue(ok, "the stubbed scan-and-archive never completed")

    def read_manifest(self, folder, base):
        path = folder / "archive" / base / "export_manifest.json"
        self.assertTrue(path.is_file(), f"manifest missing: {path}")
        return json.loads(path.read_text())

    def test_without_engine_archives_the_original_only(self):
        self.install_scan_stub()
        window = self.make_window(batch_name="Gig 2026")
        self.add_exposure(window, (0, 0, 100, 100))
        self.add_exposure(window, (0, 150, 100, 250))

        self.run_archive(window)

        folder = self.tmp / "Gig-2026"
        first = folder / "Gig-2026_001.tiff"
        second = folder / "Gig-2026_002.tiff"
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())

        # Every scan got its own archive folder with a manifest; with
        # no engine the manifest records NO positive (issue #105) and
        # no positive copy was fabricated.
        for base in ("Gig-2026_001", "Gig-2026_002"):
            manifest = self.read_manifest(folder, base)
            self.assertIsNone(manifest["selected_positive"]["positive_path"])
            self.assertIsNone(manifest["selected_positive"]["path"])
            self.assertIsNone(manifest["selected_positive"]["sha256"])
            self.assertEqual(
                sorted(
                    p.name for p in (folder / "archive" / base).iterdir()
                ),
                [f"{base}.tiff", "export_manifest.json"],
            )
        # No engine -> no converted/ folder.
        self.assertFalse((folder / "converted").exists())

        # Originals are never modified (issue #105's new paths too).
        self.assertEqual(
            hashlib.md5(first.read_bytes()).hexdigest(),
            self.scan_calls[0]["md5"],
        )
        self.assertEqual(
            hashlib.md5(second.read_bytes()).hexdigest(),
            self.scan_calls[1]["md5"],
        )
        self.assertIn(
            "archived 2 scan(s)", window._status_label.get_text()
        )

    def test_with_engine_converts_and_records_provenance(self):
        self.install_scan_stub()
        window = self.make_window(batch_name="Gig 2026")
        window._engine_dropdown.set_selected(1)   # the stub engine
        self.add_exposure(window, (0, 0, 100, 100))

        self.run_archive(window)

        folder = self.tmp / "Gig-2026"
        scan = folder / "Gig-2026_001.tiff"
        positive = folder / "converted" / "stubconv" / "Gig-2026_001_positive.tiff"
        self.assertTrue(scan.is_file())
        self.assertTrue(
            positive.is_file(), "conversion lands in converted/<engine>/ (issue #287)"
        )

        manifest = self.read_manifest(folder, "Gig-2026_001")
        self.assertEqual(
            manifest["selected_positive"]["adapter"]["name"], "stubconv"
        )
        archive = folder / "archive" / "Gig-2026_001"
        self.assertTrue((archive / "Gig-2026_001.tiff").is_file())
        self.assertTrue((archive / "Gig-2026_001_positive.tiff").is_file())

        status = window._status_label.get_text()
        self.assertIn("converted with stubconv", status)
        self.assertIn("archived 1 scan(s)", status)

    def test_each_scan_keeps_its_own_fixed_name_positive(self):
        """Issue #287: two scans, one engine that always writes minilab.tif.

        Each scan converts into its own numbered folder, as Convert does
        since #212 (converted/minilab/, converted/minilab-2/), so both
        positives survive and each archive holds its own scan's positive.
        """
        self.engine = FixedNameAdapter()
        window = self.make_window(batch_name="Gig 2026")
        self.install_scan_stub()
        window._engine_dropdown.set_selected(1)
        self.add_exposure(window, (0, 0, 100, 100))
        self.add_exposure(window, (0, 150, 100, 250))

        self.run_archive(window)

        folder = self.tmp / "Gig-2026"
        converted = folder / "converted"
        self.assertEqual(
            sorted(p.name for p in converted.iterdir()), ["minilab", "minilab-2"]
        )
        status = window._status_label.get_text()
        self.assertNotIn("failed", status)
        self.assertIn("archived 2 scan(s)", status)
        for index, (base, run) in enumerate(
            (("Gig-2026_001", "minilab"), ("Gig-2026_002", "minilab-2"))
        ):
            scan = folder / f"{base}.tiff"
            positive = converted / run / "minilab.tif"
            # Each positive is its own scan's conversion, and the scans
            # themselves are untouched.
            self.assertEqual(positive.read_bytes(), scan.read_bytes())
            self.assertEqual(
                hashlib.md5(scan.read_bytes()).hexdigest(), self.scan_calls[index]["md5"]
            )
            manifest = self.read_manifest(folder, base)
            self.assertEqual(manifest["selected_positive"]["path"], str(positive))
            self.assertEqual(
                manifest["selected_positive"]["sha256"],
                hashlib.sha256(scan.read_bytes()).hexdigest(),
            )
            archived = folder / "archive" / base / "minilab.tif"
            self.assertEqual(archived.read_bytes(), scan.read_bytes())

    def test_a_second_session_never_reuses_a_converter_folder(self):
        """Issue #287: a later Scan & Archive into the same batch folder."""
        self.engine = FixedNameAdapter(name="negative_vibes", filename="negative_vibes.tif")
        window = self.make_window(batch_name="Gig 2026")
        self.install_scan_stub()
        window._engine_dropdown.set_selected(1)
        self.add_exposure(window, (0, 0, 100, 100))
        self.run_archive(window)
        self.run_archive(window)

        converted = self.tmp / "Gig-2026" / "converted"
        self.assertEqual(
            sorted(p.name for p in converted.iterdir()),
            ["negative_vibes", "negative_vibes-2"],
        )
        first, second = (converted / run / "negative_vibes.tif"
                         for run in ("negative_vibes", "negative_vibes-2"))
        self.assertTrue(first.is_file())
        self.assertTrue(second.is_file())
        self.assertNotIn("failed", window._status_label.get_text())

    def test_convert_failure_keeps_the_scans_and_reports(self):
        self.install_scan_stub()
        self.engine.fail = True
        window = self.make_window(batch_name="Gig 2026")
        window._engine_dropdown.set_selected(1)
        self.add_exposure(window, (0, 0, 100, 100))

        self.run_archive(window)

        folder = self.tmp / "Gig-2026"
        scan = folder / "Gig-2026_001.tiff"
        # The scan survives untouched — a convert failure never loses it.
        self.assertTrue(scan.is_file())
        self.assertEqual(
            hashlib.md5(scan.read_bytes()).hexdigest(),
            self.scan_calls[0]["md5"],
        )
        status = window._status_label.get_text()
        self.assertIn("conversion with stubconv failed", status)
        self.assertIn("tool not found", status)

        # The archive step still ran — original only, honest manifest.
        manifest = self.read_manifest(folder, "Gig-2026_001")
        self.assertIsNone(manifest["selected_positive"]["positive_path"])


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanPageBatchTests(_DisplayTestCase):
    """The Scan page's batch-name field (issue #105)."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.convert_calls = []
        self._windows = []
        self._pages = []
        stub_scanner_probes(self)  # this class pumps the main loop

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        for page in self._pages:
            if page._preview_window is not None:
                page._preview_window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def install_scan_stub(self):
        def fake_scan_8bit(output_path, **kwargs):
            self.scan_calls.append(dict(kwargs, output_path=output_path))
            path = Path(output_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 30), (110, 120, 130)).save(path, format="TIFF")
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": path.stat().st_size,
            }

        patcher = mock.patch.object(scan_module, "scan_8bit", fake_scan_8bit)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_convert_stub(self):
        def fake_convert_depth(input_path, output_path, depth_id):
            self.convert_calls.append((str(input_path), str(output_path), depth_id))
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth_id,
                "backend": "stub",
                "bits_per_sample": 16,
                "output_path": str(output_path),
                "input_unchanged": True,
            }

        patcher = mock.patch.object(
            depth_module, "convert_depth", fake_convert_depth
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_page(self):
        class FakeRoot(self.Gtk.Window):
            def __init__(self):
                super().__init__()
                self.scan_completes = []

            def on_scan_complete(self, scan_path):
                self.scan_completes.append(scan_path)

        root = FakeRoot()
        self._windows.append(root)
        page = ScanPage(settings=Settings(path=self.tmp / "settings.json"))
        self._pages.append(page)
        root.set_child(page)
        page.apply_scanner_result(scan_module.create_scanner_probe()())
        return page, root

    def test_single_scan_with_batch_names_numbers_the_output(self):
        self.install_scan_stub()
        page, root = self.make_page()
        page._output_path = str(self.tmp / "roll.tiff")
        page._batch_row.set_text("Band 2026")

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        first = self.tmp / "Band-2026" / "Band-2026_001.tiff"
        self.assertTrue(first.is_file())
        self.assertEqual(self.scan_calls[0]["output_path"], str(first))
        self.assertEqual(root.scan_completes, [str(first)])

        # A second scan continues the numbering (issue #105).
        page._scan_button.emit("clicked")
        ok = wait_until(lambda: len(root.scan_completes) >= 2)
        self.assertTrue(ok, "the second stubbed scan never completed")
        second = self.tmp / "Band-2026" / "Band-2026_002.tiff"
        self.assertTrue(second.is_file())
        self.assertEqual(self.scan_calls[1]["output_path"], str(second))
        counters = json.loads((self.tmp / "settings.json").read_text())[
            "batch_counters"
        ]
        self.assertEqual(counters, {"Band-2026": 2})

    def test_single_scan_batch_continues_after_files_already_in_the_folder(self):
        """Issue #193: Start Scan with a batch name whose folder Scan
        Jobs already filled continues after the highest index on disk
        instead of overwriting ``<batch>_001``."""
        self.install_scan_stub()
        folder = self.tmp / "roll"
        folder.mkdir()
        for index in (1, 2):
            write_frame_tiff(folder / f"roll_{index:03d}.tiff")
        before = {
            path.name: hashlib.md5(path.read_bytes()).hexdigest()
            for path in folder.iterdir()
        }
        page, root = self.make_page()
        page._output_path = str(self.tmp / "scan.tiff")
        page._batch_row.set_text("roll")

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        third = folder / "roll_003.tiff"
        self.assertEqual(self.scan_calls[0]["output_path"], str(third))
        self.assertEqual(root.scan_completes, [str(third)])
        for name, digest in before.items():
            self.assertEqual(
                hashlib.md5((folder / name).read_bytes()).hexdigest(),
                digest,
                name,
            )

    def test_single_scan_batch_continues_past_a_name_differing_only_in_case(self):
        """Issue #285: Start Scan with batch ``gig`` on a folder that
        ignores letter case continues after ``Gig_001.tiff``."""
        stub_folder_case(self, True)
        self.install_scan_stub()
        earlier = write_earlier_scan(self.tmp / "gig" / "Gig_001.tiff")
        before = earlier.read_bytes()
        page, root = self.make_page()
        page._output_path = str(self.tmp / "scan.tiff")
        page._batch_row.set_text("gig")

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        second = self.tmp / "gig" / "gig_002.tiff"
        self.assertEqual(self.scan_calls[0]["output_path"], str(second))
        self.assertEqual(root.scan_completes, [str(second)])
        self.assertEqual(earlier.read_bytes(), before)

    def test_single_scan_skips_a_name_differing_only_in_case(self):
        """Issue #285: Start Scan without a batch name, ``roll.tiff``
        chosen beside an earlier ``Roll.tiff`` on a folder that ignores
        letter case, takes ``roll_002.tiff`` (the #286 rule)."""
        stub_folder_case(self, True)
        self.install_scan_stub()
        earlier = write_earlier_scan(self.tmp / "Roll.tiff")
        before = earlier.read_bytes()
        page, root = self.make_page()
        page._output_path = str(self.tmp / "roll.tiff")

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        second = self.tmp / "roll_002.tiff"
        self.assertEqual(self.scan_calls[0]["output_path"], str(second))
        self.assertEqual(root.scan_completes, [str(second)])
        self.assertEqual(earlier.read_bytes(), before)

    def test_single_scan_depth_keeps_the_batch_capture8_name(self):
        self.install_scan_stub()
        self.install_convert_stub()
        page, root = self.make_page()
        page._output_path = str(self.tmp / "roll.tiff")
        page._batch_row.set_text("Band 2026")
        page._depth_row.set_selected(1)   # 16-bit grayscale

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        folder = self.tmp / "Band-2026"
        capture = folder / "Band-2026_001_capture8.tiff"
        final = folder / "Band-2026_001.tiff"
        self.assertTrue(capture.is_file())
        self.assertTrue(final.is_file())
        self.assertEqual(
            self.convert_calls, [(str(capture), str(final), "16-gray")]
        )
        self.assertEqual(root.scan_completes, [str(final)])

    def test_single_scan_without_batch_keeps_todays_naming(self):
        self.install_scan_stub()
        page, root = self.make_page()
        page._output_path = str(self.tmp / "scan.tiff")

        page._scan_button.emit("clicked")
        ok = wait_until(lambda: bool(root.scan_completes))
        self.assertTrue(ok, "the stubbed scan never completed")

        self.assertEqual(
            self.scan_calls[0]["output_path"], str(self.tmp / "scan.tiff")
        )
        self.assertTrue((self.tmp / "scan.tiff").is_file())
        self.assertEqual(root.scan_completes, [str(self.tmp / "scan.tiff")])

    def test_batch_name_field_persists_and_restores(self):
        self.install_scan_stub()
        page, _root = self.make_page()
        page._batch_row.set_text("Band 2026")
        self.assertEqual(
            json.loads((self.tmp / "settings.json").read_text())["batch_name"],
            "Band 2026",
        )

        second, _ = self.make_page()   # fresh page, same settings file
        self.assertEqual(second._batch_row.get_text(), "Band 2026")
        self.assertEqual(second._scan_config()["batch_name"], "Band 2026")


class MmBoxToPxTests(unittest.TestCase):
    """The pure mm -> px mapping behind split mode (issue #107)."""

    def test_maps_mm_to_px_at_the_capture_resolution(self):
        # 25.4 dpi is exactly 1 px per mm.
        self.assertEqual(
            mm_box_to_px((0, 0, 25.4, 50.8), (0, 0), 25.4), (0, 0, 25, 51)
        )
        self.assertEqual(
            mm_box_to_px((10, 20, 5, 5), (0, 0), 254), (100, 200, 150, 250)
        )

    def test_offsets_by_the_capture_origin(self):
        # The crop lives INSIDE a capture whose origin is (10, 10) mm.
        self.assertEqual(
            mm_box_to_px((40.5, 10, 15.5, 15), (10, 10), 254), (305, 0, 460, 150)
        )

    def test_bad_parameters_raise_value_error(self):
        for mm_box, origin, dpi in (
            ((0, 0, 10, "x"), (0, 0), 400),    # non-numeric mm
            ((0, 0, 10, 10), (0, "y"), 400),   # non-numeric origin
            ((0, 0, 10, 10), (0, 0), "400"),   # non-numeric dpi
            ((0, 0, 10, 10), (0, 0), 0),       # zero dpi
            ((0, 0, 10, 10), (0, 0), -400),    # negative dpi
            ((0, 0, -1, 10), (0, 0), 400),     # inverted width
            ((0, 0, 10, 0), (0, 0), 400),      # degenerate height
            ((0, 0, 10), (0, 0), 400),         # malformed box
            ((0, 0, 10, 10), (0,), 400),       # malformed origin
        ):
            with self.assertRaises(ValueError, msg=(mm_box, origin, dpi)):
                mm_box_to_px(mm_box, origin, dpi)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SplitScanSessionTests(_DisplayTestCase):
    """Issue #107: "Scan once, split into exposures".

    Exactly ONE ``acquire.scan_frame`` call covers the union of the
    ticked exposures' mm boxes; every exposure is then cropped out of
    the kept capture with ``framedetect.extract_frame``. The scanner
    is always stubbed — no test may ever touch the real V550.
    """

    #: Three mm boxes (left, top, width, height) whose union is
    #: (10, 10, 46, 50) mm. At 254 dpi (10 px/mm) the union capture is
    #: 460x500 px with origin (10, 10) mm.
    THREE_BOXES = (
        (10.0, 10.0, 20.0, 15.0),
        (40.5, 10.0, 15.5, 15.0),
        (10.0, 40.25, 30.0, 19.75),
    )

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.scan_calls = []
        self.merge_calls = []
        self.convert_calls = []
        self.routed = []
        self._windows = []
        stub_scanner_probes(self)  # this class pumps the main loop

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- stubs ------------------------------------------------------------

    def install_scan_stub(
        self, window=None, stop_during_capture=False, dpi=None,
        record_like_scanner=False,
    ):
        """A recording fake whose capture encodes pixel coordinates.

        ``dpi`` (issue #334) is the resolution the fake capture records,
        as scanimage's TIFF does; None records none.

        ``record_like_scanner`` makes it also write the metadata record
        ``acquire.scan_8bit`` writes beside a real capture (issue #116).
        """

        def fake_scan_frame(
            output_path,
            area_mm,
            brightness=0,
            device=None,
            resolution=400,
            source="Flatbed",
            film_type=None,
            timeout=600,
            *,
            contrast=0,
        ):
            self.scan_calls.append(
                {
                    "path": str(output_path),
                    "area_mm": tuple(area_mm),
                    "brightness": brightness,
                    "contrast": contrast,
                    "resolution": resolution,
                    "source": source,
                    "film_type": film_type,
                }
            )
            _left, _top, width, height = area_mm
            size = (
                int(round(float(width) * resolution / 25.4)),
                int(round(float(height) * resolution / 25.4)),
            )
            write_marker_tiff(output_path, size, dpi=dpi)
            if record_like_scanner:
                metadata_module.record_capture_time(
                    output_path, "2026-12-21T09:00:05+00:00"
                )
            self.scan_calls[-1]["md5"] = hashlib.md5(
                Path(output_path).read_bytes()
            ).hexdigest()
            if stop_during_capture and window is not None:
                window.request_stop()  # the user pressed Stop mid-capture
            return {
                "exit_code": 0,
                "duration": 0.01,
                "output_path": str(output_path),
                "command": "stubbed",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "clamped": False,
            }

        patcher = mock.patch.object(
            acquire_module, "scan_frame", fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_merge_stub(self):
        def fake_merge_passes(input_paths, output_path):
            self.merge_calls.append((list(input_paths), str(output_path)))
            shutil.copyfile(input_paths[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "report": {"rms_between_passes": 0.0},
            }

        patcher = mock.patch.object(hdr_module, "merge_passes", fake_merge_passes)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install_convert_stub(self):
        def fake_convert_depth(input_path, output_path, depth_id):
            self.convert_calls.append((str(input_path), str(output_path), depth_id))
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth_id,
                "backend": "stub",
                "bits_per_sample": 16,
                "output_path": str(output_path),
                "input_unchanged": True,
            }

        patcher = mock.patch.object(
            depth_module, "convert_depth", fake_convert_depth
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    # -- helpers ----------------------------------------------------------

    def make_window(self, output_name="roll.tiff", batch_name=""):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json"),
            on_scan_completed=self.routed.append,
        )
        self._windows.append(window)
        window.set_scan_config(
            {
                "resolution": 254,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / output_name),
                "batch_name": batch_name,
            }
        )
        window._canvas.set_preview(None, (600, 300), (200.0, 300.0))
        return window

    def set_exposures(self, window, *mm_boxes):
        window._canvas.set_exposures(
            [default_exposure(mm=tuple(mm)) for mm in mm_boxes]
        )

    def run_session(self, window):
        window._scan_exposures_button.emit("clicked")
        self.assertTrue(window._session_running)
        ok = wait_until(lambda: not window._session_running)
        self.assertTrue(ok, "the stubbed split session never completed")

    # -- the tests --------------------------------------------------------

    @unittest.skipIf(os.geteuid() == 0, "root lists any folder")
    def test_unlistable_batch_folder_gives_a_status(self):
        """Issue #193: in split mode too, a batch folder that cannot be
        listed ends the session with a status, never a silent click."""
        self.install_scan_stub()
        folder = self.tmp / "Gig"
        folder.mkdir()
        os.chmod(folder, 0o300)  # writable, not listable
        self.addCleanup(os.chmod, folder, 0o700)
        window = self.make_window(batch_name="Gig")
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])
        window.set_status("")

        self.run_session(window)

        self.assertIn("session error", window._status_label.get_text())
        self.assertEqual(self.scan_calls, [])

    def test_a_split_session_skips_a_name_differing_only_in_case(self):
        """Issue #285: a split session named ``roll`` on a folder that
        ignores letter case never takes ``Roll_exposure01``'s base: its
        capture and crops take the next free numbers."""
        stub_folder_case(self, True)
        self.install_scan_stub()
        earlier = write_earlier_scan(self.tmp / "Roll_exposure01.tiff")
        before = earlier.read_bytes()
        window = self.make_window()
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])

        self.run_session(window)

        self.assertEqual(
            self.scan_calls[0]["path"],
            str(self.tmp / "roll_exposure02_splitsource.tiff"),
        )
        self.assertEqual(
            self.routed[0],
            [
                str(self.tmp / "roll_exposure02.tiff"),
                str(self.tmp / "roll_exposure03.tiff"),
            ],
        )
        self.assertEqual(earlier.read_bytes(), before)

    def test_a_second_split_session_never_overwrites_the_first(self):
        """Issue #193: a second split session into the same folder and
        name keeps the first session's capture and crops untouched; its
        own capture and crops take the next free numbers."""
        self.install_scan_stub()
        window = self.make_window()
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])
        self.run_session(window)
        out = self.tmp
        first = {
            path.name: hashlib.md5(path.read_bytes()).hexdigest()
            for path in out.glob("roll_exposure*")
        }
        self.assertIn("roll_exposure01_splitsource.tiff", first)
        self.assertIn("roll_exposure02.tiff", first)

        self.run_session(window)  # the next strip, same output path

        self.assertEqual(
            self.scan_calls[1]["path"],
            str(out / "roll_exposure03_splitsource.tiff"),
        )
        self.assertEqual(
            self.routed[1],
            [str(out / "roll_exposure03.tiff"), str(out / "roll_exposure04.tiff")],
        )
        for name, digest in first.items():
            self.assertEqual(
                hashlib.md5((out / name).read_bytes()).hexdigest(), digest, name
            )

    def test_three_exposures_make_one_scan_over_the_union_box(self):
        self.install_scan_stub()
        window = self.make_window()
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES)

        self.run_session(window)

        # Exactly ONE scanner call, over the union of the three mm
        # boxes, at the session's settings, with capture 0/0.
        self.assertEqual(len(self.scan_calls), 1)
        call = self.scan_calls[0]
        self.assertAlmostEqual(call["area_mm"][0], 10.0)
        self.assertAlmostEqual(call["area_mm"][1], 10.0)
        self.assertAlmostEqual(call["area_mm"][2], 46.0)
        self.assertAlmostEqual(call["area_mm"][3], 50.0)
        self.assertEqual(call["brightness"], 0)
        self.assertEqual(call["contrast"], 0)
        self.assertEqual(call["resolution"], 254)

        # The union capture is KEPT next to the crops, named after the
        # first exposure's base — and never modified (originals rule).
        out = self.tmp
        splitsource = out / "roll_exposure01_splitsource.tiff"
        self.assertTrue(splitsource.is_file())
        self.assertEqual(
            hashlib.md5(splitsource.read_bytes()).hexdigest(), call["md5"]
        )
        for name in (
            "roll_exposure01.tiff",
            "roll_exposure02.tiff",
            "roll_exposure03.tiff",
        ):
            self.assertTrue((out / name).is_file(), name)
        self.assertEqual(
            self.routed,
            [
                [
                    str(out / "roll_exposure01.tiff"),
                    str(out / "roll_exposure02.tiff"),
                    str(out / "roll_exposure03.tiff"),
                ]
            ],
        )
        status = window._status_label.get_text()
        self.assertIn("one capture was split into 3 files", status)
        self.assertIn("multi-pass were not applied", status)

    def test_each_crop_carries_the_scan_time_and_the_capture_keeps_no_record(self):
        # Luz's #293 review (issue #116): each exposure's own crop gets the
        # time the single capture started; the kept _splitsource capture
        # is an intermediate and keeps no orphan record.
        self.install_scan_stub(record_like_scanner=True)
        window = self.make_window()
        gui_harness.toggle(
            gui_harness.find(
                window, "checkbox", preview_window_module.SPLIT_SCAN_LABEL
            ),
            True,
        )
        self.set_exposures(window, *self.THREE_BOXES)

        with mock.patch.object(
            metadata_module, "now_utc", return_value="2026-12-21T09:00:00+00:00"
        ):
            self.run_session(window)

        out = self.tmp
        for nn in (1, 2, 3):
            crop = out / f"roll_exposure{nn:02d}.tiff"
            loaded = metadata_module.load(metadata_module.meta_path(crop))
            self.assertEqual(loaded.captured_at, "2026-12-21T09:00:00+00:00")
        splitsource = out / "roll_exposure01_splitsource.tiff"
        self.assertTrue(splitsource.is_file())
        self.assertFalse(metadata_module.meta_path(splitsource).exists())
        self.assertEqual(
            sorted(p.name for p in out.glob("*.lumenosity.meta.json")),
            [f"roll_exposure0{nn}.tiff.lumenosity.meta.json" for nn in (1, 2, 3)],
        )

    # -- issue #334: the crops keep the scan's dpi -----------------------

    SCAN_DPI = (254.0, 254.0)

    def run_dpi_session(self, depth_id, dpi):
        """A split of two exposures (the first adjusted); real depth code."""
        self.install_scan_stub(dpi=dpi)
        window = self.make_window()
        window.set_scan_config({"depth_id": depth_id})
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])
        window._canvas.exposures[0]["levels"] = (0, 0.5, 255)
        self.run_session(window)
        return window

    def assert_split_files(self, expected, deep=True):
        """Every file of both exposures records ``expected`` (or none).

        ``deep=False`` leaves out the final 16/48/64-bit files: a source
        with no resolution gives those the converter's own default,
        which is not this issue's to change.
        """
        out = self.tmp
        names = [
            "roll_exposure01_splitsource.tiff",
            "roll_exposure01_capture8.tiff",
            "roll_exposure01_adjusted.tiff",
            "roll_exposure02_capture8.tiff",
        ]
        if deep:
            names += ["roll_exposure01.tiff", "roll_exposure02.tiff"]
        for name in names:
            self.assertTrue((out / name).is_file(), name)
            self.assertEqual(depth_module.recorded_dpi(out / name), expected, name)
        self.assertFalse((out / "roll_exposure02_adjusted.tiff").exists())

    def test_split_crops_adjusted_and_16_bit_files_record_the_scans_dpi(self):
        self.run_dpi_session("16-gray", self.SCAN_DPI)
        self.assertEqual(self.scan_calls[0]["resolution"], 254)
        self.assert_split_files(self.SCAN_DPI)

    @unittest.skipUnless(
        studio_depth.venv_available(), "filmscan venv (tifffile/numpy) not available"
    )
    def test_split_48_and_64_bit_outputs_record_the_scans_dpi(self):
        for depth_id in ("48-rgb", "64-rgba"):
            with self.subTest(depth=depth_id):
                for leftover in self.tmp.glob("roll_*"):
                    leftover.unlink()
                self.scan_calls.clear()
                self.run_dpi_session(depth_id, self.SCAN_DPI)
                self.assert_split_files(self.SCAN_DPI)

    def test_split_8_bit_crops_and_adjusted_file_record_the_scans_dpi(self):
        self.run_dpi_session("8", self.SCAN_DPI)
        out = self.tmp
        for name in (
            "roll_exposure01_splitsource.tiff",
            "roll_exposure01.tiff",
            "roll_exposure01_adjusted.tiff",
            "roll_exposure02.tiff",
        ):
            self.assertEqual(
                depth_module.recorded_dpi(out / name), self.SCAN_DPI, name
            )

    def test_a_capture_without_a_resolution_gives_files_without_one(self):
        self.run_dpi_session("16-gray", None)
        self.assert_split_files(None, deep=False)

    def test_crop_pixels_are_unchanged_and_the_capture_is_byte_identical(self):
        """Only the tags change: the same split without a dpi has the same pixels."""
        self.run_dpi_session("8", self.SCAN_DPI)
        splitsource = self.tmp / "roll_exposure01_splitsource.tiff"
        self.assertEqual(
            hashlib.md5(splitsource.read_bytes()).hexdigest(),
            self.scan_calls[0]["md5"],
        )
        with_dpi = {}
        for name in ("roll_exposure01.tiff", "roll_exposure02.tiff"):
            with Image.open(self.tmp / name) as im:
                with_dpi[name] = (im.size, im.tobytes())
        for leftover in self.tmp.glob("roll_*"):
            leftover.unlink()
        self.scan_calls.clear()
        self.run_dpi_session("8", None)
        for name, (size, pixels) in with_dpi.items():
            with Image.open(self.tmp / name) as im:
                self.assertEqual((im.size, im.tobytes()), (size, pixels), name)

    def test_crops_match_their_mm_boxes_within_one_pixel(self):
        self.install_scan_stub()
        window = self.make_window()
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES)

        self.run_session(window)

        origin = (10.0, 10.0)   # the union capture's mm origin
        for nn, (left, top, width, height) in enumerate(
            self.THREE_BOXES, start=1
        ):
            expected = (
                (left - origin[0]) * 254 / 25.4,
                (top - origin[1]) * 254 / 25.4,
                (left + width - origin[0]) * 254 / 25.4,
                (top + height - origin[1]) * 254 / 25.4,
            )
            actual = read_marker_crop(self.tmp / f"roll_exposure{nn:02d}.tiff")
            for got, want in zip(actual, expected):
                self.assertLessEqual(
                    abs(got - want),
                    1.0,
                    f"exposure {nn}: crop {actual} vs expected {expected}",
                )

    def test_split_uses_the_legacy_naming_seam(self):
        self.install_scan_stub()
        window = self.make_window(batch_name="")
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])

        self.run_session(window)

        out = self.tmp
        self.assertTrue((out / "roll_exposure01.tiff").is_file())
        self.assertTrue((out / "roll_exposure02.tiff").is_file())
        self.assertTrue((out / "roll_exposure01_splitsource.tiff").is_file())
        self.assertFalse((out / "roll").exists())

    def test_split_uses_the_batch_naming_seam(self):
        self.install_scan_stub()
        window = self.make_window(batch_name="Gig 2026")
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])

        self.run_session(window)

        folder = self.tmp / "Gig-2026"   # sanitised folder name
        self.assertTrue((folder / "Gig-2026_001.tiff").is_file())
        self.assertTrue((folder / "Gig-2026_002.tiff").is_file())
        self.assertTrue((folder / "Gig-2026_001_splitsource.tiff").is_file())
        self.assertEqual(
            self.scan_calls[0]["path"],
            str(folder / "Gig-2026_001_splitsource.tiff"),
        )

        # The persistent batch counter continues across sessions.
        second = self.make_window(batch_name="Gig 2026")
        second._split_check.set_active(True)
        self.set_exposures(second, self.THREE_BOXES[0])
        self.run_session(second)
        self.assertTrue((folder / "Gig-2026_003.tiff").is_file())
        self.assertTrue((folder / "Gig-2026_003_splitsource.tiff").is_file())

    def test_split_capture8_and_adjusted_follow_the_seam(self):
        self.install_scan_stub()
        self.install_convert_stub()
        window = self.make_window()
        window.set_scan_config({"depth_id": "16-gray"})
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])
        window._canvas.exposures[0]["levels"] = (0, 0.5, 255)

        self.run_session(window)

        out = self.tmp
        self.assertTrue((out / "roll_exposure01_capture8.tiff").is_file())
        self.assertTrue((out / "roll_exposure01_adjusted.tiff").is_file())
        self.assertTrue((out / "roll_exposure02_capture8.tiff").is_file())
        self.assertFalse((out / "roll_exposure02_adjusted.tiff").exists())
        self.assertEqual(
            self.convert_calls,
            [
                (
                    str(out / "roll_exposure01_adjusted.tiff"),
                    str(out / "roll_exposure01.tiff"),
                    "16-gray",
                ),
                (
                    str(out / "roll_exposure02_capture8.tiff"),
                    str(out / "roll_exposure02.tiff"),
                    "16-gray",
                ),
            ],
        )
        self.assertEqual(
            self.routed,
            [
                [
                    str(out / "roll_exposure01.tiff"),
                    str(out / "roll_exposure02.tiff"),
                ]
            ],
        )

    def test_split_ignores_stale_capture_settings_and_multipass(self):
        self.install_scan_stub()
        self.install_merge_stub()
        window = self.make_window()
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])
        for exposure in window._canvas.exposures:
            exposure["brightness"] = 25
            exposure["contrast"] = -10
            exposure["multipass"] = -40

        self.run_session(window)

        # Stale per-exposure values are hard-ignored: the ONE capture
        # is 0/0 and multi-pass never runs (no pass files, no merge).
        self.assertEqual(len(self.scan_calls), 1)
        self.assertEqual(self.scan_calls[0]["brightness"], 0)
        self.assertEqual(self.scan_calls[0]["contrast"], 0)
        self.assertEqual(self.merge_calls, [])
        out = self.tmp
        for name in (
            "roll_exposure01_p1.tiff",
            "roll_exposure01_p2.tiff",
            "roll_exposure02_p1.tiff",
            "roll_exposure02_p2.tiff",
        ):
            self.assertFalse((out / name).exists(), name)
        self.assertEqual(len(self.routed[0]), 2)

    def test_split_disables_capture_controls_and_restores_them(self):
        window = self.make_window()
        controls = (
            window._brightness_row,
            window._contrast_row,
            window._multi_switch,
        )
        # The option ships OFF: the controls are exactly as before.
        for widget in controls:
            self.assertTrue(widget.get_sensitive())

        window._split_check.set_active(True)
        self.assertIn(
            "cropped per exposure", window._split_check.get_tooltip_text()
        )
        self.assertIn("multi-pass", window._split_check.get_tooltip_text())
        for widget in controls:
            self.assertFalse(widget.get_sensitive(), widget)
        self.assertIn(
            "scanner capture settings",
            window._brightness_row.get_tooltip_text(),
        )
        self.assertIn(
            "scanner capture settings", window._contrast_row.get_tooltip_text()
        )
        self.assertIn(
            "several captures", window._multi_switch.get_tooltip_text()
        )

        # Turning the option off restores controls and tooltips.
        window._split_check.set_active(False)
        for widget in controls:
            self.assertTrue(widget.get_sensitive())
        self.assertEqual(
            window._brightness_row.get_tooltip_text(),
            "Brightness shift for this exposure, -100 to 100",
        )
        self.assertEqual(
            window._contrast_row.get_tooltip_text(),
            "Contrast shift for this exposure, -100 to 100",
        )
        self.assertIsNone(window._multi_switch.get_tooltip_text())

    def test_split_disables_the_extra_pass_offset_too(self):
        """The offset row is a multi-pass control: it greys out too.

        Regression guard for the load path: a stale multi-pass value
        must not re-enable the control while split mode is on.
        """
        window = self.make_window()
        self.set_exposures(window, self.THREE_BOXES[0])
        window._canvas.set_selected(0)

        # A multi-pass exposure: the offset row is normally sensitive.
        exposure = window._selected_exposure()
        self.assertIsNotNone(exposure)
        exposure["multipass"] = -55
        window._update_exposure_settings()
        self.assertTrue(window._offset_row.get_sensitive())

        window._split_check.set_active(True)
        self.assertFalse(window._offset_row.get_sensitive())
        self.assertIn(
            "several captures", window._offset_row.get_tooltip_text()
        )

        # Re-selecting the stale multi-pass exposure must not
        # re-enable the control while split mode is on.
        window._canvas.set_selected(0)
        window._update_exposure_settings()
        self.assertIsNotNone(exposure["multipass"])  # stale but ignored
        self.assertFalse(window._offset_row.get_sensitive())

        # Off again: the multipass-conditional state comes back.
        window._split_check.set_active(False)
        self.assertTrue(window._offset_row.get_sensitive())
        self.assertEqual(
            window._offset_row.get_tooltip_text(),
            "Extra-pass brightness offset, -100 to 100",
        )

    def test_split_greys_out_the_multisample_row(self):
        """Multi-sampling needs several captures — greyed in split mode."""
        window = self.make_window()
        row = window._multisample_row
        self.assertTrue(row.get_sensitive())

        window._split_check.set_active(True)
        self.assertFalse(row.get_sensitive())
        tooltip = row.get_tooltip_text()
        self.assertIn("needs several captures", tooltip)
        self.assertIn("one capture cannot be multi-sampled", tooltip)

        # Turning the option off restores the row and its tooltip.
        window._split_check.set_active(False)
        self.assertTrue(row.get_sensitive())
        self.assertIn("aligned and averaged", row.get_tooltip_text())

    def test_split_ignores_stale_multisample(self):
        """A stale multi-sampling value is hard-ignored in split mode."""
        self.install_scan_stub()
        average_calls = []

        def fake_average_passes(input_paths, output_path, mode="mean"):
            average_calls.append((list(input_paths), str(output_path), mode))
            shutil.copyfile(input_paths[0], output_path)
            return {
                "success": True,
                "error": None,
                "method": "stub",
                "report": {},
            }

        patcher = mock.patch.object(
            hdr_module, "average_passes", fake_average_passes
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        window = self.make_window()
        window._split_check.set_active(True)
        self.set_exposures(window, self.THREE_BOXES[0], self.THREE_BOXES[1])
        for exposure in window._canvas.exposures:
            exposure["multisample"] = 4

        self.run_session(window)

        # One capture, no pass files, no averaging — multi-sampling is
        # hard-ignored exactly like stale multi-pass values.
        self.assertEqual(len(self.scan_calls), 1)
        self.assertEqual(average_calls, [])
        out = self.tmp
        for name in (
            "roll_exposure01_p1.tiff",
            "roll_exposure01_p2.tiff",
            "roll_exposure02_p1.tiff",
        ):
            self.assertFalse((out / name).exists(), name)
        self.assertEqual(len(self.routed[0]), 2)

    def test_stop_before_the_capture_makes_no_scanner_call(self):
        self.install_scan_stub()
        window = self.make_window()
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES[:2])

        # The user presses Stop while the session computes the scan
        # area — i.e. strictly before the capture starts.
        real = preview_window_module.mm_to_scan_area_v2

        def stop_then_real(mm_box, bounds):
            window._stop_requested = True
            return real(mm_box, bounds)

        patcher = mock.patch.object(
            preview_window_module, "mm_to_scan_area_v2", stop_then_real
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.run_session(window)

        self.assertEqual(self.scan_calls, [])   # not one scanner call
        self.assertEqual(self.routed, [])
        self.assertFalse((self.tmp / "roll_exposure01_splitsource.tiff").exists())
        status = window._status_label.get_text()
        self.assertIn("No exposures were scanned", status)
        self.assertIn("stopped before the capture started", status)

    def test_stop_during_the_capture_still_splits_it(self):
        window = self.make_window()
        self.install_scan_stub(window=window, stop_during_capture=True)
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES)

        self.run_session(window)

        # The capture finished (hardware honesty) and every crop was
        # produced from it — crops are free.
        self.assertEqual(len(self.scan_calls), 1)
        out = self.tmp
        for name in (
            "roll_exposure01.tiff",
            "roll_exposure02.tiff",
            "roll_exposure03.tiff",
        ):
            self.assertTrue((out / name).is_file(), name)
        self.assertEqual(len(self.routed[0]), 3)
        status = window._status_label.get_text()
        self.assertIn("the capture completed and was split into 3 files", status)
        self.assertNotIn("stopped early", status)

    def test_the_splitsource_capture_is_never_modified_by_cropping(self):
        self.install_scan_stub()
        self.install_convert_stub()
        window = self.make_window()
        window.set_scan_config({"depth_id": "16-gray"})
        window._split_check.set_active(True)
        self.set_exposures(window, *self.THREE_BOXES)
        window._canvas.exposures[0]["levels"] = (10, 1.5, 250)
        window._canvas.exposures[0]["grain"] = 3

        self.run_session(window)

        # Crops + adjustments + depth conversion ran — the kept union
        # capture is byte-identical to what the scanner wrote.
        splitsource = self.tmp / "roll_exposure01_splitsource.tiff"
        self.assertTrue(splitsource.is_file())
        self.assertEqual(
            hashlib.md5(splitsource.read_bytes()).hexdigest(),
            self.scan_calls[0]["md5"],
        )

    def test_scan_and_archive_splits_once_and_archives_the_crops(self):
        engine = StubAdapter()
        patcher = mock.patch.object(
            preview_window_module, "get_all_adapters", lambda: [engine]
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.install_scan_stub()
        window = self.make_window(batch_name="Gig 2026")
        window._split_check.set_active(True)
        window._engine_dropdown.set_selected(1)   # the stub engine
        self.set_exposures(window, *self.THREE_BOXES[:2])

        window._scan_archive_button.emit("clicked")
        self.assertTrue(window._session_running)
        ok = wait_until(lambda: not window._session_running)
        self.assertTrue(ok, "the stubbed split archive never completed")

        self.assertEqual(len(self.scan_calls), 1)   # still ONE capture
        folder = self.tmp / "Gig-2026"
        for base in ("Gig-2026_001", "Gig-2026_002"):
            self.assertTrue((folder / f"{base}.tiff").is_file())
            archive = folder / "archive" / base
            self.assertTrue((archive / f"{base}.tiff").is_file())
            self.assertTrue((archive / f"{base}_positive.tiff").is_file())
        # The kept capture is not a scan output: never converted,
        # never archived.
        self.assertTrue((folder / "Gig-2026_001_splitsource.tiff").is_file())
        self.assertFalse((folder / "archive" / "Gig-2026_001_splitsource").exists())
        self.assertFalse(
            (folder / "converted" / "Gig-2026_001_splitsource_positive.tiff").exists()
        )
        self.assertIn("archived 2 scan(s)", window._status_label.get_text())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LayoutsWiringTests(_DisplayTestCase):
    """Saved frame layouts UI wiring (issue #102 / PAR-52).

    The toolbar's ``Layouts`` controls onto ``studio/layouts.py``:
    Save… records the exposures' mm boxes, Load replaces the exposures
    with the clamped frames (per-exposure settings reset by design),
    rename/delete refresh the dropdown, and every layout error lands
    in the status line — the app never crashes on a bad layout file.
    The built-in starter layouts share the dropdown (user layouts
    first, built-ins with a `` (built-in)`` suffix): they load like
    user layouts but can't be renamed or deleted, and saving under a
    built-in's name creates a normal user layout alongside it.
    """

    #: 254 dpi is exactly 10 px/mm, and the fake preview (2200x3000 px
    #: = 220x300 mm) covers the whole flatbed scan area (215.9x297.18
    #: mm), so the mm<->preview-px mapping is exact and the canvas px
    #: clamp never interferes with the layout frames.
    DPI = (254.0, 254.0)
    PREVIEW_SIZE = (2200, 3000)

    #: The nine built-in display labels, in dropdown order (issue #102).
    BUILT_IN_DISPLAY = [
        "Epson 35mm strip — lane 1 (built-in)",
        "Epson 35mm strip — lane 2 (built-in)",
        "Epson 120 6×6 — 3 frames (built-in)",
        "Epson 120 6×4.5 — 4 frames (built-in)",
        "Epson 120 6×7 — 3 frames (built-in)",
        "Epson 120 6×9 — 2 frames (built-in)",
        "Epson 4-up mounted slides (built-in)",
        "Lomo 35mm — sprockets (full-bleed) (built-in)",
        "Lomo 35mm — clean frames (built-in)",
    ]

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.layout_dir = self.tmp / "layouts"
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self):
        window = PreviewWindow(
            settings=Settings(path=self.tmp / "settings.json")
        )
        # The tests' seam: layouts live in a throwaway dir, never the
        # real ~/.config/lumenosity/layouts.
        window._layout_dir = self.layout_dir
        window._refresh_layouts_dropdown()
        self._windows.append(window)
        return window

    def make_preview(self, window):
        window._canvas.set_preview(None, self.PREVIEW_SIZE, self.DPI)

    def select_layout(self, window, display_name):
        """Select the dropdown entry displayed as ``display_name``."""
        model = window._layout_dropdown.get_model()
        for index in range(model.get_n_items()):
            if model.get_string(index) == display_name:
                window._layout_dropdown.set_selected(index)
                return
        raise AssertionError(f"no layout displayed as {display_name!r}")

    # -- Save… -----------------------------------------------------------

    def test_save_dialog_records_the_exposure_boxes(self):
        window = self.make_window()
        self.make_preview(window)
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))
        window._canvas.add_exposure_px((600.0, 100.0, 960.0, 340.0))

        # Build the real dialog (not presented — a presented-but-dead
        # dialog segfaults GTK's Wayland dispatch in the test harness)
        # and answer it exactly like the user would.
        dialog = window._open_layout_dialog("save")
        window._layout_name_entry.set_text("Holder A")
        window._layout_notes_entry.set_text("35 mm strip")
        window._on_layout_dialog_response(dialog, "save")

        path = self.layout_dir / "Holder-A.json"
        self.assertTrue(path.is_file())
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["source"], "Flatbed")
        self.assertEqual(payload["notes"], "35 mm strip")
        self.assertEqual(len(payload["frames"]), 2)
        for frame, exposure in zip(payload["frames"], window._canvas.exposures):
            for stored, mm in zip(frame, exposure["mm"]):
                self.assertAlmostEqual(stored, mm, delta=1e-6)
        self.assertEqual(
            window._status_label.get_text(),
            'Layout "Holder A" saved (2 exposure boxes).',
        )
        # The refresh keeps the previous selection (the default
        # built-in) and lists the new user layout first.
        self.assertEqual(
            window._selected_layout(), ("built-in", "Epson 35mm strip — lane 1")
        )
        self.assertEqual(window._layout_entries[0], ("user", "Holder A"))

    def test_save_clicked_opens_the_name_dialog(self):
        window = self.make_window()
        self.make_preview(window)
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))
        opened = []

        def fake_open(mode, initial=""):
            opened.append((mode, initial))
            return SimpleNamespace(present=lambda parent=None: None)

        window._open_layout_dialog = fake_open

        window._on_layout_save_clicked(None)

        self.assertEqual(opened, [("save", "")])

    def test_save_with_no_exposures_only_reports(self):
        window = self.make_window()
        self.make_preview(window)
        window._on_layout_save_clicked(None)
        self.assertEqual(
            window._status_label.get_text(),
            "Nothing to save — draw or detect exposure boxes first.",
        )
        self.assertIsNone(window._layout_dialog)
        self.assertEqual(list(self.layout_dir.glob("*.json")), [])

    # -- Load ------------------------------------------------------------

    def test_load_replaces_the_exposures_with_the_layout_frames(self):
        window = self.make_window()
        self.make_preview(window)
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))
        window._canvas.add_exposure_px((600.0, 100.0, 960.0, 340.0))
        window._save_layout_as("Holder A", "")
        window._canvas.set_exposures([])
        self.select_layout(window, "Holder A")

        window._on_layout_load_clicked(None)

        exposures = window._canvas.exposures
        self.assertEqual(len(exposures), 2)
        expected = ((10.0, 10.0, 36.0, 24.0), (60.0, 10.0, 36.0, 24.0))
        for exposure, frame in zip(exposures, expected):
            for value, want in zip(exposure["mm"], frame):
                self.assertAlmostEqual(value, want, places=4)
        # Layouts persist GEOMETRY only: runtime settings reset.
        self.assertEqual(exposures[0]["brightness"], 0)
        self.assertIsNone(exposures[0]["multipass"])
        self.assertEqual(
            window._status_label.get_text(),
            'Layout "Holder A" loaded — 2 exposure boxes '
            "(per-exposure settings reset).",
        )

    def test_load_without_a_preview_refuses_honestly(self):
        window = self.make_window()
        # No preview installed: there is no mm<->px mapping yet.
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))
        window._save_layout_as("Holder A", "")
        before = list(window._canvas.exposures)

        window._on_layout_load_clicked(None)

        self.assertEqual(window._canvas.exposures, before)
        self.assertIn("Load a preview first", window._status_label.get_text())

    def test_load_with_zero_dpi_refuses_honestly(self):
        window = self.make_window()
        self.make_preview(window)
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))
        window._save_layout_as("Holder A", "")
        window._canvas._dpi = (0.0, 0.0)  # no usable preview dpi
        before = list(window._canvas.exposures)

        window._on_layout_load_clicked(None)

        self.assertEqual(window._canvas.exposures, before)
        self.assertIn("Load a preview first", window._status_label.get_text())

    def test_load_clamps_frames_to_the_source_bounds(self):
        window = self.make_window()
        self.make_preview(window)
        # 200..218 mm — 2.1 mm past the flatbed's 215.9 mm edge.
        window._canvas.add_exposure_px((2000.0, 100.0, 2180.0, 340.0))
        window._save_layout_as("Wide", "")
        window._canvas.set_exposures([])
        self.select_layout(window, "Wide")

        window._on_layout_load_clicked(None)

        exposures = window._canvas.exposures
        self.assertEqual(len(exposures), 1)
        left, _top, width, _height = exposures[0]["mm"]
        self.assertAlmostEqual(left, 200.0, places=4)
        self.assertAlmostEqual(width, 15.9, places=4)
        self.assertLessEqual(
            left + width, acquire_module.PLATEN_MAX_X_MM + 1e-9
        )
        status = window._status_label.get_text()
        self.assertIn('Layout "Wide" loaded', status)
        self.assertIn("clamped to the scan area", status)

    # -- Rename… / Delete -------------------------------------------------

    def test_rename_and_delete_refresh_the_dropdown(self):
        window = self.make_window()
        self.make_preview(window)
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))
        window._save_layout_as("First", "")
        self.select_layout(window, "First")

        # The Rename… click asks for the new name (glue check with the
        # dialog seam stubbed); the real dialog is then answered the
        # same way WITHOUT presenting it (see the note in
        # test_save_dialog_records_the_exposure_boxes).
        opened = []

        def fake_open(mode, initial=""):
            opened.append((mode, initial))
            return SimpleNamespace(present=lambda parent=None: None)

        real_open = window._open_layout_dialog
        window._open_layout_dialog = fake_open
        window._on_layout_rename_clicked(None)
        window._open_layout_dialog = real_open
        self.assertEqual(opened, [("rename", "First")])

        dialog = real_open("rename", initial="First")
        window._layout_name_entry.set_text("Second")
        window._on_layout_dialog_response(dialog, "rename")
        self.assertFalse((self.layout_dir / "First.json").exists())
        self.assertTrue((self.layout_dir / "Second.json").is_file())
        self.assertEqual(window._selected_layout(), ("user", "Second"))
        self.assertIn(
            'Layout "First" renamed to "Second".',
            window._status_label.get_text(),
        )

        # Delete asks first (issue #255): Cancel keeps the layout ...
        window._on_layout_delete_clicked(None)
        dialog = harness.visible_dialog(window)
        self.assertEqual(dialog.get_heading(), 'Delete layout "Second"?')
        harness.respond(dialog, "Cancel")
        self.assertTrue((self.layout_dir / "Second.json").is_file())
        self.assertEqual(window._selected_layout(), ("user", "Second"))

        # ... and Delete removes it.
        window._on_layout_delete_clicked(None)
        harness.respond(harness.visible_dialog(window), "Delete")
        self.assertIsNone(harness.visible_dialog(window))
        self.assertEqual(
            window._status_label.get_text(), 'Layout "Second" deleted.'
        )
        # With the user layouts gone the dropdown falls back to the
        # first built-in — the list is never empty now (issue #102).
        self.assertEqual(
            window._selected_layout(), ("built-in", "Epson 35mm strip — lane 1")
        )
        self.assertEqual(list(self.layout_dir.glob("*.json")), [])

    # -- built-in layouts (issue #102 / PAR-52) ---------------------------

    def test_dropdown_lists_user_layouts_then_the_built_ins(self):
        window = self.make_window()
        self.make_preview(window)
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))
        window._save_layout_as("Zulu", "")
        window._save_layout_as("Alpha", "")

        model = window._layout_dropdown.get_model()
        shown = [model.get_string(i) for i in range(model.get_n_items())]
        self.assertEqual(shown, ["Alpha", "Zulu"] + self.BUILT_IN_DISPLAY)

    def test_loading_a_built_in_installs_its_exposure_boxes(self):
        window = self.make_window()
        self.make_preview(window)

        # A 6-frame strip layout, loaded exactly like a user layout.
        self.select_layout(window, "Epson 35mm strip — lane 1 (built-in)")
        window._on_layout_load_clicked(None)
        exposures = window._canvas.exposures
        self.assertEqual(len(exposures), 6)
        for k, exposure in enumerate(exposures):
            want = (1.92, 15.12 + k * 37.09, 24.82, 36.0)
            for value, expected in zip(exposure["mm"], want):
                self.assertAlmostEqual(value, expected, places=2)
        self.assertIn(
            'Layout "Epson 35mm strip — lane 1" loaded — 6 exposure boxes',
            window._status_label.get_text(),
        )

        # And a 3-frame 120 layout the same way.
        self.select_layout(window, "Epson 120 6×6 — 3 frames (built-in)")
        window._on_layout_load_clicked(None)
        exposures = window._canvas.exposures
        self.assertEqual(len(exposures), 3)
        for k, exposure in enumerate(exposures):
            want = (4.41, 23.18 + k * 59.0, 57.19, 56.0)
            for value, expected in zip(exposure["mm"], want):
                self.assertAlmostEqual(value, expected, places=2)

    def test_rename_and_delete_on_a_built_in_touch_nothing(self):
        window = self.make_window()
        self.select_layout(window, "Epson 35mm strip — lane 1 (built-in)")

        window._on_layout_rename_clicked(None)
        self.assertEqual(
            window._status_label.get_text(),
            "Built-in layouts can't be renamed or deleted — load it "
            "and use Save… to keep your own copy.",
        )
        self.assertIsNone(window._layout_dialog)

        window._on_layout_delete_clicked(None)
        self.assertEqual(
            window._status_label.get_text(),
            "Built-in layouts can't be renamed or deleted — load it "
            "and use Save… to keep your own copy.",
        )
        # No file ops at all: nothing was written or removed.
        self.assertEqual(list(self.layout_dir.glob("*")), [])

    def test_saving_under_a_built_in_name_keeps_both_entries(self):
        window = self.make_window()
        self.make_preview(window)
        window._canvas.add_exposure_px((100.0, 100.0, 460.0, 340.0))

        window._save_layout_as("Lomo 35mm — sprockets (full-bleed)", "")

        self.assertTrue(
            (self.layout_dir / "Lomo-35mm-sprockets-full-bleed.json").is_file()
        )
        model = window._layout_dropdown.get_model()
        shown = [model.get_string(i) for i in range(model.get_n_items())]
        # The user copy comes first; the built-in keeps its suffix.
        self.assertEqual(shown[0], "Lomo 35mm — sprockets (full-bleed)")
        self.assertIn("Lomo 35mm — sprockets (full-bleed) (built-in)", shown)


class RecipeSidecarScanTests(_DisplayTestCase):
    """Issue #74: scans leave recipe sidecars; Save/Load in the Preview window."""

    setUp = ScanSessionTests.setUp
    tearDown = ScanSessionTests.tearDown
    install_scan_stub = ScanSessionTests.install_scan_stub
    install_convert_stub = ScanSessionTests.install_convert_stub
    make_window = ScanSessionTests.make_window
    add_exposure = ScanSessionTests.add_exposure
    run_session = ScanSessionTests.run_session

    def scan_with_adjustments(self):
        """One stubbed scan of an exposure with three adjustments."""
        self.install_scan_stub()
        window = self.make_window()
        self.add_exposure(
            window, (0, 0, 100, 100), levels=(10, 1.5, 250), sharpen=1.0, heal=True
        )
        self.run_session(window)
        return window

    def test_scan_with_adjustments_leaves_sidecar_that_reloads_equal(self):
        window = self.scan_with_adjustments()
        capture = self.tmp / "roll_exposure01.tiff"
        self.assertTrue((self.tmp / "roll_exposure01.tiff.lumenosity.json").is_file())
        got = recipe_module.load_sidecar(capture)
        expected = recipe_module.exposure_to_recipe(
            window._canvas.exposures[0],
            source=recipe_module.source_from_file(capture),
        )
        self.assertEqual(got["status"], "loaded")
        self.assertEqual(got["recipe"].to_dict(), expected.to_dict())

    def test_capture_byte_identical_with_sidecar(self):
        self.scan_with_adjustments()
        capture = self.tmp / "roll_exposure01.tiff"
        self.assertEqual(
            hashlib.md5(capture.read_bytes()).hexdigest(),
            self.scan_calls[0]["md5"],
        )

    def test_adjusted_tiff_description_names_recipe_hash(self):
        self.scan_with_adjustments()
        adjusted = self.tmp / "roll_exposure01_adjusted.tiff"
        with Image.open(adjusted) as im:
            description = im.tag_v2.get(270)
        wanted = recipe_module.load_sidecar(self.tmp / "roll_exposure01.tiff")["hash"]
        self.assertIn(f"sha256:{wanted}", description)

    def test_no_adjustments_no_sidecar(self):
        self.install_scan_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100))
        self.run_session(window)
        # No settings file under either name (issue #420).
        self.assertEqual(
            list(self.tmp.glob("*.lumenosity.json")) + list(self.tmp.glob("*.densilume.json")), []
        )

    def test_stale_sidecar_left_alone_and_scan_takes_next_name(self):
        """Issue #193: a leftover sidecar owns its name, so the session
        never writes over it; the scan takes the next free number."""
        stale = recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"levels": (10, 1.4, 240)}),
            self.tmp / "roll_exposure01.tiff",
        )
        before = stale.read_bytes()
        self.install_scan_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100))
        self.run_session(window)
        self.assertEqual(stale.read_bytes(), before)
        self.assertEqual(
            self.scan_calls[0]["path"], str(self.tmp / "roll_exposure02.tiff")
        )
        self.assertEqual(list(self.tmp.glob("roll_exposure02*.json")), [])

    def test_stale_sidecar_rewritten_without_ops(self):
        """Issue #74's guard, called directly: a capture written over an
        old name never keeps a sidecar describing the previous capture,
        even with no adjustments to record."""
        from studio import jobs as jobs_module

        capture = write_frame_tiff(self.tmp / "roll_exposure01.tiff")
        recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"levels": (10, 1.4, 240)}),
            capture,
        )
        sidecar, error = jobs_module.write_adjusted_outputs(
            default_exposure(),
            str(capture),
            None,
            str(self.tmp / "roll_exposure01_adjusted.tiff"),
            [],
        )
        self.assertIsNone(error)
        got = recipe_module.load_sidecar(capture)
        self.assertEqual(got["status"], "loaded")
        self.assertEqual(got["recipe"].ops, [])
        self.assertFalse((self.tmp / "roll_exposure01_adjusted.tiff").exists())

    def test_deep_output_sidecar_beside_capture8(self):
        self.install_scan_stub()
        self.install_convert_stub()
        window = self.make_window()
        window.set_scan_config(
            {
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "16",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        self.add_exposure(window, (0, 0, 100, 100), sharpen=1.0)
        self.run_session(window)
        self.assertTrue(
            (self.tmp / "roll_exposure01_capture8.tiff.lumenosity.json").is_file()
        )
        self.assertEqual(
            recipe_module.load_sidecar(self.tmp / "roll_exposure01.tiff")["status"],
            "loaded",
        )

    def test_capture_path_recorded_and_save_enabled(self):
        self.install_scan_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100))
        self.run_session(window)
        window._canvas.set_selected(0)
        self.assertEqual(
            window._canvas.exposures[0].get("capture_path"),
            str(self.tmp / "roll_exposure01.tiff"),
        )
        self.assertTrue(window._save_recipe_button.get_sensitive())

    def test_save_settings_writes_sidecar(self):
        self.install_scan_stub()
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100))
        self.run_session(window)
        window._canvas.set_selected(0)
        capture = self.tmp / "roll_exposure01.tiff"
        before = capture.read_bytes()
        window._canvas.exposures[0]["sharpen"] = 2.0
        window._on_save_recipe(None)
        got = recipe_module.load_sidecar(capture)
        sharpen_ops = [op for op in got["recipe"].ops if op["op"] == "sharpen"]
        self.assertEqual(len(sharpen_ops), 1)
        self.assertEqual(sharpen_ops[0]["amount"], 2.0)
        self.assertEqual(capture.read_bytes(), before)

    def test_apply_saved_settings_restores_exposure(self):
        tiff = self.tmp / "saved.tiff"
        Image.new("RGB", (8, 8), (1, 2, 3)).save(tiff, format="TIFF")
        recipe_module.save_sidecar(
            recipe_module.exposure_to_recipe({"levels": (10, 1.4, 240)}), tiff
        )
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100))
        window._canvas.set_selected(0)
        toasts = []
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window.apply_saved_settings(str(tiff))
        self.assertEqual(window._canvas.exposures[0]["levels"], (10, 1.4, 240))
        self.assertTrue(toasts[0].startswith("Settings loaded from"), toasts)

    def test_apply_saved_settings_corrupt_falls_back(self):
        tiff = self.tmp / "saved.tiff"
        Image.new("RGB", (8, 8), (1, 2, 3)).save(tiff, format="TIFF")
        recipe_module.sidecar_path(tiff).write_text("{bad", encoding="utf-8")
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100), sharpen=3.0)
        window._canvas.set_selected(0)
        toasts = []
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window.apply_saved_settings(str(tiff))
        self.assertEqual(window._canvas.exposures[0]["sharpen"], 0.0)
        self.assertIn("could not be read — using defaults", toasts[0])

    def test_apply_saved_settings_missing_falls_back(self):
        tiff = self.tmp / "saved.tiff"
        Image.new("RGB", (8, 8), (1, 2, 3)).save(tiff, format="TIFF")
        window = self.make_window()
        self.add_exposure(window, (0, 0, 100, 100))
        window._canvas.set_selected(0)
        toasts = []
        with mock.patch.object(window, "show_toast", toasts.append, create=True):
            window.apply_saved_settings(str(tiff))
        self.assertTrue(toasts[0].startswith("No saved settings for"), toasts)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class LivePreviewTests(_DisplayTestCase):
    """Issue #73: panel changes render live into the canvas overlay.

    ``studio.render.render_proxy`` is faked (a recording side effect,
    a different colour per call) and ``preview_window_module.
    pil_to_texture`` maps a result to ``("tex", pixel)`` so the
    overlay can be identified. No scanner, no real converter.
    """

    COLOURS = [(30, 60, 90), (120, 40, 200), (10, 200, 60)]

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.strip = build_strip(self.tmp / "preview.tiff")
        self._windows = []
        self.render_calls = []   # recipe ops of every fake render call
        self.render_hook = None  # optional callable(index) inside a call
        stub_scanner_probes(self)  # this class pumps the main loop
        for patch in (
            mock.patch(
                "studio.render.render_proxy", side_effect=self._fake_render
            ),
            mock.patch.object(
                preview_window_module,
                "pil_to_texture",
                lambda im: ("tex", im.getpixel((0, 0))),
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def tearDown(self):
        for window in self._windows:
            window._live.cancel()  # never let a timer outlive the test
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _fake_render(self, image, recipe_obj):
        index = len(self.render_calls)
        self.render_calls.append(recipe_obj.to_dict()["ops"])
        if self.render_hook is not None:
            self.render_hook(index)
        colour = self.COLOURS[index % len(self.COLOURS)]
        return Image.new("RGB", image.size, colour)

    def make_window(self):
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        return window

    def make_result(self):
        with Image.open(self.strip) as im:
            width, height = im.size
        return {
            "output_path": str(self.strip),
            "width": width,
            "height": height,
            "dpi": (PREVIEW_DPI, PREVIEW_DPI),
            "requested_mm": (0.0, 0.0, 215.9, 297.18),
        }

    def loaded_window(self):
        """A show_preview'd window with exposure 0 selected."""
        window = self.make_window()
        window.show_preview(self.make_result())
        if not window._canvas.exposures:
            window._on_add_exposure(None)
        window._canvas.set_selected(0)
        return window

    def wait_overlay_colour(self, window, colour, timeout=10.0):
        return wait_until(
            lambda: window._canvas.get_overlay() is not None
            and window._canvas.get_overlay()[0][1] == colour,
            timeout=timeout,
        )

    def test_panel_change_gives_one_debounced_render_with_the_current_recipe(self):
        window = self.loaded_window()
        sharpen = window._adjust_panel.tools["sharpen"].row
        sharpen.set_value(1.0)
        sharpen.set_value(2.0)
        sharpen.set_value(3.0)  # no pumping between: ONE debounce window
        self.assertTrue(wait_until(lambda: self.render_calls))
        wait_until(lambda: False, timeout=0.3)  # pump 300 ms more
        self.assertEqual(len(self.render_calls), 1)
        # New sharpening starts brightness-only (#98, River's option A).
        self.assertEqual(
            self.render_calls[0],
            [{"op": "sharpen", "v": 1, "amount": 3.0, "mode": "luminance"}],
        )

    def test_stale_result_is_discarded(self):
        first_started = threading.Event()
        release_first = threading.Event()
        self.addCleanup(release_first.set)

        def hook(index):
            if index == 0:
                first_started.set()
                release_first.wait(5.0)

        self.render_hook = hook
        window = self.loaded_window()
        sharpen = window._adjust_panel.tools["sharpen"].row
        sharpen.set_value(1.0)
        self.assertTrue(wait_until(first_started.is_set), "render 1 never started")
        sharpen.set_value(2.0)  # a second request while render 1 runs
        release_first.set()
        self.assertTrue(
            self.wait_overlay_colour(window, self.COLOURS[1]),
            "the second render's overlay never appeared",
        )
        self.assertEqual(window._live.dropped, 1)
        self.assertEqual(len(self.render_calls), 2)

    def test_before_after_toggles_the_displayed_image(self):
        from gi.repository import Gdk

        from studio.ui.preview_canvas import compare_layout

        window = self.loaded_window()
        window._adjust_panel.tools["sharpen"].row.set_value(2.0)
        self.assertTrue(
            self.wait_overlay_colour(window, self.COLOURS[0]),
            "the first live render never appeared",
        )
        self.assertEqual(window._canvas.get_compare_mode(), "after")
        self.assertIsNotNone(window._canvas.get_overlay())

        handled = window._on_key_pressed(
            None, Gdk.KEY_backslash, 0, Gdk.ModifierType(0)
        )
        self.assertTrue(handled)
        self.assertEqual(window._canvas.get_compare_mode(), "before")

        handled = window._on_key_pressed(
            None, Gdk.KEY_backslash, 0, Gdk.ModifierType(0)
        )
        self.assertTrue(handled)
        self.assertEqual(window._canvas.get_compare_mode(), "after")

        window._compare_buttons["split"].set_active(True)
        self.assertEqual(window._canvas.get_compare_mode(), "split")

        # "before" draws nothing: the layout is None; "after" is the
        # whole box.
        box = window._canvas.get_overlay()[1]
        zoom, pan = window._canvas._zoom, window._canvas._pan
        self.assertIsNone(compare_layout(box, zoom, pan, "before"))
        layout = compare_layout(box, zoom, pan, "after")
        self.assertEqual(layout["clip"], layout["image"])

    def test_identity_recipe_clears_the_overlay_without_rendering(self):
        window = self.loaded_window()
        sharpen = window._adjust_panel.tools["sharpen"].row
        sharpen.set_value(2.5)
        self.assertTrue(self.wait_overlay_colour(window, self.COLOURS[0]))
        calls_before = len(self.render_calls)

        sharpen.set_value(0)  # identity: no ops -> clear, no render
        self.assertTrue(
            wait_until(lambda: window._canvas.get_overlay() is None),
            "the overlay was not cleared for the identity recipe",
        )
        wait_until(lambda: False, timeout=0.3)
        self.assertEqual(len(self.render_calls), calls_before)

    def test_panel_values_reach_the_scan_path(self):
        window = self.loaded_window()
        window._adjust_panel.tools["sharpen"].row.set_value(2.5)
        self.assertEqual(
            adjustment_steps(window._canvas.exposures[0]), ["sharpen"]
        )

    def test_pick_white_balance_updates_panel_and_exposure(self):
        window = self.loaded_window()
        window._on_pick(10.0, 20.0)
        window._on_use_wb(None)
        exposure = window._canvas.exposures[0]
        self.assertIsNotNone(exposure["wb_gains"])
        subtitle = window._adjust_panel.tools["neutral"].row.get_subtitle()
        self.assertIn("R", subtitle)
        self.assertIn("stored on Exposure 1", window._status_label.get_text())

    def test_live_preview_never_modifies_the_preview_tiff(self):
        window = self.loaded_window()
        before = hashlib.sha256(self.strip.read_bytes()).hexdigest()
        window._adjust_panel.tools["sharpen"].row.set_value(2.5)
        self.assertTrue(self.wait_overlay_colour(window, self.COLOURS[0]))
        after = hashlib.sha256(self.strip.read_bytes()).hexdigest()
        self.assertEqual(before, after)

    def test_render_error_is_reported_honestly(self):
        def boom(image, recipe_obj):
            raise ValueError("boom")

        with mock.patch("studio.render.render_proxy", side_effect=boom):
            window = self.loaded_window()
            window._adjust_panel.tools["sharpen"].row.set_value(2.5)
            self.assertTrue(
                wait_until(
                    lambda: "Live preview failed: boom"
                    in window._status_label.get_text()
                ),
                f"status was {window._status_label.get_text()!r}",
            )
            self.assertIsNone(window._canvas.get_overlay())


if __name__ == "__main__":
    unittest.main()
