"""The Edit pane counts its Levels/Curves histograms off the window thread (issue #352).

Opening a large file froze the whole window for 1 to 6 seconds: the
``Levels`` and ``Curves`` histograms were counted from the full-size
picture on the GTK thread, twice, and again on every click back to the
file. Now the picture shows first, the counts are made once per file on
a worker thread and land through ``GLib.idle_add``, they are kept with
the file, and counts that arrive after another file was selected never
show on it. ``Curves`` counts only the red, green and blue it draws.

These tests check the cause, not a stopwatch: which thread runs
``adjust.histogram``, how often it runs, and what each histogram shows.
The real loader and counting threads run and the GLib main context is
iterated until they land; ``studio.adjust.histogram`` is wrapped to
record (and, where a test needs a late result, hold back) each call;
``render_proxy`` is stubbed so no test waits on rendering. GUI tests skip
without a display. Originals are never modified, and no scanner or
installed converter is touched.

Issue: https://github.com/NRC2021/densilume/issues/352

Run from the repo root:

    xvfb-run -a python3 -m unittest tests.test_edit_histogram_worker -v
"""

import collections
import os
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

from tests import gui_harness as harness  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

try:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import GLib, Gtk

    GTK_AVAILABLE = bool(Gtk.init_check())
    if GTK_AVAILABLE:
        Gtk.Window()  # canary: some setups pass init_check but fail here
except Exception:  # pragma: no cover - env dependent
    GTK_AVAILABLE = False

#: Each test file has its own size, so a recorded call names its file.
SIZE_A = (64, 48)
SIZE_B = (40, 30)


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-edit-histogram-", dir=_SCRATCH_BASE)
    ).resolve()


def varied_image(size, seed):
    """An RGB picture with many different levels in every channel."""
    from PIL import Image

    red = Image.linear_gradient("L").resize(size)
    green = Image.linear_gradient("L").rotate(90).resize(size)
    blue = Image.effect_noise(size, 30 + seed)
    image = Image.merge("RGB", (red, green, blue))
    image.putpixel((0, 0), (seed % 256, 255 - seed % 256, 7))
    return image


def reference_histogram(image):
    """``adjust.histogram`` as it was before issue #352, written out here."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    hist = rgb.histogram()
    luma = [0] * 256
    data = rgb.tobytes()
    for i in range(0, len(data), 3):
        luma[(77 * data[i] + 150 * data[i + 1] + 29 * data[i + 2]) >> 8] += 1
    return {
        "red": hist[0:256],
        "green": hist[256:512],
        "blue": hist[512:768],
        "luma": luma,
    }


class RecordingHistogram:
    """Stands in for ``adjust.histogram``: records each call, can hold one back.

    ``hold(size)`` makes a WORKER-thread call for a picture of that size
    wait until ``release(size)``; a call on the window thread is never
    held (it would freeze the test).
    """

    def __init__(self, real):
        self._real = real
        self._lock = threading.Lock()
        self.calls = []  # (size, ran on the window thread)
        self._gates = {}
        self.started = collections.defaultdict(threading.Event)
        self.finished = collections.defaultdict(threading.Event)

    def hold(self, size):
        self._gates[size] = threading.Event()
        self.started[size]  # create the events before any thread reads them
        self.finished[size]

    def release(self, size=None):
        for key, gate in self._gates.items():
            if size is None or key == size:
                gate.set()

    def __call__(self, image):
        on_main = threading.current_thread() is threading.main_thread()
        with self._lock:
            self.calls.append((image.size, on_main))
            started = self.started[image.size]
            finished = self.finished[image.size]
        if not on_main:
            started.set()
            gate = self._gates.get(image.size)
            if gate is not None:
                gate.wait(10)
        try:
            return self._real(image)
        finally:
            finished.set()


def shown_counts(panel):
    """What Levels and Curves show: ``(levels dict or None, curves dict or None)``."""
    levels = panel.tools["levels"].histogram
    if levels._counts is None:
        level_counts = None
    else:
        red, green, blue = levels._counts
        level_counts = {"red": red, "green": green, "blue": blue, "luma": levels._luma}
    return level_counts, panel.tools["curves"].widget.get_counts()


def rgb_only(histogram):
    return {key: histogram[key] for key in ("red", "green", "blue")}


@unittest.skipUnless(GTK_AVAILABLE, "GTK4/libadwaita with a display required")
class PanelTakesCountsTests(unittest.TestCase):
    """The panel and the Curves editor show counts without counting on the GTK thread."""

    def test_panel_shows_counts_made_elsewhere_exactly_on_levels_and_curves(self):
        """Issue #352: Levels and Curves show ``adjust.histogram`` of the image, exactly."""
        from studio import adjust
        from studio.ui.adjust_panel import AdjustmentPanel

        image = varied_image(SIZE_A, 3)
        expected = adjust.histogram(image)
        panel = AdjustmentPanel()
        with mock.patch(
            "studio.adjust.histogram",
            side_effect=AssertionError("the panel counted on the GTK thread"),
        ):
            panel.set_source_image(image, histogram=None)
            self.assertEqual(shown_counts(panel), (None, None))
            # Auto tone and Restore faded colour still measure this image.
            self.assertIs(panel._source_image, image)
            panel.set_source_histogram(expected)
        levels, curves = shown_counts(panel)
        self.assertEqual(levels, expected)
        self.assertEqual(curves, rgb_only(expected))

        panel.set_source_histogram(None)
        self.assertEqual(shown_counts(panel), (None, None))
        self.assertIs(panel._source_image, image)

    def test_curves_counts_only_red_green_and_blue(self):
        """Issue #352: Curves skips the luma pass; its counts and adjust.histogram are unchanged."""
        from PIL import Image

        from studio import adjust
        from studio.ui.tools.curves_panel import CurvesWidget

        images = [
            varied_image(SIZE_A, 5),
            varied_image(SIZE_B, 9).convert("L"),
            varied_image(SIZE_B, 11).convert("RGBA"),
            Image.new("RGB", (8, 8), (200, 10, 30)),
        ]
        for image in images:
            with self.subTest(mode=image.mode, size=image.size):
                expected = reference_histogram(image)
                self.assertEqual(adjust.histogram(image), expected)
                widget = CurvesWidget()
                with mock.patch(
                    "studio.adjust.histogram",
                    side_effect=AssertionError("Curves made the luma pass"),
                ):
                    widget.set_source(image)
                self.assertEqual(widget.get_counts(), rgb_only(expected))


@unittest.skipUnless(GTK_AVAILABLE, "GTK4/libadwaita with a display required")
class EditPaneCountsOffThreadTests(unittest.TestCase):
    """Issue #352: the Edit pane never counts a histogram on the window thread."""

    def setUp(self):
        from PIL import Image

        from studio import adjust
        from studio.ui.edit_page import EditPage

        self.tmp = make_scratch_dir()
        self.file_a = self.tmp / "a.tiff"
        self.file_b = self.tmp / "b.tiff"
        self.bad = self.tmp / "bad.tiff"
        self.image_a = varied_image(SIZE_A, 1)
        self.image_b = varied_image(SIZE_B, 2)
        self.image_a.save(self.file_a)
        self.image_b.save(self.file_b)
        # A truncated TIFF: the header opens, the pixel data does not.
        big = self.tmp / "big.tiff"
        Image.effect_noise((400, 300), 64).convert("RGB").save(big)
        data = big.read_bytes()
        self.bad.write_bytes(data[: len(data) // 3])
        big.unlink()
        self.expected_a = adjust.histogram(self.image_a)
        self.expected_b = adjust.histogram(self.image_b)
        self.bytes_before = {
            path: path.read_bytes() for path in (self.file_a, self.file_b, self.bad)
        }
        self.recorder = RecordingHistogram(adjust.histogram)
        self.patches = [
            mock.patch(
                "studio.render.render_proxy", side_effect=lambda image, recipe: image
            ),
            mock.patch("studio.adjust.histogram", self.recorder),
        ]
        for patch in self.patches:
            patch.start()
        self.page = EditPage(presets_dir=self.tmp / "presets")
        self.panel = self.page._panel
        self.canvas = self.page.canvas

    def tearDown(self):
        self.recorder.release()
        # Let any worker result still queued land while the stubs are active.
        self._spin(lambda: False, timeout=0.3)
        for patch in self.patches:
            patch.stop()
        for path, data in self.bytes_before.items():
            self.assertEqual(path.read_bytes(), data, f"{path.name} was modified")

    def _spin(self, done, timeout=5.0):
        """Iterate the main context until ``done()`` or the timeout."""
        context = GLib.MainContext.default()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if done():
                return True
            if not context.iteration(False):
                time.sleep(0.005)
        return done()

    def _wait_event(self, event, timeout=5.0):
        """Iterate the main context until the worker sets ``event``."""
        return self._spin(event.is_set, timeout)

    def _shows(self, expected):
        return shown_counts(self.panel) == (expected, rgb_only(expected))

    def _open_and_fill(self, path, expected):
        self.assertEqual(self.page.open_files([str(path)]), 1)
        self.assertTrue(
            self._spin(lambda: self._shows(expected)),
            f"{path.name}'s histograms never filled in",
        )

    def _main_thread_calls(self):
        return [size for size, on_main in self.recorder.calls if on_main]

    def _open_held(self, path, size):
        """Open a file whose counting is held back; return once it is held."""
        self.recorder.hold(size)
        self.assertEqual(self.page.open_files([str(path)]), 1)
        self.assertTrue(
            self._spin(lambda: self.canvas.get_preview_px_size() == size),
            f"{path.name}'s picture never showed",
        )
        self.assertEqual(
            self._main_thread_calls(), [], "adjust.histogram ran on the window thread"
        )
        self.assertTrue(
            self._wait_event(self.recorder.started[size]),
            f"{path.name}'s histogram was never counted on a worker thread",
        )

    # --- checkbox 1 (and 2, end to end) -------------------------------------

    def test_opening_a_file_counts_its_histogram_off_the_window_thread(self):
        """The counts are made on a worker; Levels and Curves show them exactly."""
        self._open_and_fill(self.file_a, self.expected_a)
        self.assertEqual(
            self._main_thread_calls(), [], "adjust.histogram ran on the window thread"
        )
        self.assertEqual(self.recorder.calls, [(SIZE_A, False)])
        levels, curves = shown_counts(self.panel)
        self.assertEqual(levels, self.expected_a)
        self.assertEqual(curves, rgb_only(self.expected_a))

    def test_picture_shows_before_the_histograms_fill_in(self):
        """While the counts are being made the picture is up and the histograms are empty."""
        self._open_held(self.file_a, SIZE_A)
        self.assertIsNotNone(self.page.get_current_base())
        self.assertEqual(shown_counts(self.panel), (None, None))

        self.recorder.release(SIZE_A)
        self.assertTrue(self._spin(lambda: self._shows(self.expected_a)))

    # --- checkbox 3 ------------------------------------------------------------

    def test_late_counts_never_show_on_a_file_opened_meanwhile(self):
        """A's counts landing after B was opened (a new load) stay off B."""
        self._open_held(self.file_a, SIZE_A)
        self._open_and_fill(self.file_b, self.expected_b)

        self.recorder.release(SIZE_A)
        self.assertTrue(self._wait_event(self.recorder.finished[SIZE_A]))
        self._spin(lambda: False, timeout=0.3)  # A's result lands
        self.assertTrue(self._shows(self.expected_b), "A's counts landed on B")

        # They were kept with A: clicking back shows them at once.
        self.page._select_path(str(self.file_a))
        self.assertTrue(self._shows(self.expected_a))
        self.assertEqual(len(self.recorder.calls), 2)

    def test_late_counts_never_show_on_a_file_selected_meanwhile(self):
        """A's counts landing after the already-loaded B was selected stay off B."""
        self._open_and_fill(self.file_b, self.expected_b)
        self._open_held(self.file_a, SIZE_A)

        self.page._select_path(str(self.file_b))  # no new load starts
        self.assertTrue(self._shows(self.expected_b))
        self.recorder.release(SIZE_A)
        self.assertTrue(self._wait_event(self.recorder.finished[SIZE_A]))
        self._spin(lambda: False, timeout=0.3)  # A's result lands
        self.assertTrue(self._shows(self.expected_b), "A's counts landed on B")

        self.page._select_path(str(self.file_a))
        self.assertTrue(self._shows(self.expected_a))
        self.assertEqual(len(self.recorder.calls), 2)

    def test_counts_landing_after_a_click_away_and_back_show_on_their_file(self):
        """A still counting when the photographer clicks B and back to A: A fills in."""
        self._open_and_fill(self.file_b, self.expected_b)
        self._open_held(self.file_a, SIZE_A)
        self.page._select_path(str(self.file_b))
        self.page._select_path(str(self.file_a))
        self.assertEqual(shown_counts(self.panel), (None, None))

        self.recorder.release(SIZE_A)
        self.assertTrue(self._spin(lambda: self._shows(self.expected_a)))
        self.assertEqual(len(self.recorder.calls), 2)

    # --- checkbox 4 ------------------------------------------------------------

    def test_clicking_back_to_an_open_file_does_not_count_again(self):
        """One count per file, however often the photographer switches."""
        self._open_and_fill(self.file_a, self.expected_a)
        self._open_and_fill(self.file_b, self.expected_b)
        self.assertEqual(len(self.recorder.calls), 2)

        for _round in range(2):
            self.page._select_path(str(self.file_a))
            # Shown at once, before any main-loop turn.
            self.assertTrue(self._shows(self.expected_a))
            self.page._select_path(str(self.file_b))
            self.assertTrue(self._shows(self.expected_b))
        self._spin(lambda: False, timeout=0.3)
        self.assertEqual(self.recorder.calls, [(SIZE_A, False), (SIZE_B, False)])

    # --- checkbox 5 ------------------------------------------------------------

    def test_failed_file_shows_no_histogram_and_no_picture(self):
        """A truncated file stays empty, even when another file's counts land late."""
        self._open_held(self.file_a, SIZE_A)

        self.assertEqual(self.page.open_files([str(self.bad)]), 1)
        self.assertTrue(
            self._spin(lambda: any("Could not open" in t for t in harness.banner_texts(self.page))),
            "the failed load was never reported",
        )
        self.recorder.release(SIZE_A)
        self.assertTrue(self._wait_event(self.recorder.finished[SIZE_A]))
        self._spin(lambda: False, timeout=0.3)  # A's result lands

        self.assertEqual(self.page.get_current_path(), str(self.bad))
        self.assertIsNone(self.page.get_current_base())
        self.assertIsNone(self.canvas._texture, "a picture is shown")
        self.assertIsNone(self.canvas.get_preview_px_size())
        self.assertEqual(shown_counts(self.panel), (None, None))
        # Only A was ever counted: the failed file starts no count.
        self.assertEqual(self.recorder.calls, [(SIZE_A, False)])


if __name__ == "__main__":
    unittest.main()
