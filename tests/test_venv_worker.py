"""Issue #76 (PAR-06): the persistent venv worker and 16/48-bit ``render_file``.

Headless and scanner-free. Tests that need the filmscan venv are guarded with
``@unittest.skipUnless(venv_worker.available(), ...)``, so the suite stays green
without it; the fallback tests deliberately run with the venv unavailable and
assert an honest result rather than an exception.

The acceptance criterion was corrected on 2026-12-02 (plan ``§5.1``). A
per-channel 256-entry LUT maps N distinct input values to at most N distinct
outputs at any bit depth, so "more than 256 distinct levels from an 8-bit
source" cannot be reached by a pure LUT run. These tests assert what is true:

* the float pipeline adds no quantisation of its own (``FloatPipelineTests``);
* a value-generating step survives at depth and an 8-bit write loses it
  (``DistinctLevelTests``);
* a pure LUT run is bounded by its source (``DistinctLevelTests``);
* the 8-bit render matches the PIL path within 1 LSB (``ParityTests``).

Run from the repo root:
    python3 -m unittest tests.test_venv_worker -v
"""

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.render as render_module
import studio.venv_worker as venv_worker
from studio.recipe import Recipe

VENV = venv_worker.available()
NEEDS_VENV = unittest.skipUnless(VENV, "filmscan venv unavailable")

#: The honest label every deep render must carry (ADR-0006: capture is 8-bit).
CAPTURE_NOTE = "Capture is 8-bit"


def make_scratch_dir() -> Path:
    """A throwaway directory under /tmp/opencode when it exists."""
    base = Path("/tmp/opencode") if Path("/tmp/opencode").is_dir() else Path(tempfile.gettempdir())
    return Path(tempfile.mkdtemp(prefix="test-venv-worker-", dir=str(base)))


def structured_fixture(size=96):
    """An 8-bit RGB image with real 2-D structure.

    A pure linear ramp is invariant under a symmetric moving average, so it
    would make a blur look like a no-op. This mixes a radial ramp with
    high-frequency detail so spatial work produces genuinely new values.
    """
    width = height = size
    pixels = []
    for y in range(height):
        for x in range(width):
            dx = x - width / 2.0
            dy = y - height / 2.0
            radial = min(255.0, ((dx * dx + dy * dy) ** 0.5) * 3.0)
            fine = ((x * 13 + y * 7) % 17) * 1.2
            value = int(max(0, min(255, radial + fine)))
            pixels.append((value, (value * 3) % 256, (value * 7) % 256))
    image = Image.new("RGB", (width, height))
    image.putdata(pixels)
    return image


def file_sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def distinct_levels(path, channel=None):
    """Distinct sample values in a TIFF, read with the venv's tifffile."""
    import subprocess

    script = (
        "import sys, tifffile, numpy;"
        "a = tifffile.imread(sys.argv[1]);"
        "c = int(sys.argv[2]);"
        "a = a if c < 0 else a[..., c];"
        "print(len(numpy.unique(a)))"
    )
    handle, name = tempfile.mkstemp(suffix=".py")
    os.close(handle)
    Path(name).write_text(script)
    try:
        run = subprocess.run(
            [str(venv_worker.VENV_PYTHON), name, str(path), str(-1 if channel is None else channel)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        return int(run.stdout.strip())
    finally:
        Path(name).unlink()


IDENTITY_LUT = [[float(i) for i in range(256)] for _ in range(3)]


class FloatPipelineTests(unittest.TestCase):
    """Criterion A: the float pipeline adds no quantisation of its own."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name, image):
        path = self.tmp / name
        image.save(str(path), format="TIFF")
        return path

    def _lut_recipe(self):
        # A gentle chain whose composed float values are not integers, so an
        # 8-bit write must round them and a 16-bit write must not.
        return Recipe(
            ops=[
                {"op": "neutral", "v": 1, "gains": [1.0137, 1.0, 0.9871]},
                {"op": "levels", "v": 1, "black": 3, "mid": 1.117, "white": 251},
            ]
        )

    @NEEDS_VENV
    def test_deep_write_preserves_float_values_an_8bit_write_would_round(self):
        source = self._write("src.tif", structured_fixture())
        recipe = self._lut_recipe()
        deep = self.tmp / "deep.tif"
        shallow = self.tmp / "shallow.tif"

        deep_result = render_module.render_file(source, recipe, deep, depth="48")
        shallow_result = render_module.render_file(source, recipe, shallow, depth="8")
        self.assertTrue(deep_result["success"], deep_result["error"])
        self.assertTrue(shallow_result["success"], shallow_result["error"])
        self.assertEqual(deep_result["backend"], "venv")
        self.assertEqual(shallow_result["backend"], "pil")

        deep_count = distinct_levels(deep)
        shallow_count = distinct_levels(shallow)
        # The 16-bit write keeps distinctions the 8-bit write collapses.
        self.assertGreater(deep_count, shallow_count)

    @NEEDS_VENV
    def test_the_worker_write_names_its_photometric(self):
        """PR #154 probe: the worker's ``imwrite`` passes ``photometric``
        (as ``heal_venv_script.py`` does), so the tag never depends on
        tifffile guessing it from the array."""
        rgb_source = self._write("src.tif", structured_fixture())
        grey_source = self._write("src-grey.tif", structured_fixture().convert("L"))
        rgb = self.tmp / "rgb.tif"
        grey = self.tmp / "grey.tif"

        result = render_module.render_file(
            rgb_source, self._lut_recipe(), rgb, depth="48"
        )
        self.assertTrue(result["success"], result["error"])
        result = render_module.render_file(
            grey_source, self._lut_recipe(), grey, depth="16"
        )
        self.assertTrue(result["success"], result["error"])

        with Image.open(rgb) as deep:
            self.assertEqual(deep.tag_v2[262], 2)      # PhotometricInterpretation
        with Image.open(grey) as shallow:
            self.assertEqual(shallow.tag_v2[262], 1)   # 2 = RGB, 1 = MinIsBlack

    @NEEDS_VENV
    def test_deep_render_is_an_upconversion_of_an_8bit_source(self):
        source = self._write("src.tif", structured_fixture())
        result = render_module.render_file(
            source, self._lut_recipe(), self.tmp / "deep.tif", depth="48"
        )
        self.assertTrue(result["success"], result["error"])
        self.assertEqual(result["bits_per_sample"], [16, 16, 16])
        # The honesty label lives in the file itself, where a reader sees it.
        with Image.open(str(self.tmp / "deep.tif")) as written:
            tag = written.tag_v2.get(270) or ""
        self.assertIn(CAPTURE_NOTE, str(tag))


class DistinctLevelTests(unittest.TestCase):
    """Criteria B and C: where distinct levels can and cannot exceed the source."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    @NEEDS_VENV
    def test_value_generating_step_survives_at_depth(self):
        """Criterion B. A spatial step lands between the source's own steps."""
        source = self.tmp / "src.tif"
        structured_fixture().save(str(source), format="TIFF")
        target = self.tmp / "deep.tif"

        remote = venv_worker.request(
            "render",
            input=str(source),
            output=str(target),
            depth="48",
            description=f"Densilume Studio test output. {CAPTURE_NOTE}",
            luts=IDENTITY_LUT,
            spatial={"blur_radius": 2},
        )
        self.assertEqual(remote["bits_per_sample"], [16, 16, 16])
        counts = [distinct_levels(target, channel) for channel in range(3)]
        for count in counts:
            self.assertGreater(
                count,
                256,
                "a spatial step must yield more distinct levels than an 8-bit "
                f"write can hold; got {counts}",
            )

    @NEEDS_VENV
    def test_pure_lut_run_is_bounded_by_its_source(self):
        """Criterion C. Assert the bound; it is correct behaviour, not a defect."""
        source = self.tmp / "src.tif"
        image = structured_fixture()
        image.save(str(source), format="TIFF")
        target = self.tmp / "deep.tif"

        render_module.render_file(
            source,
            Recipe(ops=[{"op": "levels", "v": 1, "black": 5, "mid": 1.2, "white": 250}]),
            target,
            depth="48",
        )
        for channel in range(3):
            source_count = distinct_levels(source, channel)
            out_count = distinct_levels(target, channel)
            self.assertLessEqual(
                out_count,
                source_count,
                "a pure per-channel lookup must never invent values: "
                f"channel {channel} has {out_count} out of {source_count}",
            )


class ParityTests(unittest.TestCase):
    """Criterion D: the 8-bit render matches the PIL path within 1 LSB."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_8bit_output_matches_the_pil_path(self):
        source = self.tmp / "src.tif"
        structured_fixture().save(str(source), format="TIFF")
        recipe = Recipe(
            ops=[
                {"op": "neutral", "v": 1, "gains": [1.04, 1.0, 0.96]},
                {"op": "levels", "v": 1, "black": 8, "mid": 1.25, "white": 248},
            ]
        )
        target = self.tmp / "out8.tif"
        result = render_module.render_file(source, recipe, target, depth="8")
        self.assertTrue(result["success"], result["error"])

        with Image.open(str(source)) as original:
            expected, _steps = render_module.render(original.copy(), recipe)
        with Image.open(str(target)) as written:
            actual = written.convert("RGB")
        self.assertEqual(expected.size, actual.size)
        for expected_pixel, actual_pixel in zip(expected.getdata(), actual.getdata()):
            for channel in range(3):
                self.assertLessEqual(
                    abs(expected_pixel[channel] - actual_pixel[channel]), 1
                )


class FallbackTests(unittest.TestCase):
    """Without the venv the caller gets an honest result, never an exception."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_deep_render_falls_back_honestly_when_the_venv_is_missing(self):
        source = self.tmp / "src.tif"
        structured_fixture().save(str(source), format="TIFF")
        before = file_sha256(source)
        target = self.tmp / "out.tif"

        # The fallback is driven by a failing request, not by ``available()``:
        # render_file tries the deep path and reports why it could not run.
        with mock.patch.object(
            venv_worker,
            "request",
            side_effect=venv_worker.VenvWorkerError("venv python not found"),
        ):
            result = render_module.render_file(
                source,
                Recipe(ops=[{"op": "levels", "v": 1, "black": 2, "mid": 1.1, "white": 253}]),
                target,
                depth="48",
            )
        self.assertTrue(result["success"], "a missing venv must not fail the render")
        self.assertEqual(result["backend"], "pil")
        self.assertEqual(result["bits_per_sample"], 8)
        self.assertTrue(result["error"], "the fallback must say why it ran")
        self.assertIn("deep render unavailable", result["error"])
        self.assertEqual(file_sha256(source), before)

    def test_unsupported_depth_is_reported_not_raised(self):
        source = self.tmp / "src.tif"
        structured_fixture().save(str(source), format="TIFF")
        result = render_module.render_file(
            source, Recipe(ops=[]), self.tmp / "out.tif", depth="32"
        )
        self.assertFalse(result["success"])
        self.assertIn("not supported", result["error"])

    def test_original_bytes_are_never_touched(self):
        source = self.tmp / "src.tif"
        structured_fixture().save(str(source), format="TIFF")
        before = file_sha256(source)
        for depth in ("8", "16", "48"):
            result = render_module.render_file(
                source,
                Recipe(ops=[{"op": "levels", "v": 1, "black": 1, "mid": 1.05, "white": 254}]),
                self.tmp / f"out{depth}.tif",
                depth=depth,
            )
            self.assertTrue(result["success"], result["error"])
        self.assertEqual(file_sha256(source), before)


class WorkerLifecycleTests(unittest.TestCase):
    """The worker survives a crash mid-request and reports the failure."""

    @NEEDS_VENV
    def test_probe_and_ping(self):
        self.assertTrue(venv_worker.available())
        self.assertEqual(venv_worker.request("ping")["protocol"], 1)

    @NEEDS_VENV
    def test_crash_mid_request_is_reported_and_the_worker_restarts(self):
        worker = venv_worker.VenvWorker()
        try:
            worker.start()
            first_pid = worker.pid
            self.assertIsNotNone(first_pid)

            # Kill the child out from under the client: the pending request
            # must fail honestly, and the next one must work again.
            os.kill(first_pid, 9)
            with self.assertRaises(venv_worker.VenvWorkerError) as caught:
                worker.request("ping", timeout=10)
            message = str(caught.exception).lower()
            self.assertTrue(
                "crashed" in message or "closed its output" in message,
                f"the failure must name what happened, got: {caught.exception}",
            )
            self.assertIn("restarted", message)

            self.assertEqual(worker.request("ping", timeout=30)["protocol"], 1)
            self.assertNotEqual(worker.pid, first_pid)
        finally:
            worker.close()

    @NEEDS_VENV
    def test_unknown_operation_fails_without_killing_the_worker(self):
        with self.assertRaises(venv_worker.VenvWorkerError):
            venv_worker.request("definitely-not-an-operation")
        self.assertEqual(venv_worker.request("ping")["protocol"], 1)

    def test_bad_request_arguments_raise_value_error(self):
        with self.assertRaises(ValueError):
            venv_worker.request("")
        worker = venv_worker.VenvWorker()
        with self.assertRaises(ValueError):
            worker.request("ping", timeout=-1)
        with self.assertRaises(ValueError):
            worker.request("ping", timeout=True)


class LatencyReportTests(unittest.TestCase):
    """Cold and warm call latency, recorded on the ticket and in the PR."""

    @NEEDS_VENV
    def test_cold_and_warm_latency_are_measured(self):
        import time

        venv_worker.shutdown()
        source = make_scratch_dir() / "src.tif"
        structured_fixture(size=64).save(str(source), format="TIFF")
        recipe = Recipe(ops=[{"op": "levels", "v": 1, "black": 4, "mid": 1.2, "white": 250}])

        start = time.monotonic()
        cold = render_module.render_file(source, recipe, source.parent / "cold.tif", depth="48")
        cold_seconds = time.monotonic() - start

        start = time.monotonic()
        warm = render_module.render_file(source, recipe, source.parent / "warm.tif", depth="48")
        warm_seconds = time.monotonic() - start

        self.assertTrue(cold["success"], cold["error"])
        self.assertTrue(warm["success"], warm["error"])
        self.assertIsNotNone(cold_seconds)
        self.assertIsNotNone(warm_seconds)
        # Recorded for the PR; the assertion only pins that a measurement ran.
        print(f"\n  [latency] cold={cold_seconds:.3f}s warm={warm_seconds:.3f}s")


if __name__ == "__main__":
    unittest.main()
