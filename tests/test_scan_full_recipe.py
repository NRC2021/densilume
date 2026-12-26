"""Issue #158 — Preview-window scans apply every tool the preview shows.

Before this issue an exposure dict held only the six original software
settings (Smart Heal, white balance, film look, levels, grain, sharpen).
The Preview window's Adjustments panel could already show a curve or
per-channel levels, and the live preview rendered them, but a scan
applied only the six, and the panel dropped the rest whenever it was
rebuilt from the exposure: on another selection, a 1 px nudge or resize
of the box, a click on the already-selected box, Load Settings from
Capture and the end of every scan session.

An exposure now keeps the rest in ``"extra_ops"``
(``recipe.exposure_extra_ops``), the panel is rebuilt from the whole
recipe (``recipe.exposure_full_recipe``), and every scan path renders
that whole recipe through ``jobs.apply_exposure_adjustments`` and
records it in the sidecar.

Layers, all with the scanner stubbed (a hard project constraint — no
test may ever touch the real V550; ``studio.acquire`` is patched):

1. ``FullRecipeHelperTests`` (headless) — the pure helpers: no extra ops
   is exactly ``exposure_to_recipe``; a recipe splits into the six
   settings plus extra ops and merges back unchanged; R/G/B levels over
   an identity master; extra ops never hold one of the six; inputs are
   never mutated.

2. ``ScanJobsFullRecipeTests`` (headless) — ``jobs.run_exposure`` and
   ``jobs.run_jobs`` (Scan Jobs): the ``_adjusted`` file equals
   ``render.render_file`` of the sidecar's recipe on the capture, the
   sidecar holds the whole recipe, a legacy-only exposure keeps the
   one-op-at-a-time path, a queued job keeps its extra ops, and the
   capture stays byte-identical.

3. ``PanelKeepsExtraOpsTests`` (GTK) — a curve and per-channel levels
   survive every trigger named in the issue and its comments.

4. ``PreviewScanPathTests`` (GTK) — Scan Selected Exposures, Test Scan,
   "Scan once, split into exposures" and Add to Scan Jobs all apply
   the whole recipe.

5. ``SaveAfterScanTests`` (GTK) — the scan's sidecar now holds the curve
   and the per-channel levels, so Save Settings to Capture must not
   bring them back from it once the window has reset them; ops the
   window has no tool for (retouch strokes) are still kept and named.

Issue: https://github.com/NRC2021/densilume/issues/158

Run from the repo root:

    python3 -m unittest tests.test_scan_full_recipe -v
"""

import copy
import hashlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.acquire as acquire_module  # noqa: E402
from studio import jobs, render  # noqa: E402
from studio import recipe as recipe_module  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

HEALTHY_SCANNER = SimpleNamespace(
    device_name="epkowa:interpreter:001:041",
    model="Epson Perfection V550 Photo",
)

#: A non-legacy op: a gentle master S-curve (issue #78).
CURVES_OP = {
    "op": "curves",
    "v": 1,
    "master": [[0, 0], [64, 40], [192, 220], [255, 255]],
}

#: Levels with a master triple and a red override (issue #77).
LEVELS_RED_OP = {
    "op": "levels", "v": 1, "black": 10, "mid": 1.2, "white": 245,
    "r": [30, 1.0, 220],
}

#: A registered op that never travels to another image (decision D4).
RETOUCH_OP = {
    "op": "retouch",
    "v": 1,
    "strokes": [
        {"mode": "heal", "points": [[0.5, 0.5]], "radius": 0.02, "hardness": 0.5}
    ],
}

SHARPEN_OP = {"op": "sharpen", "v": 1, "amount": 1.5}

#: What an exposure keeps in ``extra_ops`` for levels (with red) + curves
#: + sharpen: the red override on an identity master, and the curve.
#: Written out literally, so the scan tests below exercise the old code's
#: scan path too (and show it ignoring them), not just a missing helper.
EXTRA_OPS = [
    {"op": "levels", "v": 1, "black": 0, "mid": 1.0, "white": 255,
     "r": [30, 1.0, 220]},
    CURVES_OP,
]


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="scan-full-recipe-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def gradient_image(size=(64, 48)):
    """A deterministic RGB gradient: every tool visibly changes it."""
    width, height = size
    image = Image.new("RGB", size)
    image.putdata(
        [
            (
                x * 255 // max(width - 1, 1),
                y * 255 // max(height - 1, 1),
                (x * 3 + y * 5) % 256,
            )
            for y in range(height)
            for x in range(width)
        ]
    )
    return image


def legacy_exposure(**values):
    """An exposure dict as ``PreviewCanvas.make_exposure`` builds it."""
    exposure = {
        "px": (0.0, 0.0, 100.0, 100.0),
        "mm": (0.0, 0.0, 12.7, 12.7),
        "checked": True,
        "brightness": 0,
        "contrast": 0,
        "multipass": None,
        "levels": (0, 1.0, 255),
        "profile": None,
        "sharpen": 0.0,
        "grain": 0,
        "heal": False,
        "heal_sensitivity": 50,
        "wb_gains": None,
        "extra_ops": [],
    }
    exposure.update(values)
    return exposure


def full_exposure():
    """An exposure whose recipe is levels (with red) + curves + sharpen."""
    whole = recipe_module.Recipe(ops=[LEVELS_RED_OP, CURVES_OP, SHARPEN_OP])
    return legacy_exposure(
        levels=(10, 1.2, 245),
        sharpen=1.5,
        extra_ops=copy.deepcopy(EXTRA_OPS),
    ), whole


def pixels(path):
    """A file's decoded pixels: mode, size and the SHA-256 of the bytes.

    A digest rather than the bytes keeps a failure message readable.
    """
    with Image.open(path) as image:
        image.load()
        return image.mode, image.size, hashlib.sha256(image.tobytes()).hexdigest()


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


class ScanStubMixin:
    """``acquire.scan_frame`` stubbed: writes a gradient, records the md5."""

    def install_scan_stub(self):
        self.scan_calls = []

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
            _left, _top, width, height = area_mm
            size = (
                max(8, int(round(float(width) * resolution / 25.4))),
                max(8, int(round(float(height) * resolution / 25.4))),
            )
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            gradient_image(size).save(output_path, format="TIFF")
            self.scan_calls.append(
                {"path": str(output_path), "md5": md5(output_path)}
            )
            return {"exit_code": 0, "output_path": str(output_path)}

        def no_multi_frame_scans(*args, **kwargs):
            raise AssertionError("scan_frames is not expected in these tests")

        for name, stub in (
            ("scan_frame", fake_scan_frame),
            ("scan_frames", no_multi_frame_scans),
        ):
            patcher = mock.patch.object(acquire_module, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

    def assert_adjusted_is_the_render_of_its_sidecar(self, capture, adjusted):
        """The ``_adjusted`` file IS ``render_file`` of the sidecar recipe."""
        loaded = recipe_module.load_sidecar(capture)
        self.assertEqual(loaded["status"], "loaded")
        expected = Path(self.tmp) / "expected" / (Path(adjusted).name)
        result = render.render_file(capture, loaded["recipe"], expected)
        self.assertTrue(result["success"], result["error"])
        self.assertEqual(pixels(adjusted), pixels(expected))
        self.assertEqual(md5(adjusted), md5(expected))  # the very same file
        return loaded["recipe"]


# --- 1. the pure helpers ---------------------------------------------------


class FullRecipeHelperTests(unittest.TestCase):
    """``recipe.exposure_extra_ops`` / ``with_extra_ops`` / ``exposure_full_recipe``."""

    def test_no_extra_ops_is_exactly_exposure_to_recipe(self):
        for exposure in (
            legacy_exposure(levels=(10, 1.4, 240), sharpen=2.0),
            {key: value for key, value in legacy_exposure(grain=3).items()
             if key != "extra_ops"},   # an older dict without the key
        ):
            with self.subTest(keys=sorted(exposure)):
                self.assertEqual(
                    recipe_module.exposure_full_recipe(exposure).to_dict(),
                    recipe_module.exposure_to_recipe(exposure).to_dict(),
                )

    def test_a_recipe_splits_and_merges_back_unchanged(self):
        exposure, whole = full_exposure()
        # The six settings keep the master levels and sharpen; the rest
        # is the red override on an identity master, and the curve.
        self.assertEqual(
            recipe_module.exposure_extra_ops(whole),
            recipe_module.Recipe(ops=EXTRA_OPS).ops,
        )
        self.assertEqual(
            recipe_module.exposure_full_recipe(exposure).to_dict(), whole.to_dict()
        )

    def test_channel_levels_over_an_identity_master(self):
        only_red = recipe_module.Recipe(
            ops=[{"op": "levels", "v": 1, "r": [30, 1.0, 220]}]
        )
        exposure = legacy_exposure(
            extra_ops=recipe_module.exposure_extra_ops(only_red)
        )
        full = recipe_module.exposure_full_recipe(exposure)
        self.assertEqual(full.to_dict(), only_red.to_dict())
        self.assertEqual(
            jobs.adjustment_steps(exposure), ["levels"]
        )

    def test_extra_ops_never_hold_the_six_settings(self):
        for bad in ([SHARPEN_OP], [{"op": "curves", "v": 9}], ["curves"]):
            with self.subTest(extra=bad):
                with self.assertRaises(ValueError):
                    recipe_module.exposure_full_recipe(legacy_exposure(extra_ops=bad))
        with self.assertRaises(ValueError):
            recipe_module.exposure_extra_ops({"ops": []})

    def test_inputs_are_never_mutated(self):
        exposure, whole = full_exposure()
        before_exposure = copy.deepcopy(exposure)
        before_whole = whole.to_dict()
        extra = recipe_module.exposure_extra_ops(whole)
        extra[1]["master"].append([255, 255])  # mutate the result only
        full = recipe_module.exposure_full_recipe(exposure)
        full.ops[0]["r"][0] = 99
        self.assertEqual(exposure, before_exposure)
        self.assertEqual(whole.to_dict(), before_whole)

    def test_steps_list_every_tool(self):
        exposure, _whole = full_exposure()
        self.assertEqual(
            jobs.adjustment_steps(exposure), ["levels", "curves", "sharpen"]
        )


# --- 2. jobs.py: run_exposure and Scan Jobs ----------------------------------


class ScanJobsFullRecipeTests(ScanStubMixin, unittest.TestCase):
    """The GTK-free scan path every window and Scan Jobs share."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.install_scan_stub()

    def test_a_scan_renders_the_whole_recipe(self):
        exposure, whole = full_exposure()
        result = jobs.run_exposure(exposure, str(self.tmp), "cap", {"depth": "8"})
        self.assertTrue(result["ok"], result["error"])

        capture = self.tmp / "cap.tiff"
        adjusted = Path(result["adjusted"])
        self.assertEqual(adjusted.name, "cap_adjusted.tiff")
        saved = self.assert_adjusted_is_the_render_of_its_sidecar(capture, adjusted)
        # The sidecar holds the WHOLE recipe, curve and red levels too.
        self.assertEqual(saved.ops, whole.ops)
        self.assertIn("adjustments: levels, curves, sharpen", result["summary"])
        # Originals are sacred: the capture is what the scanner wrote.
        self.assertEqual(md5(capture), self.scan_calls[0]["md5"])

    def test_the_curve_changes_the_scan(self):
        """Guard against a vacuous match: without the curve it differs."""
        exposure, _whole = full_exposure()
        jobs.run_exposure(exposure, str(self.tmp), "with", {"depth": "8"})
        jobs.run_exposure(
            dict(exposure, extra_ops=[]), str(self.tmp), "without", {"depth": "8"}
        )
        self.assertNotEqual(
            pixels(self.tmp / "with_adjusted.tiff"),
            pixels(self.tmp / "without_adjusted.tiff"),
        )

    def test_a_legacy_only_exposure_keeps_the_one_op_at_a_time_path(self):
        """Byte-identical to today: each legacy op still renders alone.

        ``tests/test_exposure_golden.py`` pins this path against the
        frozen pre-recipe code for dicts without the key; this checks
        that an exposure carrying an empty ``extra_ops`` (as every new
        one does) takes that same path.
        """
        exposure = legacy_exposure(
            levels=(12, 1.3, 240), wb_gains=(1.1, 1.0, 0.9), grain=2, sharpen=1.0
        )
        image = gradient_image()
        expected = image
        expected_steps = []
        for op in recipe_module.exposure_to_recipe(exposure).ops:
            expected, steps = render.render(expected, recipe_module.Recipe(ops=[op]))
            expected_steps.extend(steps)
        got, got_steps = jobs.apply_exposure_adjustments(image, exposure)
        self.assertEqual(got_steps, expected_steps)
        self.assertTrue(got.tobytes() == expected.tobytes(), "not byte-identical")
        without_key = {k: v for k, v in exposure.items() if k != "extra_ops"}
        old, _ = jobs.apply_exposure_adjustments(image, without_key)
        self.assertTrue(got.tobytes() == old.tobytes(), "not byte-identical")

    def test_a_queued_job_keeps_and_applies_the_extra_ops(self):
        exposure, whole = full_exposure()
        job = jobs.ScanJob(name="roll", exposures=[exposure], output={"dir": str(self.tmp)})
        # A snapshot: a later edit in the window never reaches the job.
        exposure["extra_ops"] = []
        self.assertEqual(job.exposures[0]["extra_ops"], EXTRA_OPS)

        results = jobs.run_jobs([job])

        self.assertTrue(results[0]["ok"], results[0]["error"])
        capture = self.tmp / "roll_exposure01.tiff"
        saved = self.assert_adjusted_is_the_render_of_its_sidecar(
            capture, results[0]["adjusted"]
        )
        self.assertEqual(saved.ops, whole.ops)
        self.assertEqual(md5(capture), self.scan_calls[0]["md5"])


# --- 3 and 4. the Preview window (GTK) ---------------------------------------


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
    import studio.ui.preview_window as preview_window_module
    import studio.ui.scan_page as scan_module
    from studio.settings import Settings
    from studio.ui.preview_window import PreviewWindow


def wait_until(predicate, timeout=10.0):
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


class _WindowCase(ScanStubMixin, unittest.TestCase):
    """A Preview window over a 600x300 px preview at 254 dpi (10 px/mm)."""

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            from gi.repository import Gtk
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI tests")

    def setUp(self):
        self.tmp = make_scratch_dir()
        self._windows = []
        # House rule: a test that pumps the main loop stubs the probe.
        probe = mock.patch.object(
            scan_module, "list_scanners", lambda timeout=30: [HEALTHY_SCANNER]
        )
        probe.start()
        self.addCleanup(probe.stop)
        self.install_scan_stub()

    def tearDown(self):
        wait_until(lambda: False, timeout=0.1)
        for window in self._windows:
            live = getattr(window, "_live", None)
            if live is not None:
                live.cancel()  # never let a timer outlive the test
            window.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self, boxes=((0, 0, 200, 150), (300, 0, 500, 150))):
        window = PreviewWindow(settings=Settings(path=self.tmp / "settings.json"))
        self._windows.append(window)
        window.set_scan_config(
            {
                "resolution": 254,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        window._canvas.set_preview(None, (600, 300), (254.0, 254.0))
        for box in boxes:
            window._canvas.add_exposure_px(box)
        window._canvas.set_selected(0)
        return window

    def paste(self, window, *ops):
        """The Copy/Paste/Presets toolbar's path into the panel (issue #75)."""
        with mock.patch.object(window, "_request_live_preview"):
            window._on_toolbar_set_recipe(recipe_module.Recipe(ops=list(ops)))

    def panel_ops(self, window):
        return {op["op"]: op for op in window._adjust_panel.get_recipe().ops}

    def assert_panel_keeps_the_extra_ops(self, window, label):
        shown = self.panel_ops(window)
        self.assertIn("curves", shown, label)
        self.assertEqual(shown["curves"]["master"], CURVES_OP["master"], label)
        self.assertEqual(shown["levels"]["r"], [30, 1.0, 220], label)
        self.assertEqual(shown["levels"]["black"], 10, label)
        self.assertIn("sharpen", shown, label)

    def run_session(self, window):
        window._scan_exposures_button.emit("clicked")
        self.assertTrue(window._session_running)
        self.assertTrue(
            wait_until(lambda: not window._session_running),
            "the stubbed exposure session never completed",
        )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PanelKeepsExtraOpsTests(_WindowCase):
    """Every trigger from the issue and its comments keeps the extra ops."""

    def setUp(self):
        super().setUp()
        self.window = self.make_window()
        self.paste(self.window, LEVELS_RED_OP, CURVES_OP, SHARPEN_OP)
        self.assert_panel_keeps_the_extra_ops(self.window, "after the paste")

    def test_the_exposure_holds_the_whole_recipe(self):
        exposure = self.window._canvas.exposures[0]
        self.assertEqual(
            recipe_module.exposure_full_recipe(exposure).to_dict(),
            self.window._adjust_panel.get_recipe().to_dict(),
        )

    def test_selecting_another_exposure_and_back(self):
        self.window._canvas.set_selected(1)
        self.assertNotIn("curves", self.panel_ops(self.window))  # its own recipe
        self.window._canvas.set_selected(0)
        self.assert_panel_keeps_the_extra_ops(self.window, "after reselecting")

    def test_a_one_px_nudge_and_resize_of_the_box(self):
        self.window._canvas.move_exposure(0, 1, 0)
        self.assert_panel_keeps_the_extra_ops(self.window, "after a 1 px move")
        x0, y0, x1, y1 = self.window._canvas.exposures[0]["px"]
        self.window._canvas.resize_exposure(0, "se", (x1 + 1, y1 + 1))
        self.assert_panel_keeps_the_extra_ops(self.window, "after a 1 px resize")

    def test_clicking_the_already_selected_box_again(self):
        self.window._canvas.set_selected(0)
        self.assert_panel_keeps_the_extra_ops(self.window, "after a re-click")

    def test_a_slider_move_keeps_them_too(self):
        with mock.patch.object(self.window, "_request_live_preview"):
            self.window._adjust_panel.tools["sharpen"].row.set_value(2.0)
        self.window._canvas.set_selected(1)
        self.window._canvas.set_selected(0)
        self.assert_panel_keeps_the_extra_ops(self.window, "after a slider move")
        self.assertEqual(self.panel_ops(self.window)["sharpen"]["amount"], 2.0)

    def test_the_end_of_a_scan_then_save_settings_writes_them(self):
        """River's 2026-12-10 acceptance: scan, then Save Settings to Capture."""
        self.run_session(self.window)
        self.assert_panel_keeps_the_extra_ops(self.window, "after the scan")
        capture = self.tmp / "roll_exposure01.tiff"
        self.assertEqual(
            self.window._canvas.exposures[0]["capture_path"], str(capture)
        )
        toasts = []
        with mock.patch.object(self.window, "show_toast", toasts.append, create=True):
            self.window._on_save_recipe(None)
        saved = {op["op"]: op for op in recipe_module.load_sidecar(capture)["recipe"].ops}
        self.assertEqual(saved["curves"]["master"], CURVES_OP["master"])
        self.assertEqual(saved["levels"]["r"], [30, 1.0, 220])
        self.assertEqual(toasts, ["Settings saved beside roll_exposure01.tiff"])
        self.assertEqual(md5(capture), self.scan_calls[0]["md5"])

    def test_load_settings_brings_the_tools_and_leaves_strokes_out(self):
        other = self.tmp / "other.tiff"
        gradient_image().save(other, format="TIFF")
        before = other.read_bytes()
        recipe_module.save_sidecar(
            recipe_module.Recipe(
                ops=[RETOUCH_OP, LEVELS_RED_OP, CURVES_OP, SHARPEN_OP]
            ),
            other,
        )
        self.window._canvas.set_selected(1)  # a fresh exposure
        toasts = []
        with mock.patch.object(self.window, "show_toast", toasts.append, create=True):
            self.window.apply_saved_settings(str(other))

        self.assert_panel_keeps_the_extra_ops(self.window, "after Load Settings")
        exposure = self.window._canvas.exposures[1]
        self.assertEqual(exposure["levels"], (10, 1.2, 245))
        self.assertEqual(
            [op["op"] for op in exposure["extra_ops"]], ["levels", "curves"]
        )
        # Strokes never travel to another image (decision D4).
        self.assertNotIn("retouch", self.panel_ops(self.window))
        self.assertEqual(
            toasts,
            [
                preview_window_module.SETTINGS_LOADED_PARTIAL.format(
                    name="other.tiff", tools="retouch"
                )
            ],
        )
        # ... and the loaded tools survive the next rebuild too.
        self.window._canvas.move_exposure(1, 1, 0)
        self.assert_panel_keeps_the_extra_ops(self.window, "after load + nudge")
        self.assertEqual(other.read_bytes(), before)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewScanPathTests(_WindowCase):
    """Scan Selected, Test Scan, split scans and Scan Jobs: one path."""

    def make_curved_window(self, boxes=((0, 0, 200, 150),)):
        window = self.make_window(boxes=boxes)
        for index in range(len(boxes)):
            window._canvas.set_selected(index)
            self.paste(window, LEVELS_RED_OP, CURVES_OP, SHARPEN_OP)
        window._canvas.set_selected(0)
        return window

    def test_scan_selected_exposures_renders_the_whole_recipe(self):
        window = self.make_curved_window()
        self.run_session(window)

        capture = self.tmp / "roll_exposure01.tiff"
        adjusted = self.tmp / "roll_exposure01_adjusted.tiff"
        saved = self.assert_adjusted_is_the_render_of_its_sidecar(capture, adjusted)
        self.assertEqual(
            [op["op"] for op in saved.ops], ["levels", "curves", "sharpen"]
        )
        self.assertEqual(saved.ops[0]["r"], [30, 1.0, 220])
        self.assertIn("curves", window._status_label.get_text())
        self.assertEqual(md5(capture), self.scan_calls[0]["md5"])

    def test_test_scan_renders_the_whole_recipe(self):
        window = self.make_curved_window()
        capture = self.tmp / "test_scan_capture.tiff"
        result = self.tmp / "scan_test.tiff"
        with mock.patch.object(
            preview_window_module, "TEST_SCAN_CAPTURE", capture
        ), mock.patch.object(preview_window_module, "TEST_SCAN_RESULT", result):
            window._test_scan_button.emit("clicked")
            self.assertTrue(
                wait_until(lambda: not window._test_running),
                "the stubbed test scan never completed",
            )
        # What the panel (and so the live preview) shows.
        whole = window._adjust_panel.get_recipe()
        self.assertIn("curves", [op["op"] for op in whole.ops])
        with Image.open(capture) as image:
            expected, _steps = render.render(image, whole)
            expected_digest = hashlib.sha256(expected.tobytes()).hexdigest()
        self.assertEqual(pixels(result)[2], expected_digest)
        self.assertEqual(md5(capture), self.scan_calls[0]["md5"])

    def test_a_split_scan_renders_the_whole_recipe(self):
        window = self.make_curved_window(
            boxes=((100, 100, 300, 250), (400, 100, 550, 250))
        )
        window._split_check.set_active(True)
        self.run_session(window)

        self.assertEqual(len(self.scan_calls), 1)  # one capture, split
        for nn in (1, 2):
            with self.subTest(exposure=nn):
                crop = self.tmp / f"roll_exposure{nn:02d}.tiff"
                adjusted = self.tmp / f"roll_exposure{nn:02d}_adjusted.tiff"
                saved = self.assert_adjusted_is_the_render_of_its_sidecar(
                    crop, adjusted
                )
                self.assertIn("curves", [op["op"] for op in saved.ops])
        splitsource = self.tmp / "roll_exposure01_splitsource.tiff"
        self.assertEqual(md5(splitsource), self.scan_calls[0]["md5"])

    def test_add_to_scan_jobs_keeps_the_extra_ops(self):
        from gi.repository import Gtk

        class FakeRoot(Gtk.Window):
            def __init__(self):
                super().__init__()
                self.jobs = []

            def add_scan_job(self, job):
                self.jobs.append(job)

        root = FakeRoot()
        self._windows.append(root)
        window = self.make_curved_window()
        window.set_transient_for(root)
        window._add_to_scan_jobs_button.emit("clicked")

        self.assertEqual(len(root.jobs), 1)
        results = jobs.run_jobs(root.jobs)
        self.assertTrue(results[0]["ok"], results[0]["error"])
        capture = self.tmp / "roll_exposure01.tiff"
        saved = self.assert_adjusted_is_the_render_of_its_sidecar(
            capture, results[0]["adjusted"]
        )
        # The queued job scanned exactly what the panel shows.
        self.assertEqual(saved.ops, window._adjust_panel.get_recipe().ops)


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SaveAfterScanTests(_WindowCase):
    """Save Settings to Capture keeps only what the window has no tool for."""

    def setUp(self):
        super().setUp()
        self.window = self.make_window(boxes=((0, 0, 200, 150),))
        self.paste(self.window, LEVELS_RED_OP, CURVES_OP, SHARPEN_OP)
        self.run_session(self.window)
        self.capture = self.tmp / "roll_exposure01.tiff"
        scanned = self.saved_ops()
        # The scan's own sidecar holds the curve and the red levels.
        self.assertEqual(scanned["curves"]["master"], CURVES_OP["master"])
        self.assertEqual(scanned["levels"]["r"], [30, 1.0, 220])

    def saved_ops(self):
        loaded = recipe_module.load_sidecar(self.capture)
        self.assertEqual(loaded["status"], "loaded")
        return {op["op"]: op for op in loaded["recipe"].ops}

    def save(self):
        toasts = []
        with mock.patch.object(self.window, "show_toast", toasts.append, create=True):
            self.window._on_save_recipe(None)
        return toasts

    def reset_curve(self):
        """The Curves card's `Linear` preset on Master (the only curve set)."""
        with mock.patch.object(self.window, "_request_live_preview"):
            self.window._adjust_panel.tools["curves"].preset_dropdown.set_selected(1)
        self.assertNotIn("curves", self.panel_ops(self.window))

    def reset_red_levels(self):
        """Tick `Use master levels` for Red again."""
        levels_tool = self.window._adjust_panel.tools["levels"]
        with mock.patch.object(self.window, "_request_live_preview"):
            levels_tool.channel_rows["red"]["use_master"].set_active(True)
        self.assertIsNone(self.panel_ops(self.window)["levels"].get("r"))

    def test_a_curve_reset_after_the_scan_is_not_saved_back(self):
        self.reset_curve()
        toasts = self.save()
        saved = self.saved_ops()
        self.assertNotIn("curves", saved)
        self.assertEqual(saved["levels"]["r"], [30, 1.0, 220])  # untouched
        self.assertEqual(toasts, ["Settings saved beside roll_exposure01.tiff"])
        self.assertEqual(md5(self.capture), self.scan_calls[0]["md5"])

    def test_channel_levels_reset_after_the_scan_are_not_saved_back(self):
        self.reset_red_levels()
        toasts = self.save()
        saved = self.saved_ops()
        self.assertIsNone(saved["levels"].get("r"))
        self.assertEqual(saved["levels"]["black"], 10)  # the master stays
        self.assertEqual(saved["curves"]["master"], CURVES_OP["master"])
        self.assertEqual(toasts, ["Settings saved beside roll_exposure01.tiff"])

    def test_retouch_strokes_in_the_sidecar_are_still_kept_and_named(self):
        """Strokes painted in the Edit pane: the window has no tool for them."""
        edited = recipe_module.load_sidecar(self.capture)["recipe"]
        recipe_module.save_sidecar(
            recipe_module.Recipe(
                ops=[RETOUCH_OP] + edited.ops,
                source=edited.source,
                output=edited.output,
            ),
            self.capture,
        )
        self.reset_curve()
        toasts = self.save()
        saved = self.saved_ops()
        self.assertEqual(
            saved["retouch"], recipe_module.Recipe(ops=[RETOUCH_OP]).ops[0]
        )
        self.assertNotIn("curves", saved)
        self.assertEqual(
            toasts,
            [
                preview_window_module.SETTINGS_SAVED_KEPT.format(
                    name="roll_exposure01.tiff", tools="retouch"
                )
            ],
        )
        self.assertEqual(md5(self.capture), self.scan_calls[0]["md5"])



@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class SaveKeepsWhatTheWindowNeverShowedTests(_WindowCase):
    """#245 assumption 5 (River, 2026-12-21): never delete what wasn't shown.

    The exposure was scanned with Sharpen only. A curve or per-channel
    levels added to its settings file afterwards in the Edit pane were
    never shown by this window, so Save Settings to Capture keeps them
    and names them in the toast. A tool the window did show and that was
    then reset is still dropped (issue #158).
    """

    def setUp(self):
        super().setUp()
        self.window = self.make_window(boxes=((0, 0, 200, 150),))
        self.paste(self.window, SHARPEN_OP)
        self.run_session(self.window)
        self.capture = self.tmp / "roll_exposure01.tiff"

    def edit_pane_adds(self, *extra):
        """Write ``extra`` into the capture's sidecar, as the Edit pane would."""
        from studio.ops import CANONICAL_ORDER

        edited = recipe_module.load_sidecar(self.capture)["recipe"]
        ops = sorted(
            list(edited.ops) + [dict(op) for op in extra],
            key=lambda op: CANONICAL_ORDER.index(op["op"]),
        )
        recipe_module.save_sidecar(
            recipe_module.Recipe(ops=ops, source=edited.source, output=edited.output),
            self.capture,
        )

    def saved_ops(self):
        loaded = recipe_module.load_sidecar(self.capture)
        self.assertEqual(loaded["status"], "loaded")
        return {op["op"]: op for op in loaded["recipe"].ops}

    def save(self):
        toasts = []
        with mock.patch.object(self.window, "show_toast", toasts.append, create=True):
            self.window._on_save_recipe(None)
        return toasts

    def kept_toast(self, tools):
        return preview_window_module.SETTINGS_SAVED_KEPT.format(
            name="roll_exposure01.tiff", tools=tools
        )

    def test_an_edit_pane_curve_is_kept_and_named(self):
        self.edit_pane_adds(CURVES_OP)
        toasts = self.save()
        saved = self.saved_ops()
        self.assertEqual(saved["curves"]["master"], CURVES_OP["master"])
        self.assertEqual(saved["sharpen"]["amount"], SHARPEN_OP["amount"])
        label = preview_window_module._dropped_tool_labels(
            recipe_module.Recipe(ops=[CURVES_OP])
        )
        self.assertEqual(toasts, [self.kept_toast(", ".join(label))])
        self.assertEqual(md5(self.capture), self.scan_calls[0]["md5"])

    def test_edit_pane_channel_levels_are_kept_and_named(self):
        self.edit_pane_adds(
            {"op": "levels", "v": 1, "black": 0, "mid": 1.0, "white": 255,
             "g": [20, 1.0, 230]}
        )
        toasts = self.save()
        self.assertEqual(self.saved_ops()["levels"]["g"], [20, 1.0, 230])
        self.assertEqual(
            toasts,
            [self.kept_toast(preview_window_module.PER_CHANNEL_LEVELS_LABEL)],
        )

    def test_a_curve_loaded_then_reset_in_the_window_is_dropped(self):
        """Guard: a curve the window showed (via Load Settings) and that
        was reset there stays reset (issue #158)."""
        self.edit_pane_adds(CURVES_OP)
        with mock.patch.object(self.window, "show_toast", create=True), mock.patch.object(
            self.window, "_request_live_preview"
        ):
            self.window.apply_saved_settings(str(self.capture))
            self.assertIn("curves", self.panel_ops(self.window))
            self.window._adjust_panel.tools["curves"].preset_dropdown.set_selected(1)
        self.assertNotIn("curves", self.panel_ops(self.window))
        toasts = self.save()
        self.assertNotIn("curves", self.saved_ops())
        self.assertEqual(toasts, ["Settings saved beside roll_exposure01.tiff"])


if __name__ == "__main__":
    unittest.main()
