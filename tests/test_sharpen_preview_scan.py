"""Issue #98, option A — Preview-window scans carry all of sharpening.

River decided on 2026-12-22 (option A, PR #307): a scan from the Preview
window applies sharpening's radius, threshold and ``Brightness only``
(``mode: "luminance"``), not just the amount. The detail travels in the
exposure's ``extra_ops`` exactly as per-channel levels have since #158
(``recipe.exposure_extra_ops`` / ``recipe.with_extra_ops``):

- the exposure keeps the amount in its ``sharpen`` key and a ``sharpen``
  extra op holding only the detail (amount 0, never read);
- ``Load Settings`` no longer names the detail as not applied, and
  ``Save Settings`` names the detail it keeps from the existing file,
  as it names per-channel levels (Luz's PR #307 review);
- new sharpening in the window starts brightness-only, as in the Edit
  pane (this replaces River's 2026-12-21 all-channel start).

An amount-only exposure carries no extra ops, so its scan keeps the
legacy one-op-at-a-time path and today's bytes
(``tests/test_exposure_golden.py`` is untouched).

Layers, all with the scanner stubbed (``studio.acquire`` is patched; no
test touches the real V550):

1. ``SharpenExtraOpsTests`` (headless) — the recipe helpers.
2. ``SharpenScanJobsTests`` (headless) — ``jobs.run_exposure``.
3. ``WindowSharpenTests`` (GTK) — the window's start, the exposure,
   Scan Selected Exposures against the Edit pane's render, and the
   Load/Save Settings toasts.

Run from the repo root:

    python3 -m unittest tests.test_sharpen_preview_scan -v
"""

import copy
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageFilter

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.acquire as acquire_module  # noqa: E402
from studio import adjust, edit_io, jobs, render  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402
from tests.test_scan_full_recipe import (  # noqa: E402
    GTK_AVAILABLE,
    _WindowCase,
    legacy_exposure,
    make_scratch_dir,
    md5,
    pixels,
)

if GTK_AVAILABLE:
    import studio.ui.preview_window as preview_window_module

#: The Print preset (River, 2026-12-21: amount 1.5, radius 2.0,
#: threshold 2, brightness only) as the Sharpen tool writes it: radius
#: 2.0 is v1's, so the tool leaves it out.
PRINT_OP = {"op": "sharpen", "v": 1, "amount": 1.5, "threshold": 2, "mode": "luminance"}

#: What an exposure keeps in ``extra_ops`` for ``PRINT_OP``: the detail
#: on an amount-0 op (the exposure's ``sharpen`` key holds the amount).
PRINT_EXTRA = {"op": "sharpen", "v": 1, "amount": 0.0, "threshold": 2, "mode": "luminance"}

#: A settings file's sharpening with every detail key set.
DETAIL_OP = {
    "op": "sharpen", "v": 1, "amount": 1.5, "radius": 1.0, "threshold": 2,
    "mode": "luminance",
}
DETAIL_EXTRA = dict(DETAIL_OP, amount=0.0)

#: Detail saved in the Edit pane: a narrow radius, brightness only.
NARROW_DETAIL = {"radius": 1.0, "mode": "luminance"}

#: Save Settings to Capture's toast when the existing file's radius,
#: threshold and brightness-only are all kept (Luz's PR #307 review).
SAVED_KEEPING_ALL_DETAIL = (
    "Settings saved beside roll_exposure01.tiff — kept from the existing "
    "settings: sharpen radius, threshold and brightness-only"
)


def textured_image(size):
    """Coloured edges and fine texture: sharpening visibly changes it."""
    width, height = size
    image = Image.new("RGB", size, (150, 40, 30))
    image.paste(Image.new("RGB", (width // 2, height), (90, 170, 220)), (width // 2, 0))
    for x in range(0, width, 6):
        image.paste((240, 230, 200), (x, 0, x + 2, height // 3))
    return image.filter(ImageFilter.GaussianBlur(1.0))


class TexturedScanStub:
    """``acquire.scan_frame`` stubbed: writes ``textured_image``, records the md5."""

    def install_scan_stub(self):
        self.scan_calls = []

        def fake_scan_frame(output_path, area_mm, brightness=0, device=None,
                            resolution=400, source="Flatbed", film_type=None,
                            timeout=600, *, contrast=0):
            _left, _top, width, height = area_mm
            size = (
                max(8, int(round(float(width) * resolution / 25.4))),
                max(8, int(round(float(height) * resolution / 25.4))),
            )
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            textured_image(size).save(output_path, format="TIFF")
            self.scan_calls.append({"path": str(output_path), "md5": md5(output_path)})
            return {"exit_code": 0, "output_path": str(output_path)}

        def no_multi_frame_scans(*args, **kwargs):
            raise AssertionError("scan_frames is not expected in these tests")

        for name, stub in (("scan_frame", fake_scan_frame),
                           ("scan_frames", no_multi_frame_scans)):
            patcher = mock.patch.object(acquire_module, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)


# --- 1. the recipe helpers ---------------------------------------------------


class SharpenExtraOpsTests(unittest.TestCase):
    """``recipe.exposure_extra_ops`` / ``with_extra_ops`` carry the detail."""

    def test_extra_ops_carry_the_detail(self):
        whole = recipe_module.Recipe(ops=[DETAIL_OP])
        self.assertEqual(recipe_module.exposure_extra_ops(whole), [DETAIL_EXTRA])
        values = recipe_module.exposure_settings_from_recipe(
            recipe_module.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.5}])
        )
        self.assertEqual(values["sharpen"], 1.5)

    def test_the_full_recipe_puts_the_detail_back(self):
        exposure = legacy_exposure(sharpen=1.5, extra_ops=[dict(DETAIL_EXTRA)])
        self.assertEqual(
            recipe_module.exposure_full_recipe(exposure).ops, [DETAIL_OP]
        )
        self.assertEqual(jobs.adjustment_steps(exposure), ["sharpen"])

    def test_detail_without_an_amount_has_nothing_to_sharpen(self):
        """Amount 0 means no sharpen op, so the detail has nothing to go on."""
        exposure = legacy_exposure(sharpen=0.0, extra_ops=[dict(DETAIL_EXTRA)])
        self.assertEqual(recipe_module.exposure_full_recipe(exposure).ops, [])
        self.assertEqual(jobs.adjustment_steps(exposure), [])

    def test_an_extra_op_never_holds_the_amount(self):
        """Guard: the exposure's ``sharpen`` key holds the amount."""
        for bad in (
            [{"op": "sharpen", "v": 1, "amount": 1.5, "radius": 1.0}],
            [{"op": "sharpen", "v": 1, "amount": 1.5}],
        ):
            with self.subTest(extra=bad):
                with self.assertRaises(ValueError):
                    recipe_module.exposure_full_recipe(
                        legacy_exposure(sharpen=1.5, extra_ops=bad)
                    )

    def test_amount_only_settings_keep_todays_bytes(self):
        """Guard: an amount-only exposure has no extra ops and makes the v1 call."""
        amount_only = recipe_module.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 1.5}])
        self.assertEqual(recipe_module.exposure_extra_ops(amount_only), [])
        image = textured_image((64, 48))
        exposure = legacy_exposure(sharpen=1.5)
        got, steps = jobs.apply_exposure_adjustments(image, exposure)
        self.assertEqual(steps, ["sharpen"])
        self.assertEqual(got.tobytes(), adjust.unsharp_mask(image, amount=1.5).tobytes())

    def test_inputs_are_never_mutated(self):
        whole = recipe_module.Recipe(ops=[DETAIL_OP])
        before = whole.to_dict()
        extra = recipe_module.exposure_extra_ops(whole)
        extra[0]["radius"] = 9.0
        exposure = legacy_exposure(sharpen=1.5, extra_ops=[dict(DETAIL_EXTRA)])
        frozen = copy.deepcopy(exposure)
        recipe_module.exposure_full_recipe(exposure).ops[0]["radius"] = 7.0
        self.assertEqual(whole.to_dict(), before)
        self.assertEqual(exposure, frozen)


# --- 2. the GTK-free scan path ----------------------------------------------


class SharpenScanJobsTests(TexturedScanStub, unittest.TestCase):
    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.install_scan_stub()

    def test_a_scan_applies_the_detail(self):
        exposure = legacy_exposure(sharpen=1.5, extra_ops=[dict(DETAIL_EXTRA)])
        result = jobs.run_exposure(exposure, str(self.tmp), "cap", {"depth": "8"})
        self.assertTrue(result["ok"], result["error"])
        capture = self.tmp / "cap.tiff"
        saved = recipe_module.load_sidecar(capture)["recipe"]
        self.assertEqual(saved.ops, [DETAIL_OP])
        expected = self.tmp / "expected.tiff"
        self.assertTrue(render.render_file(capture, saved, expected)["success"])
        self.assertEqual(pixels(result["adjusted"]), pixels(expected))
        # Not vacuous: the amount alone gives a different file.
        jobs.run_exposure(legacy_exposure(sharpen=1.5), str(self.tmp), "plain", {"depth": "8"})
        self.assertNotEqual(
            pixels(result["adjusted"]), pixels(self.tmp / "plain_adjusted.tiff")
        )
        self.assertEqual(md5(capture), self.scan_calls[0]["md5"])


# --- 3. the Preview window (GTK) ----------------------------------------------


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class WindowSharpenTests(TexturedScanStub, _WindowCase):
    def setUp(self):
        super().setUp()
        self.window = self.make_window(boxes=((0, 0, 200, 150), (300, 0, 500, 150)))
        self.tool = self.window._adjust_panel.tools["sharpen"]
        self.capture = self.tmp / "roll_exposure01.tiff"

    def choose_preset(self, name):
        from studio.ui.tools import sharpen_tool

        with mock.patch.object(self.window, "_request_live_preview"):
            self.tool.preset_row.set_selected(sharpen_tool.PRESET_NAMES.index(name))

    def saved_sharpen(self):
        loaded = recipe_module.load_sidecar(self.capture)
        self.assertEqual(loaded["status"], "loaded")
        return next(op for op in loaded["recipe"].ops if op["op"] == "sharpen")

    def save(self):
        toasts = []
        with mock.patch.object(self.window, "show_toast", toasts.append, create=True):
            self.window._on_save_recipe(None)
        return toasts

    def edit_pane_sets(self, **detail):
        """The capture's sidecar gains sharpen detail, as the Edit pane would save it."""
        saved = recipe_module.load_sidecar(self.capture)["recipe"]
        ops = [dict(op, **detail) if op["op"] == "sharpen" else op for op in saved.ops]
        recipe_module.save_sidecar(
            recipe_module.Recipe(ops=ops, source=saved.source, output=saved.output),
            self.capture,
        )

    def test_new_sharpening_starts_brightness_only(self):
        self.assertTrue(self.tool.luminance_switch.get_active())
        with mock.patch.object(self.window, "_request_live_preview"):
            self.tool.row.set_value(1.0)
        exposure = self.window._canvas.exposures[0]
        self.assertEqual(exposure["sharpen"], 1.0)
        self.assertEqual(
            exposure["extra_ops"],
            [{"op": "sharpen", "v": 1, "amount": 0.0, "mode": "luminance"}],
        )

    def test_the_exposure_and_a_reselection_keep_the_detail(self):
        self.choose_preset("Print")
        exposure = self.window._canvas.exposures[0]
        self.assertEqual(exposure["sharpen"], 1.5)
        self.assertEqual(exposure["extra_ops"], [PRINT_EXTRA])
        self.window._canvas.set_selected(1)
        self.window._canvas.set_selected(0)
        self.assertEqual(self.window._adjust_panel.get_recipe().ops, [PRINT_OP])

    def test_a_scan_matches_the_edit_panes_render(self):
        """Scan Selected Exposures gives exactly the Edit pane's render."""
        self.choose_preset("Print")
        self.run_session(self.window)
        adjusted = self.tmp / "roll_exposure01_adjusted.tiff"
        self.assertEqual(self.saved_sharpen(), PRINT_OP)
        edited = edit_io.save_edit(self.capture, recipe_module.Recipe(ops=[PRINT_OP]))
        self.assertTrue(edited["ok"], edited["message"])
        self.assertEqual(pixels(adjusted), pixels(edited["render"]))
        self.assertEqual(md5(self.capture), self.scan_calls[0]["md5"])

    def test_old_amount_only_settings_scan_byte_identically(self):
        """Guard: an amount-only sidecar loads with no extra ops and scans as v1."""
        source = self.tmp / "old.tiff"
        textured_image((50, 40)).save(source)
        recipe_module.save_sidecar(
            recipe_module.Recipe(ops=[{"op": "sharpen", "v": 1, "amount": 2.0}]), source
        )
        with mock.patch.object(self.window, "show_toast", create=True), \
                mock.patch.object(self.window, "_request_live_preview"):
            self.window.apply_saved_settings(str(source))
        exposure = self.window._canvas.exposures[0]
        self.assertEqual(exposure["extra_ops"], [])
        image = textured_image((80, 60))
        got, _steps = jobs.apply_exposure_adjustments(image, exposure)
        self.assertEqual(got.tobytes(), adjust.unsharp_mask(image, amount=2.0).tobytes())

    def test_load_settings_applies_the_detail_and_does_not_call_it_unapplied(self):
        source = self.tmp / "edited.tiff"
        textured_image((50, 40)).save(source)
        recipe_module.save_sidecar(recipe_module.Recipe(ops=[PRINT_OP]), source)
        toasts = []
        with mock.patch.object(self.window, "show_toast", toasts.append, create=True), \
                mock.patch.object(self.window, "_request_live_preview"):
            self.window.apply_saved_settings(str(source))
        self.assertEqual(toasts, ["Settings loaded from edited.tiff"])
        self.assertEqual(self.window._canvas.exposures[0]["extra_ops"], [PRINT_EXTRA])
        self.assertEqual(self.window._adjust_panel.get_recipe().ops, [PRINT_OP])

    def test_save_keeps_edit_pane_detail_and_names_it(self):
        """Detail the window never showed is kept (#245 assumption 5), and
        the toast names it, as it names per-channel levels (Luz's PR #307
        review, with her values: radius 5, threshold 0, brightness-only)."""
        # An amount-only paste (copied from an older file): no detail shown.
        self.paste(self.window, {"op": "sharpen", "v": 1, "amount": 2.0})
        self.run_session(self.window)
        self.edit_pane_sets(radius=5.0, threshold=0, mode="luminance")
        # The panel shows v1's radius 2, threshold 3 and all channels.
        self.assertEqual(
            self.window._adjust_panel.get_recipe().ops,
            [{"op": "sharpen", "v": 1, "amount": 2.0}],
        )
        toasts = self.save()
        self.assertEqual(toasts, [SAVED_KEEPING_ALL_DETAIL])
        self.assertEqual(
            self.saved_sharpen(),
            {"op": "sharpen", "v": 1, "amount": 2.0, "radius": 5.0, "threshold": 0,
             "mode": "luminance"},
        )

    def test_the_save_toast_names_only_the_detail_it_keeps(self):
        """The window showed Print's threshold and brightness-only, so only
        the radius set afterwards in the Edit pane is kept and named."""
        self.choose_preset("Print")
        self.run_session(self.window)
        self.edit_pane_sets(**NARROW_DETAIL)
        toasts = self.save()
        self.assertEqual(
            toasts,
            ["Settings saved beside roll_exposure01.tiff — kept from the existing "
             "settings: sharpen radius"],
        )
        self.assertEqual(self.saved_sharpen(), dict(PRINT_OP, radius=1.0))

    def test_v1_values_spelled_out_in_a_file_are_kept_but_not_named(self):
        """Guard: a kept radius 2 or all-channel mode is what the panel shows
        already, so naming it would say nothing (and "rgb" is never called
        brightness-only)."""
        self.paste(self.window, {"op": "sharpen", "v": 1, "amount": 2.0})
        self.run_session(self.window)
        self.edit_pane_sets(radius=2.0, mode="rgb")
        toasts = self.save()
        self.assertEqual(toasts, ["Settings saved beside roll_exposure01.tiff"])
        self.assertEqual(
            self.saved_sharpen(),
            {"op": "sharpen", "v": 1, "amount": 2.0, "radius": 2.0, "mode": "rgb"},
        )

    def test_detail_reset_in_the_window_is_not_saved_back(self):
        """The window showed Print's detail; set back to v1's, it stays v1's."""
        self.choose_preset("Print")
        self.run_session(self.window)
        with mock.patch.object(self.window, "_request_live_preview"):
            self.tool.threshold_row.set_value(3)
            self.tool.luminance_switch.set_active(False)
        self.assertEqual(
            self.window._adjust_panel.get_recipe().ops,
            [{"op": "sharpen", "v": 1, "amount": 1.5}],
        )
        toasts = self.save()
        self.assertEqual(self.saved_sharpen(), {"op": "sharpen", "v": 1, "amount": 1.5})
        self.assertEqual(toasts, ["Settings saved beside roll_exposure01.tiff"])

    def test_the_load_toast_never_names_sharpening(self):
        """Scans apply the detail (option A), so Load Settings never lists it
        as not applied (the kept part of the save toast is tested above)."""
        self.assertEqual(
            preview_window_module._dropped_tool_labels(recipe_module.Recipe(ops=[PRINT_OP])),
            [],
        )


if __name__ == "__main__":
    unittest.main()
