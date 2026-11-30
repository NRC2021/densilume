"""Issue #35 — preview window with selectable frames.

Three layers, all with the scanner stubbed (a hard project constraint
— no test may ever touch the real V550):

1. ``PreviewPureFunctionTests`` — the headless module-level helpers
   of ``studio/ui.preview_dialog``: px<->mm conversion, platen
   clamping, hit-testing and label formatting. These need PyGObject
   (the module imports GTK) but no display, so they run under the
   system python3; the filmscan venv lacks PyGObject, so the whole
   file skips there.

2. ``PreviewDialogConstructionTests`` — the dialog's refresh flow
   against a PIL-drawn synthetic 3-frame strip (mirroring the
   synthesis approach of tests/test_framedetect.py): detection runs
   for real (headless, deterministic) and every scanner call is
   monkeypatched.

3. ``ScanSelectedFlowTests`` — the per-frame scan session with
   ``acquire.scan_frames`` / ``hdr.merge_passes`` /
   ``depth.convert_depth`` stubed to write real small TIFFs: call
   shapes (pattern, passes, depth), the ``_capture8`` convention,
   stop-between-frames honesty, and the one-file → Convert /
   many-files → Queue routing.

Issue: https://github.com/NRC2021/pickle-negatives/issues/35

Run from the repo root:

    python3 -m unittest tests.test_preview_dialog -v
"""

import json
import os
import random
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

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-preview-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("Gdk", "4.0")
        gi.require_version("Graphene", "1.0")
        gi.require_version("Gsk", "4.0")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()


# --- synthetic strip geometry (original-scale pixels) ---------------------

STRIP_LONG = 600           # axis carrying the frames
STRIP_SHORT = 300          # cross axis
FRAME_COUNT = 3
FRAME_SPAN = 150           # frame window along the strip axis
GAP_SPAN = 50              # uniform grey gap between frames
MARGIN = 25                # grey end margin on each side
GAP_COLOUR = (128, 128, 128)
PREVIEW_DPI = 150.0


def build_strip(path) -> Path:
    """Write a deterministic synthetic 3-frame strip preview scan.

    Same construction as tests/test_framedetect.py's six-frame strip
    (shared ``random.Random(42)`` noise, per-frame base colour so the
    frames differ), sized so framedetect finds exactly three frames.
    """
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
    """A tiny real TIFF standing in for one scanned frame."""
    Image.new("RGB", (40, 30), (100, 120, 140)).save(path, format="TIFF")
    return Path(path)


def wait_until(predicate, timeout=10.0, glib=None):
    """Pump the main loop (non-blocking iterations) until predicate().

    Worker threads report through GLib.idle_add, so GUI assertions
    must wait for the queued callbacks to dispatch — same technique
    as tests/test_framedetect.py's batch test.
    """
    if glib is None:
        import gi

        gi.require_version("GLib", "2.0")
        from gi.repository import GLib as glib  # noqa: N813
    context = glib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        if not context.iteration(False):
            time.sleep(0.001)
    return True


if GTK_AVAILABLE:
    import studio.acquire as acquire_module
    import studio.depth as depth_module
    import studio.framedetect as framedetect_module  # noqa: F401 (real use)
    import studio.hdr as hdr_module
    import studio.ui.preview_dialog as preview_module
    from studio.acquire import AcquisitionError, ScannerNotReady
    from studio.settings import Settings
    from studio.ui.preview_dialog import (
        PreviewDialog,
        format_frame_label,
        hit_test,
        mm_to_scan_area,
        px_to_mm,
    )


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewPureFunctionTests(unittest.TestCase):
    """Headless helpers: conversions, clamping, hit-testing, labels."""

    def test_px_to_mm_with_single_dpi(self):
        box = {"x0": 100, "y0": 200, "x1": 500, "y1": 400}
        left, top, width, height = px_to_mm(box, 100.0)
        # mm = px * 25.4 / dpi
        self.assertAlmostEqual(left, 25.4)
        self.assertAlmostEqual(top, 50.8)
        self.assertAlmostEqual(width, 101.6)
        self.assertAlmostEqual(height, 50.8)

    def test_px_to_mm_with_per_axis_dpi(self):
        box = {"x0": 100, "y0": 200, "x1": 500, "y1": 400}
        left, top, width, height = px_to_mm(box, (100.0, 200.0))
        self.assertAlmostEqual(left, 25.4)      # x at 100 dpi
        self.assertAlmostEqual(width, 101.6)
        self.assertAlmostEqual(top, 25.4)     # y at 200 dpi
        self.assertAlmostEqual(height, 25.4)

    def test_px_to_mm_round_trips_through_scan_area(self):
        """A full-platen preview maps into mm and back losslessly."""
        dpi = PREVIEW_DPI
        platen_px = (
            round(215.9 * dpi / 25.4),
            round(297.18 * dpi / 25.4),
        )  # (1275, 1752)
        box = {"x0": 100, "y0": 200, "x1": 700, "y1": 800}
        mm = px_to_mm(box, dpi)
        clamped = mm_to_scan_area(mm)
        left, top, width, height = clamped
        self.assertAlmostEqual(left, mm[0], places=6)
        self.assertAlmostEqual(top, mm[1], places=6)
        self.assertAlmostEqual(width, mm[2], places=6)
        self.assertAlmostEqual(height, mm[3], places=6)
        # And the reverse conversion recovers the original pixels.
        self.assertAlmostEqual(left * dpi / 25.4, box["x0"], places=3)
        self.assertAlmostEqual(width * dpi / 25.4, box["x1"] - box["x0"], places=3)

    def test_mm_to_scan_area_clamps_to_platen_bounds(self):
        from studio.acquire import PLATEN_MAX_X_MM, PLATEN_MAX_Y_MM

        clamped = mm_to_scan_area((-5.0, -10.0, 300.0, 400.0))
        left, top, width, height = clamped
        self.assertEqual(left, 0.0)
        self.assertEqual(top, 0.0)
        self.assertAlmostEqual(width, PLATEN_MAX_X_MM)
        self.assertAlmostEqual(height, PLATEN_MAX_Y_MM)

        # In-bounds boxes pass through unchanged, as clean floats.
        passthrough = mm_to_scan_area((10, 20, 30.5, 40.25))
        self.assertEqual(passthrough, (10.0, 20.0, 30.5, 40.25))
        for value in passthrough:
            self.assertIsInstance(value, float)

        # Even a fully-outside box clamps without raising.
        degenerate = mm_to_scan_area((500.0, 500.0, 10.0, 10.0))
        self.assertLessEqual(degenerate[0] + degenerate[2], PLATEN_MAX_X_MM + 1e-9)
        self.assertLessEqual(degenerate[1] + degenerate[3], PLATEN_MAX_Y_MM + 1e-9)

    def test_hit_test_interior_edge_and_miss(self):
        frames = [
            {"x0": 0, "y0": 0, "x1": 100, "y1": 50},
            {"x0": 100, "y0": 0, "x1": 200, "y1": 50},
        ]
        self.assertEqual(hit_test(frames, 50, 25), 0)       # interior
        self.assertEqual(hit_test(frames, 0, 0), 0)        # top-left edge hits
        self.assertEqual(hit_test(frames, 99, 49), 0)      # last interior px
        self.assertEqual(hit_test(frames, 100, 25), 1)    # shared edge -> next
        self.assertEqual(hit_test(frames, 150, 10), 1)
        self.assertIsNone(hit_test(frames, 250, 25))       # outside
        self.assertIsNone(hit_test(frames, 50, 60))       # below both
        self.assertIsNone(hit_test([], 50, 25))           # no frames at all

    def test_hit_test_first_frame_wins_on_overlap(self):
        frames = [
            {"x0": 0, "y0": 0, "x1": 120, "y1": 50},
            {"x0": 100, "y0": 0, "x1": 200, "y1": 50},
        ]
        self.assertEqual(hit_test(frames, 110, 25), 0)

    def test_format_frame_label(self):
        self.assertEqual(
            format_frame_label(1, (0.0, 0.0, 36.5, 24.0)),
            "Frame 1 — 36.5 × 24.0 mm",
        )
        self.assertEqual(
            format_frame_label(12, (10.0, 20.0, 36.51, 24.04)),
            "Frame 12 — 36.5 × 24.0 mm",
        )

    def test_insert_suffix_before_extension(self):
        insert = preview_module._insert_suffix
        self.assertEqual(
            insert("/out/roll_frame01.tiff", "_capture8"),
            "/out/roll_frame01_capture8.tiff",
        )
        self.assertEqual(insert("noext", "_capture8"), "noext_capture8")


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewDialogConstructionTests(unittest.TestCase):
    """The dialog's refresh flow against a synthetic strip; scanner stubbed."""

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

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.strip = build_strip(self.tmp / "strip.tiff")

        # The scanner is ALWAYS stubbed: the fake preview scan copies
        # the synthetic strip into the (disposable) preview cache slot.
        def fake_preview_scan(output_path, **kwargs):
            shutil.copyfile(self.strip, output_path)
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(output_path),
                "command": "stubbed preview",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "dpi": (PREVIEW_DPI, PREVIEW_DPI),
                "dpi_assumed": False,
                "width": STRIP_LONG,
                "height": STRIP_SHORT,
            }

        patcher = mock.patch.object(
            acquire_module, "preview_scan", fake_preview_scan
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        # Same defense as tests/test_framedetect.py: these tests pump
        # the main loop, which also dispatches the idle-queued device
        # probes left over from OTHER modules' destroyed ScanPages —
        # they must hit a stub, never the real `scanimage -L`.
        import studio.ui.scan_page as scan_module

        for name, stub in (
            ("list_scanners", lambda timeout=30: []),
            ("is_scanner_healthy", lambda timeout=30: False),
        ):
            probe = mock.patch.object(scan_module, name, stub)
            probe.start()
            self.addCleanup(probe.stop)

        self._dialogs = []

    def tearDown(self):
        for dialog in self._dialogs:
            # Freeze queued idle callbacks BEFORE destroy: a window
            # that was never presented never emits unrealize, and its
            # queued refresh would otherwise dispatch in some LATER
            # test's main-loop pump — against the real scanner layer.
            dialog._destroyed = True
            dialog.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_dialog(self, settings=None, scan_options=None, stub=None):
        """Construct a dialog; if ``stub`` is given, use it for preview_scan."""
        settings = settings if settings is not None else Settings(
            path=self.tmp / "settings.json"
        )
        dialog = PreviewDialog(
            settings=settings,
            scan_options=scan_options
            or {
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
            },
        )
        self._dialogs.append(dialog)
        return dialog

    def refresh_and_wait(self, dialog):
        """Pump until the constructor-queued refresh has finished."""
        ok = wait_until(
            lambda: bool(dialog._frames) and not dialog._busy, timeout=10.0
        )
        self.assertTrue(ok, "the stubbed preview refresh never completed")
        return dialog

    def test_refresh_detects_and_selects_frames(self):
        """On open: preview scan -> detection -> all frames selected."""
        dialog = self.refresh_and_wait(self.make_dialog())

        self.assertEqual(len(dialog._frames), 3)
        self.assertTrue(all(f["selected"] for f in dialog._frames))
        self.assertEqual(len(dialog._frame_rows), 3)
        self.assertEqual(dialog._preview_px_size, (STRIP_LONG, STRIP_SHORT))
        self.assertEqual(dialog._preview_dpi, (PREVIEW_DPI, PREVIEW_DPI))
        # Displayed at most 800 px on the long edge.
        display_w, display_h = dialog._displayed_size
        self.assertLessEqual(max(display_w, display_h), 800)

        # Frame geometry: mm boxes inside the platen, sane values at
        # 150 dpi (150 px frame span -> 25.4 mm).
        left, top, width, height = dialog._frames[0]["mm"]
        self.assertAlmostEqual(width, 25.4, delta=1.5)
        self.assertGreaterEqual(left, 0.0)
        self.assertIn("3 frames detected", dialog._status_label.get_text())

    def test_checklist_toggles_sync_frame_state(self):
        """Checklist checkbox <-> frame state <-> overlay, both ways."""
        dialog = self.refresh_and_wait(self.make_dialog())

        # Checklist -> state.
        dialog._frame_rows[1]["check"].set_active(False)
        self.assertFalse(dialog._frames[1]["selected"])

        # Overlay -> state (and back to the checklist).
        dialog._toggle_frame(1)
        self.assertTrue(dialog._frames[1]["selected"])
        self.assertTrue(dialog._frame_rows[1]["check"].get_active())

    def test_all_and_none_rows(self):
        dialog = self.refresh_and_wait(self.make_dialog())

        dialog._none_row.activate()
        self.assertTrue(
            all(not f["selected"] for f in dialog._frames),
            "None must deselect everything",
        )
        self.assertTrue(
            all(not e["check"].get_active() for e in dialog._frame_rows)
        )

        dialog._all_row.activate()
        self.assertTrue(all(f["selected"] for f in dialog._frames))
        self.assertTrue(all(e["check"].get_active() for e in dialog._frame_rows))

    def test_no_frames_message_suggests_adjusting_placement(self):
        """A featureless preview: framedetect's note + a placement hint."""
        flat = self.tmp / "flat.tiff"
        Image.new("RGB", (STRIP_LONG, STRIP_SHORT), (100, 100, 100)).save(
            flat, format="TIFF"
        )

        def fake_flat(output_path, **kwargs):
            shutil.copyfile(flat, output_path)
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(output_path),
                "command": "stubbed preview",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "dpi": (PREVIEW_DPI, PREVIEW_DPI),
                "dpi_assumed": False,
                "width": STRIP_LONG,
                "height": STRIP_SHORT,
            }

        with mock.patch.object(acquire_module, "preview_scan", fake_flat):
            dialog = self.make_dialog()
            # The refresh must actually run (not just leave busy=False).
            ok = wait_until(
                lambda: dialog._preview_px_size is not None and not dialog._busy
            )
            self.assertTrue(ok)
            self.assertEqual(dialog._frames, [])
            status = dialog._status_label.get_text()
            self.assertIn("no inter-frame gaps", status)
            self.assertIn("adjust the strip placement", status)

    def test_dpi_assumed_is_noted_honestly(self):
        """A preview without DPI tags says it assumed 400 dpi."""

        def fake_no_dpi(output_path, **kwargs):
            shutil.copyfile(self.strip, output_path)
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(output_path),
                "command": "stubbed preview",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "dpi": (400.0, 400.0),
                "dpi_assumed": True,
                "width": STRIP_LONG,
                "height": STRIP_SHORT,
            }

        with mock.patch.object(acquire_module, "preview_scan", fake_no_dpi):
            dialog = self.make_dialog()
            ok = wait_until(lambda: bool(dialog._frames), timeout=10.0)
            self.assertTrue(ok)
            self.assertEqual(dialog._preview_dpi, (400.0, 400.0))
            self.assertIn("400 dpi is assumed", dialog._status_label.get_text())

    def test_scanner_error_is_honest_and_dialog_survives(self):
        def fake_broken(output_path, **kwargs):
            raise ScannerNotReady("no V550 detected (stubbed)")

        with mock.patch.object(acquire_module, "preview_scan", fake_broken):
            dialog = self.make_dialog()
            ok = wait_until(
                lambda: "Preview scan failed" in dialog._status_label.get_text()
            )
            self.assertTrue(ok)
            status = dialog._status_label.get_text()
            self.assertIn("no V550 detected (stubbed)", status)
            # The dialog stays open and usable.
            self.assertTrue(dialog._refresh_button.get_sensitive())
            self.assertEqual(dialog._frames, [])

    def test_multiexposure_settings_roundtrip(self):
        """The switch + offset persist and restore via the settings file."""
        path = self.tmp / "multi.json"
        first = self.make_dialog(settings=Settings(path=path))
        # No pumping: the queued refresh must not run here.
        first._multi_switch.set_active(True)
        first._offset_row.set_value(-55)

        disk = json.loads(path.read_text())
        self.assertEqual(disk["multiexposure_enabled"], True)
        self.assertEqual(disk["multiexposure_offset"], -55)

        second = self.make_dialog(settings=Settings(path=path))
        self.assertTrue(second._multi_switch.get_active())
        self.assertEqual(int(second._offset_row.get_value()), -55)
        self.assertTrue(second._offset_row.get_sensitive())

        # Off by default on a fresh file, offset row disabled.
        fresh = self.make_dialog(settings=Settings(path=self.tmp / "fresh.json"))
        self.assertFalse(fresh._multi_switch.get_active())
        self.assertFalse(fresh._offset_row.get_sensitive())


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ScanSelectedFlowTests(unittest.TestCase):
    """Per-frame scan session: scan_frames/merge/depth stubed; routing."""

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

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.strip = build_strip(self.tmp / "strip.tiff")

        def fake_preview_scan(output_path, **kwargs):
            shutil.copyfile(self.strip, output_path)
            return {
                "exit_code": 0,
                "duration": 0.1,
                "output_path": str(output_path),
                "command": "stubbed preview",
                "stdout": "",
                "stderr": "",
                "file_size": Path(output_path).stat().st_size,
                "dpi": (PREVIEW_DPI, PREVIEW_DPI),
                "dpi_assumed": False,
                "width": STRIP_LONG,
                "height": STRIP_SHORT,
            }

        patcher = mock.patch.object(
            acquire_module, "preview_scan", fake_preview_scan
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        # Same defense as tests/test_framedetect.py: pumping here also
        # dispatches leftover idle device probes from OTHER modules'
        # destroyed ScanPages — stub them, never the real scanimage.
        import studio.ui.scan_page as scan_module

        for name, stub in (
            ("list_scanners", lambda timeout=30: []),
            ("is_scanner_healthy", lambda timeout=30: False),
        ):
            probe = mock.patch.object(scan_module, name, stub)
            probe.start()
            self.addCleanup(probe.stop)

        self._dialogs = []

        # --- the stubbed scan/HDR/depth layers (never real) ----------
        self.scan_calls = []
        self.merge_calls = []
        self.convert_calls = []

    def tearDown(self):
        for dialog in self._dialogs:
            dialog._destroyed = True  # freeze queued idle callbacks
            dialog.destroy()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- stub installation ------------------------------------------------

    def install_scan_stub(self, dialog=None, stop_after_frame=None):
        """Fake acquire.scan_frames mirroring Block B's real contract.

        Writes real small TIFFs to the pattern paths (with Block B's
        ``_pN`` suffixes on multi-pass), consults ``stop_check``
        before each frame, and optionally flips the dialog's stop flag
        after the first frame to simulate the user pressing Stop.
        """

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
            self.scan_calls.append(
                {
                    "frames_mm": list(frames_mm),
                    "output_pattern": output_pattern,
                    "passes": tuple(passes),
                    "resolution": resolution,
                    "source": source,
                    "film_type": film_type,
                    "stop_check": stop_check,
                }
            )
            multi_pass = len(passes) != 1
            results = []
            stopped = False
            for index, mm in enumerate(frames_mm, start=1):
                if stop_check is not None and stop_check():
                    stopped = True
                    frame_result = {
                        "index": index,
                        "area_mm": tuple(mm),
                        "files": [],
                        "error": "cancelled",
                        "duration": 0.0,
                    }
                    results.append(frame_result)
                    if on_frame_done is not None:
                        on_frame_done(index, frame_result)
                    continue
                if on_frame_start is not None:
                    on_frame_start(index, len(frames_mm))
                files = []
                for pass_no, _offset in enumerate(passes, start=1):
                    out = output_pattern.format(index=index)
                    if multi_pass:
                        stem, dot, ext = out.rpartition(".")
                        out = f"{stem}_p{pass_no}.{ext}"
                    write_frame_tiff(out)
                    files.append(out)
                frame_result = {
                    "index": index,
                    "area_mm": tuple(mm),
                    "files": files,
                    "error": None,
                    "duration": 0.01,
                }
                results.append(frame_result)
                if on_frame_done is not None:
                    on_frame_done(index, frame_result)
                if (
                    stop_after_frame is not None
                    and index == stop_after_frame
                    and dialog is not None
                ):
                    dialog._stop_requested = True
            completed = len([r for r in results if r["error"] != "cancelled"])
            return {
                "frames": results,
                "stopped": stopped,
                "total": len(frames_mm),
                "completed": completed,
            }

        patcher = mock.patch.object(acquire_module, "scan_frames", fake_scan_frames)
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
        def fake_convert_depth(input_path, output_path, depth):
            self.convert_calls.append((str(input_path), str(output_path), depth))
            shutil.copyfile(input_path, output_path)
            return {
                "success": True,
                "error": None,
                "depth": depth,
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

    # -- helpers -----------------------------------------------------------

    def make_dialog(self, scan_options=None, settings=None):
        settings = settings if settings is not None else Settings(
            path=self.tmp / "settings.json"
        )
        dialog = PreviewDialog(
            settings=settings,
            scan_options=scan_options
            or {
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
            },
        )
        self._dialogs.append(dialog)
        ok = wait_until(lambda: bool(dialog._frames) and not dialog._busy)
        self.assertTrue(ok, "stubbed preview refresh never completed")
        return dialog

    def run_scan(self, dialog):
        """Click Scan Selected Frames and pump until the session ends."""
        dialog._scan_button.emit("clicked")
        self.assertTrue(dialog._session_running)
        ok = wait_until(lambda: not dialog._session_running, timeout=10.0)
        self.assertTrue(ok, "the stubbed frame session never completed")

    def fake_root(self):
        """A plain stand-in for the main window (both routing methods)."""
        root = SimpleNamespace(
            on_scan_complete=mock.Mock(),
            handle_opened_files=mock.Mock(),
        )
        return root

    def attach_root(self, dialog, root):
        """Stand the fake root in for get_ancestor (dialog is standalone)."""
        dialog.get_ancestor = lambda *args: root

    # -- the tests ---------------------------------------------------------

    def test_single_frame_routes_to_convert_with_depth(self):
        """One selected frame + depth != 8: capture8 convention + Convert."""
        self.install_scan_stub()
        self.install_convert_stub()
        dialog = self.make_dialog(
            scan_options={
                "resolution": 800,
                "source": "Transparency Unit",
                "film_type": "Negative Film",
                "depth_id": "16-gray",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        # Exactly one frame selected.
        dialog._set_all_selected(False)
        dialog._frames[1]["selected"] = True

        root = self.fake_root()
        self.attach_root(dialog, root)
        self.run_scan(dialog)

        # One scan_frames call, correct call shape.
        self.assertEqual(len(self.scan_calls), 1)
        call = self.scan_calls[0]
        self.assertIn("{index:02d}", call["output_pattern"])
        self.assertIn("_frame", call["output_pattern"])
        self.assertTrue(call["output_pattern"].startswith(str(self.tmp)))
        self.assertEqual(call["passes"], (0,))          # switch off
        self.assertEqual(call["resolution"], 800)
        self.assertEqual(call["source"], "Transparency Unit")
        self.assertEqual(call["film_type"], "Negative Film")
        self.assertEqual(len(call["frames_mm"]), 1)
        self.assertTrue(call["stop_check"] is not None)
        self.assertFalse(call["stop_check"]())          # bound to the dialog

        # No multi-pass: merge never runs.
        self.assertEqual(self.merge_calls, [])

        # Depth != "8": the 8-bit product moved aside as _capture8 and
        # the deep file took the frame's final path.
        final_path = call["output_pattern"].format(index=1)
        capture_path = str(Path(final_path).with_name(
            Path(final_path).stem + "_capture8.tiff"
        ))
        self.assertEqual(
            self.convert_calls, [(capture_path, final_path, "16-gray")]
        )
        self.assertTrue(Path(capture_path).is_file(), "8-bit capture preserved")
        self.assertTrue(Path(final_path).is_file(), "deep output written")

        # Exactly one output -> Convert page routing.
        root.on_scan_complete.assert_called_once_with(final_path)
        root.handle_opened_files.assert_not_called()
        self.assertIn("1 frame scanned to", dialog._status_label.get_text())
        self.assertIn("capture8", dialog._status_label.get_text())

    def test_multiple_frames_route_to_queue(self):
        """Several frames at depth 8: one file each, routed to the Queue."""
        self.install_scan_stub()
        self.install_convert_stub()
        self.install_merge_stub()
        dialog = self.make_dialog(
            scan_options={
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        self.assertEqual(len(dialog._frames), 3)  # all selected

        root = self.fake_root()
        self.attach_root(dialog, root)
        self.run_scan(dialog)

        pattern = self.scan_calls[0]["output_pattern"]
        expected = [pattern.format(index=i) for i in (1, 2, 3)]
        for path in expected:
            self.assertTrue(Path(path).is_file(), f"missing frame file {path}")

        # Depth "8": no conversion, no merge — the scan IS the file.
        self.assertEqual(self.convert_calls, [])
        self.assertEqual(self.merge_calls, [])

        root.handle_opened_files.assert_called_once_with(expected)
        root.on_scan_complete.assert_not_called()
        status = dialog._status_label.get_text()
        self.assertIn("3 frames scanned to", status)

    def test_multipass_merges_and_keeps_pass_files(self):
        """Switch on + offset: passes (0, -40), merged into ONE file."""
        self.install_scan_stub()
        self.install_merge_stub()
        dialog = self.make_dialog(
            scan_options={
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        dialog._multi_switch.set_active(True)
        dialog._offset_row.set_value(-40)

        self.run_scan(dialog)

        call = self.scan_calls[0]
        self.assertEqual(call["passes"], (0, -40))

        # One merged file per frame; the _pN pass files stay on disk.
        self.assertEqual(len(self.merge_calls), 3)
        for index in (1, 2, 3):
            final_path = call["output_pattern"].format(index=index)
            stem = str(Path(final_path).with_suffix(""))
            p1, p2 = f"{stem}_p1.tiff", f"{stem}_p2.tiff"
            self.assertEqual(
                self.merge_calls[index - 1], ([p1, p2], final_path)
            )
            self.assertTrue(Path(p1).is_file(), "pass files must be kept")
            self.assertTrue(Path(p2).is_file(), "pass files must be kept")
            self.assertTrue(Path(final_path).is_file())

        # No depth conversion at depth "8".
        self.assertEqual(self.convert_calls, [])
        self.assertIn("auto-aligned and merged", dialog._status_label.get_text())

    def test_multipass_plus_depth_uses_capture8_convention(self):
        """Multi-pass + deep output: merge, move aside, convert, keep all."""
        self.install_scan_stub()
        self.install_merge_stub()
        self.install_convert_stub()
        dialog = self.make_dialog(
            scan_options={
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "48-rgb",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        dialog._multi_switch.set_active(True)
        dialog._offset_row.set_value(-40)
        dialog._set_all_selected(False)
        dialog._frames[2]["selected"] = True

        self.run_scan(dialog)

        call = self.scan_calls[0]
        final_path = call["output_pattern"].format(index=1)
        stem = str(Path(final_path).with_suffix(""))
        self.assertEqual(
            self.merge_calls, [([f"{stem}_p1.tiff", f"{stem}_p2.tiff"], final_path)]
        )
        capture_path = f"{stem}_capture8.tiff"
        self.assertEqual(
            self.convert_calls, [(capture_path, final_path, "48-rgb")]
        )
        # Nothing was deleted: both passes, the capture and the deep file.
        for path in (f"{stem}_p1.tiff", f"{stem}_p2.tiff", capture_path, final_path):
            self.assertTrue(Path(path).is_file(), f"{path} must stay on disk")

    def test_stop_between_frames_prevents_further_scans(self):
        """Stop lands between frames: frame 1 finishes, 2 and 3 never scan."""
        dialog_holder = {}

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
            attempted = []
            results = []
            stopped = False
            for index, mm in enumerate(frames_mm, start=1):
                if stop_check is not None and stop_check():
                    stopped = True
                    frame_result = {
                        "index": index,
                        "area_mm": tuple(mm),
                        "files": [],
                        "error": "cancelled",
                        "duration": 0.0,
                    }
                    results.append(frame_result)
                    if on_frame_done is not None:
                        on_frame_done(index, frame_result)
                    continue
                attempted.append(index)
                if on_frame_start is not None:
                    on_frame_start(index, len(frames_mm))
                out = output_pattern.format(index=index)
                write_frame_tiff(out)
                frame_result = {
                    "index": index,
                    "area_mm": tuple(mm),
                    "files": [out],
                    "error": None,
                    "duration": 0.01,
                }
                results.append(frame_result)
                if on_frame_done is not None:
                    on_frame_done(index, frame_result)
                # The user pressed Stop while frame 1 was in flight:
                # the flag flips mid-scan, honoured before the NEXT one.
                dialog_holder["dialog"]._stop_requested = True
            return {
                "frames": results,
                "stopped": stopped,
                "total": len(frames_mm),
                "completed": len(attempted),
            }

        patcher = mock.patch.object(acquire_module, "scan_frames", fake_scan_frames)
        patcher.start()
        self.addCleanup(patcher.stop)

        dialog = self.make_dialog(
            scan_options={
                "resolution": 400,
                "source": "Flatbed",
                "film_type": None,
                "depth_id": "8",
                "output_path": str(self.tmp / "roll.tiff"),
            }
        )
        dialog_holder["dialog"] = dialog
        self.run_scan(dialog)

        # Only frame 1 was scanned; 2 and 3 were cancelled honestly.
        pattern = str(self.tmp / "roll_frame{index:02d}.tiff")
        self.assertTrue(Path(pattern.format(index=1)).is_file())
        self.assertFalse(Path(pattern.format(index=2)).is_file())
        self.assertFalse(Path(pattern.format(index=3)).is_file())

        status = dialog._status_label.get_text()
        self.assertIn("1 frame scanned to", status)
        self.assertIn("stopped early", status)
        self.assertFalse(dialog._stop_button.get_sensitive())
        self.assertTrue(dialog._scan_button.get_sensitive())

    def test_request_stop_sets_flag_and_honest_status(self):
        """Stop button + Escape semantics: flag only, session stays alive."""
        dialog = self.make_dialog()
        dialog._session_running = True
        dialog.request_stop()
        self.assertTrue(dialog._stop_requested)
        self.assertIn("Stopping", dialog._status_label.get_text())
        # Still "running" — the in-flight frame is allowed to finish.
        self.assertTrue(dialog._session_running)

    def test_escape_requests_stop_during_session_and_closes_when_idle(self):
        dialog = self.make_dialog()
        from gi.repository import Gdk

        # Idle: Escape closes.
        with mock.patch.object(dialog, "close") as close_mock:
            handled = dialog._on_key_pressed(None, Gdk.KEY_Escape, 0, 0)
        self.assertTrue(handled)
        close_mock.assert_called_once()

        # Running: Escape only requests a stop.
        dialog._session_running = True
        dialog._stop_requested = False
        with mock.patch.object(dialog, "close") as close_mock:
            handled = dialog._on_key_pressed(None, Gdk.KEY_Escape, 0, 0)
        self.assertTrue(handled)
        close_mock.assert_not_called()
        self.assertTrue(dialog._stop_requested)

    def test_scan_with_no_selection_is_an_honest_noop(self):
        self.install_scan_stub()
        dialog = self.make_dialog()
        dialog._set_all_selected(False)

        dialog._scan_button.emit("clicked")

        self.assertEqual(self.scan_calls, [])
        self.assertFalse(dialog._session_running)
        self.assertIn("No frames selected", dialog._status_label.get_text())

    def test_routing_helper_covers_both_branches(self):
        """_route_outputs: one path -> on_scan_complete, many -> queue."""
        dialog = self.make_dialog()
        root = self.fake_root()
        self.attach_root(dialog, root)

        dialog._route_outputs(["/somewhere/frame01.tiff"])
        root.on_scan_complete.assert_called_once_with("/somewhere/frame01.tiff")
        root.handle_opened_files.assert_not_called()

        root.on_scan_complete.reset_mock()
        dialog._route_outputs(
            ["/somewhere/frame01.tiff", "/somewhere/frame02.tiff"]
        )
        root.handle_opened_files.assert_called_once_with(
            ["/somewhere/frame01.tiff", "/somewhere/frame02.tiff"]
        )
        root.on_scan_complete.assert_not_called()

        # A standalone dialog with no ancestor routes nowhere safely.
        bare = self.make_dialog()
        bare.get_ancestor = lambda *args: bare  # what GTK really returns
        bare._route_outputs(["/x/frame01.tiff"])  # must not raise


if __name__ == "__main__":
    unittest.main()
