"""Issue #5 — multi-frame strip auto-detection.

Two layers (mirrors tests/test_shortcuts.py):

1. ``FrameDetectTests`` — headless checks of
   ``studio.framedetect``. The acceptance criterion is automated
   with a SYNTHETIC six-frame strip built with PIL (deterministic
   ``random.Random(42)`` noise): detection must split it into
   exactly six frames on the right axis, and extraction must crop a
   frame out without touching the original scan's bytes (SHA-256
   compared before/after — a hard project constraint). No GTK, so
   these run under both the system python3 and the filmscan venv's
   pytest.

2. ``FramesGuiWiringTests`` — automates the issue's acceptance
   criteria against the real widget tree. The window is built
   WITHOUT an application (as in test_settings/test_shortcuts), so
   actions are activated directly. Adapter discovery is stubbed with
   fakes and the scan page's acquire layer is stubbed too — the
   batch test pumps the GTK main loop, which would otherwise run
   the idle-queued scanner probe. No real converter tool and no
   scanner is ever touched by any test here.

Issue: https://github.com/NRC2021/pickle-negatives/issues/5

Run from the repo root:

    python3 -m unittest discover -s tests -v

or with the pre-existing venv's pytest:

    /home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
"""

import hashlib
import os
import random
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
        tempfile.mkdtemp(prefix="pn-frames-tests-", dir=_SCRATCH_BASE)
    ).resolve()


# --- synthetic strip geometry (original-scale pixels) -------------------
STRIP_LONG = 1200          # axis carrying the frames
STRIP_SHORT = 300          # cross axis
FRAME_COUNT = 6
FRAME_SPAN = 150           # frame window along the strip axis
GAP_SPAN = 50              # uniform grey gap between frames
MARGIN = 25                # grey end margin on each side
GAP_COLOUR = (128, 128, 128)
CENTER_TOLERANCE = 30      # acceptance: box centre within window ± 30 px


def build_strip(path, horizontal=True) -> Path:
    """Write a deterministic synthetic 6-frame strip scan.

    Horizontal: 1200×300 canvas — six 150-px-wide frames of
    pseudo-random noise (one shared ``random.Random(42)``, per-frame
    base colour so the frames differ), separated by 50-px uniform
    grey (128) gaps with 25-px end margins. Vertical: the same
    construction rotated (300×1200, frames stacked along y).
    """
    size = (STRIP_LONG, STRIP_SHORT) if horizontal else (STRIP_SHORT, STRIP_LONG)
    im = Image.new("RGB", size, GAP_COLOUR)
    rng = random.Random(42)
    for index in range(FRAME_COUNT):
        start = MARGIN + index * (FRAME_SPAN + GAP_SPAN)
        base = (30 + 30 * index, 60 + 20 * index, 90 + 10 * index)
        if horizontal:
            frame_size = (FRAME_SPAN, STRIP_SHORT)
            offset = (start, 0)
        else:
            frame_size = (STRIP_SHORT, FRAME_SPAN)
            offset = (0, start)
        pixels = [
            tuple(
                max(0, min(255, base[channel] + rng.randrange(64) - 32))
                for channel in range(3)
            )
            for _ in range(frame_size[0] * frame_size[1])
        ]
        frame = Image.new("RGB", frame_size)
        frame.putdata(pixels)
        im.paste(frame, offset)
    im.save(path, format="TIFF")
    return path


def frame_window(index):
    """The expected [start, end) window of frame ``index``."""
    start = MARGIN + index * (FRAME_SPAN + GAP_SPAN)
    return start, start + FRAME_SPAN


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class FrameDetectTests(unittest.TestCase):
    """Headless detection/extraction — no GTK, no scanner, no tools."""

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_detect_six_frame_horizontal_strip(self):
        """Acceptance: a full-platen 6-frame strip splits into 6 frames."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        result = detect_frames(str(strip))

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 6)
        self.assertEqual(len(result["frames"]), 6)
        self.assertEqual(result["axis"], "horizontal")
        self.assertEqual(result["width"], STRIP_LONG)
        self.assertEqual(result["height"], STRIP_SHORT)

        for index, box in enumerate(result["frames"]):
            start, end = frame_window(index)
            center = (box["x0"] + box["x1"]) / 2
            self.assertGreaterEqual(
                center, start - CENTER_TOLERANCE,
                f"frame {index} centre {center:.0f} left of its window",
            )
            self.assertLessEqual(
                center, end + CENTER_TOLERANCE,
                f"frame {index} centre {center:.0f} right of its window",
            )
            # Inside the image bounds and non-degenerate.
            self.assertGreaterEqual(box["x0"], 0)
            self.assertLessEqual(box["x1"], result["width"])
            self.assertGreaterEqual(box["y0"], 0)
            self.assertLessEqual(box["y1"], result["height"])
            self.assertGreater(box["x1"], box["x0"])
            self.assertGreater(box["y1"], box["y0"])

    def test_detect_six_frame_vertical_strip(self):
        """The rotated construction detects 6 frames on the vertical axis."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=False)
        result = detect_frames(str(strip))

        self.assertIsNone(result["error"])
        self.assertEqual(result["count"], 6)
        self.assertEqual(result["axis"], "vertical")
        self.assertEqual(result["width"], STRIP_SHORT)
        self.assertEqual(result["height"], STRIP_LONG)

        for index, box in enumerate(result["frames"]):
            start, end = frame_window(index)
            center = (box["y0"] + box["y1"]) / 2
            self.assertGreaterEqual(center, start - CENTER_TOLERANCE)
            self.assertLessEqual(center, end + CENTER_TOLERANCE)
            self.assertGreaterEqual(box["y0"], 0)
            self.assertLessEqual(box["y1"], result["height"])

    def test_uniform_scan_reports_no_gaps(self):
        """A one-colour scan has no inter-frame gaps; say so honestly."""
        from studio.framedetect import detect_frames

        uniform = self.tmp / "uniform.tiff"
        Image.new("RGB", (800, 200), (77, 77, 77)).save(uniform, format="TIFF")
        result = detect_frames(str(uniform))

        self.assertIsNone(result["error"])
        self.assertEqual(result["frames"], [])
        self.assertEqual(result["count"], 0)
        self.assertIn("gap", (result.get("note") or "").lower())

    def test_extract_roundtrip_preserves_original(self):
        """Extracted frames open with PIL and the original never changes."""
        from studio.framedetect import detect_frames, extract_frame

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        before = _sha256(strip)
        result = detect_frames(str(strip))
        box = result["frames"][0]

        # A nested output path proves parent directories are created.
        out = self.tmp / "nested" / "dir" / "frame_00.tif"
        outcome = extract_frame(str(strip), box, str(out))

        self.assertTrue(outcome["success"], outcome)
        self.assertIsNone(outcome["error"])
        self.assertEqual(outcome["path"], str(out))
        self.assertTrue(out.exists())

        with Image.open(out) as im:
            width, height = im.size
            # ≈ the constructed frame window (150 × 300), ±40 per side.
            self.assertLessEqual(abs(width - FRAME_SPAN), 40)
            self.assertLessEqual(abs(height - STRIP_SHORT), 40)
            # The centre is frame content, not the uniform gap grey.
            centre = im.getpixel((width // 2, height // 2))
            self.assertNotEqual(tuple(centre), GAP_COLOUR)

        # Hard project constraint: original scans are never modified.
        self.assertEqual(_sha256(strip), before)

    def test_corrupt_input_is_honest(self):
        """Garbage input returns an error dict; nothing ever raises."""
        from studio.framedetect import detect_frames, extract_frame

        bad = self.tmp / "bad.tif"
        bad.write_bytes(b"this is not a tiff at all" * 8)

        result = detect_frames(str(bad))
        self.assertEqual(result["frames"], [])
        self.assertTrue(result["error"])
        self.assertIsNone(result["width"])
        self.assertIsNone(result["axis"])

        box = {"x0": 0, "y0": 0, "x1": 10, "y1": 10}
        outcome = extract_frame(str(bad), box, str(self.tmp / "x.tif"))
        self.assertFalse(outcome["success"])
        self.assertTrue(outcome["error"])

    def test_min_frame_ratio_option_flows_through(self):
        """A raised frame floor must change the outcome (options work)."""
        from studio.framedetect import detect_frames

        strip = build_strip(self.tmp / "strip.tiff", horizontal=True)
        default = detect_frames(str(strip))
        self.assertEqual(default["count"], 6)

        raised = detect_frames(str(strip), {"min_frame_ratio": 0.5})
        self.assertIsNone(raised["error"])
        self.assertGreaterEqual(raised["count"], 1)
        self.assertLess(raised["count"], 6)


class FramesGuiWiringTests(unittest.TestCase):
    """Frames group wiring, automated end to end (skips without a display).

    Mirrors test_shortcuts: the full window is built without an
    application, adapter discovery is stubbed with fakes, and
    window-scoped actions are activated directly. The scan page's
    acquire layer is ALSO stubbed: the batch test pumps the GTK main
    loop, which would otherwise dispatch the idle-queued device
    probe. No scanner, no real converter tool.
    """

    @classmethod
    def setUpClass(cls):
        try:
            import gi

            gi.require_version("Gtk", "4.0")
            gi.require_version("Adw", "1")
            from gi.repository import Adw, Gtk, GLib
        except Exception as exc:  # pragma: no cover - env dependent
            raise unittest.SkipTest(f"GTK/libadwaita unavailable: {exc}")
        if not Gtk.init_check():
            raise unittest.SkipTest("no display available for GUI wiring tests")
        try:
            Gtk.Window()  # canary: some setups pass init_check but fail here
        except RuntimeError as exc:
            raise unittest.SkipTest(f"display unusable: {exc}")
        cls.Adw = Adw
        cls.Gtk = Gtk
        cls.GLib = GLib

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.path = self.tmp / "settings.json"

        # Five fake adapters, all "available" — never a real tool.
        fake_adapters = lambda: [
            SimpleNamespace(
                name=name,
                description=f"stub {name}",
                is_available=lambda: True,
            )
            for name in ("negpy", "darktable", "negative_vibes", "minilab", "filmscankit")
        ]
        import studio.ui.convert_page as convert_module
        import studio.ui.queue_page as queue_module
        import studio.ui.scan_page as scan_module

        for module in (convert_module, queue_module):
            patcher = mock.patch.object(module, "get_all_adapters", fake_adapters)
            patcher.start()
            self.addCleanup(patcher.stop)

        # The batch test pumps the main loop, which dispatches the
        # scan page's idle-queued device probe; stub the acquire
        # layer so no test ever touches the scanner (hard constraint).
        for name, stub in (
            ("list_scanners", lambda: []),
            ("is_scanner_healthy", lambda: False),
        ):
            patcher = mock.patch.object(scan_module, name, stub)
            patcher.start()
            self.addCleanup(patcher.stop)

        from studio.settings import Settings
        from studio.ui.window import StudioWindow

        self.Settings = Settings
        self.StudioWindow = StudioWindow
        self._windows = []

    def tearDown(self):
        for window in self._windows:
            window.destroy()
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_window(self, settings=None):
        """Build the full 7-page window against a settings instance."""
        settings = settings if settings is not None else self.Settings(path=self.path)
        window = self.StudioWindow(settings=settings)
        self._windows.append(window)
        return window

    def detect_frames_on(self, convert, horizontal=True):
        """Set the strip as input and run detection; returns the page."""
        strip = build_strip(self.tmp / "strip.tiff", horizontal=horizontal)
        convert.set_input_path(str(strip))
        convert._detect_row.activate()
        return convert

    def test_detect_populates_frame_rows(self):
        """Detection lists one row per frame, all checked, button ready."""
        window = self.make_window()
        convert = self.detect_frames_on(window._pages["convert"])

        self.assertEqual(len(convert._frames_rows), 6)
        for entry in convert._frames_rows:
            self.assertTrue(entry["check"].get_active())
        self.assertEqual(
            convert._frames_header_row.get_title(),
            "6 frames detected (horizontal strip)",
        )
        self.assertTrue(convert._frames_convert_button.get_sensitive())
        self.assertIn("6", convert._frames_counter.get_text())

        # Uncheck two: four frames still selected, button stays live.
        convert._frames_rows[0]["check"].set_active(False)
        convert._frames_rows[1]["check"].set_active(False)
        self.assertTrue(convert._frames_convert_button.get_sensitive())
        self.assertIn("4/6", convert._frames_counter.get_text())

        # Uncheck everything: the button must go insensitive.
        for entry in convert._frames_rows:
            entry["check"].set_active(False)
        self.assertFalse(convert._frames_convert_button.get_sensitive())
        self.assertIn("0/6", convert._frames_counter.get_text())

    def test_detect_without_input_shows_hint(self):
        """No input: the row asks for a scan instead of pretending."""
        window = self.make_window()
        convert = window._pages["convert"]

        convert._detect_row.activate()
        self.assertEqual(
            convert._detect_row.get_subtitle(), "Select an input scan first"
        )
        # The 5 s auto-restore is a one-shot GLib timeout; invoke the
        # restore directly so the test stays fast and deterministic.
        convert._restore_detect_subtitle(convert._detect_row)
        self.assertEqual(convert._detect_row.get_subtitle(), convert._DETECT_SUBTITLE)

    def test_batch_converts_selected_frames(self):
        """The frames button runs the nested batch to completion."""
        window = self.make_window()
        convert = self.detect_frames_on(window._pages["convert"])
        self.assertEqual(len(convert._frames_rows), 6)

        # Keep exactly one adapter so item count == checked frame count.
        for name in list(convert._adapter_rows)[1:]:
            convert._adapter_rows[name]["check"].set_active(False)

        # Uncheck two frames: 4 remain, so 4 conversions must run.
        convert._frames_rows[4]["check"].set_active(False)
        convert._frames_rows[5]["check"].set_active(False)

        def fake_result(adapter, input_path, out_dir, options=None):
            return SimpleNamespace(
                exit_code=0,
                outputs=[],
                warnings=[],
                image_stats={},
                duration_seconds=0.1,
                to_dict=lambda: {},
            )

        import studio.ui.convert_page as convert_module

        frames_dir = self.tmp / "strip_frames"
        rows_before = len(convert._result_rows)

        with mock.patch.object(
            convert_module, "run_with_recovery", side_effect=fake_result
        ):
            # emit("clicked") rather than GtkWidget.activate(): a plain
            # Gtk.Button has no activate action for the latter to run.
            convert._frames_convert_button.emit("clicked")
            self.assertTrue(convert._converting)
            self.assertFalse(convert._stop_requested)

            # Worker threads report via GLib.idle_add; pump the main
            # loop (non-blocking iterations, yielding when idle) until
            # the batch finalizes.
            context = self.GLib.MainContext.default()
            deadline = time.monotonic() + 10.0
            for _ in range(4000):
                if not convert._converting and convert._frame_batch is None:
                    break
                if time.monotonic() > deadline:
                    break
                if not context.iteration(False):
                    time.sleep(0.001)

        self.assertFalse(convert._converting)
        self.assertIsNone(convert._frame_batch)

        # One result row per completed item, titled frame · adapter.
        self.assertEqual(len(convert._result_rows) - rows_before, 4)
        self.assertEqual(convert._result_rows[-1].get_title(), "frame_04 · negpy")

        # Extracted frames live under <stem>_frames/, converted per
        # frame into <frame_stem>_converted/<adapter>.
        for position in range(1, 5):
            self.assertTrue((frames_dir / f"frame_{position:02d}.tif").exists())
        self.assertFalse((frames_dir / "frame_05.tif").exists())
        self.assertTrue((frames_dir / "frame_01_converted" / "negpy").is_dir())

        self.assertIn("4/4", convert._progress_label.get_text())
        self.assertFalse(convert._progress_bar.get_visible())
        self.assertFalse(convert._stop_requested)

    def test_escape_requests_stop(self):
        """Escape during a batch sets the existing stop flag (issue #8)."""
        window = self.make_window()
        convert = window._pages["convert"]

        convert._converting = True  # simulate a running batch
        window.activate_action("win.cancel", None)
        self.assertTrue(convert._stop_requested)


if __name__ == "__main__":
    unittest.main()
