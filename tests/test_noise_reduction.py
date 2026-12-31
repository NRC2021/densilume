"""Issue #97 — edge-preserving grain and noise reduction.

The ``noise_reduction`` op (``studio/ops/noise_reduction.py``) runs OpenCV
non-local means in the filmscan venv (``studio/denoise_venv_script.py``,
driven by ``studio/denoise.py``) and falls back to the existing median
filter, saying which engine ran.

Acceptance (the issue's "## Tests" boxes):

- Venv path: noise sigma on flat patches drops by at least 40%, while the
  edge 10-90% rise distance changes by less than 10% on a fixture --
  ``VenvDenoiseTests`` (skipped when the filmscan venv cannot run it).
- The fallback is labelled -- ``FallbackTests`` (always run), and every
  render records which engine ran (``EngineRecordTests``): the panel note
  names it after each live preview, a save that ran the fallback says so,
  and a saved file's TIFF description and a raw archive's fingerprint
  record it (issue #85's engine log, from PR #154).

Also: the availability probe runs the real denoise code path, so a venv
whose OpenCV lacks the call is reported unavailable (issue #180's lesson),
it runs once and is cached, and nothing on the GTK side ever runs it --
the window starts it with the startup checks and building the tool never
probes. The original image is never modified. The ``grain`` op v1 stays.

Run from the repo root:

    python3 -m unittest tests.test_noise_reduction -v
"""

import contextlib
import os
import random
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

from PIL import Image  # noqa: E402

from studio import adjust, denoise, edit_io, ops, raw_archive, startup  # noqa: E402
from studio import render as render_module  # noqa: E402
from studio.ops import grain as grain_op  # noqa: E402
from studio.ops import noise_reduction  # noqa: E402
from studio.recipe import Recipe  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Fixture geometry: a soft vertical edge (70 -> 180 over 6 px at x = 160)
#: with Gaussian noise; flat patches either side of it.
WIDTH, HEIGHT = 320, 240
DARK, LIGHT = 70, 180
LEFT_PATCH = (20, 120)
RIGHT_PATCH = (200, 300)
NOISE_SIGMA = 8.0

#: The issue's acceptance thresholds.
MIN_SIGMA_DROP = 0.40
MAX_RISE_CHANGE = 0.10


def _gtk_available() -> bool:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        return True
    except Exception:
        return False


GTK_AVAILABLE = _gtk_available()

#: Probed once at import, like the other venv tests (``tests/test_inpaint.py``).
VENV_AVAILABLE = denoise.available()


def make_fixture(mode="RGB", seed=97):
    """The soft-edge fixture with seeded Gaussian noise ("RGB" or "L")."""
    rng = random.Random(seed)
    channels = 3 if mode == "RGB" else 1
    profile = [
        DARK + (LIGHT - DARK) * min(1.0, max(0.0, (x - 157) / 6.0)) for x in range(WIDTH)
    ]
    pixels = []
    for _y in range(HEIGHT):
        for x in range(WIDTH):
            values = tuple(
                min(255, max(0, int(round(profile[x] + rng.gauss(0.0, NOISE_SIGMA)))))
                for _ in range(channels)
            )
            pixels.append(values if channels == 3 else values[0])
    image = Image.new(mode, (WIDTH, HEIGHT))
    image.putdata(pixels)
    return image


def _lightness_rows(image):
    grey = image if image.mode == "L" else image.convert("L")
    data = list(grey.tobytes())
    return [data[y * WIDTH:(y + 1) * WIDTH] for y in range(HEIGHT)]


def flat_sigma(image):
    """Mean standard deviation of lightness over the two flat patches."""
    rows = _lightness_rows(image)
    sigmas = []
    for start, stop in (LEFT_PATCH, RIGHT_PATCH):
        values = [v for row in rows for v in row[start:stop]]
        mean = sum(values) / len(values)
        sigmas.append((sum((v - mean) ** 2 for v in values) / len(values)) ** 0.5)
    return sum(sigmas) / len(sigmas)


def rise_distance(image):
    """10-90% rise distance, in pixels, of the column-mean lightness profile."""
    rows = _lightness_rows(image)
    profile = [sum(row[x] for row in rows) / HEIGHT for x in range(WIDTH)]
    low = sum(profile[LEFT_PATCH[0]:LEFT_PATCH[1]]) / (LEFT_PATCH[1] - LEFT_PATCH[0])
    high = sum(profile[RIGHT_PATCH[0]:RIGHT_PATCH[1]]) / (RIGHT_PATCH[1] - RIGHT_PATCH[0])

    def crossing(fraction):
        target = low + fraction * (high - low)
        for x in range(LEFT_PATCH[1], RIGHT_PATCH[0]):
            if profile[x] < target <= profile[x + 1]:
                return x + (target - profile[x]) / (profile[x + 1] - profile[x])
        raise AssertionError(f"profile never crosses {fraction:.0%}")

    return crossing(0.9) - crossing(0.1)


def unavailable_status(reason=denoise.REASON_NO_VENV):
    return {"available": False, "engine": denoise.ENGINE_MEDIAN, "reason": reason}


def available_status():
    return {"available": True, "engine": denoise.ENGINE_NLM, "reason": None}


class _CacheResetMixin:
    """Run each test with an empty probe cache, restored afterwards."""

    def reset_probe_cache(self):
        saved = denoise._CHECK_CACHE
        denoise._CHECK_CACHE = None
        self.addCleanup(setattr, denoise, "_CHECK_CACHE", saved)


class _ScratchMixin:
    def make_scratch(self):
        tmp = Path(tempfile.mkdtemp(prefix="pn-denoise-", dir=_SCRATCH_BASE))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        return tmp


# --- acceptance 1: the venv path ---------------------------------------------


@unittest.skipUnless(VENV_AVAILABLE, "the filmscan venv cannot run OpenCV denoising")
class VenvDenoiseTests(unittest.TestCase):
    """Acceptance 1: noise drops on flat patches, the edge keeps its rise."""

    def assert_noise_drops_and_edge_holds(self, mode):
        image = make_fixture(mode)
        result = noise_reduction.render(image, {"luminance": 50, "color": 50})
        self.assertEqual(result["engine"], denoise.ENGINE_NLM)
        out = result["image"]
        drop = 1.0 - flat_sigma(out) / flat_sigma(image)
        change = abs(rise_distance(out) / rise_distance(image) - 1.0)
        self.assertGreaterEqual(drop, MIN_SIGMA_DROP, f"{mode}: sigma dropped {drop:.0%}")
        self.assertLess(change, MAX_RISE_CHANGE, f"{mode}: rise changed {change:.1%}")

    def test_rgb_noise_drops_and_edge_holds(self):
        self.assert_noise_drops_and_edge_holds("RGB")

    def test_greyscale_noise_drops_and_edge_holds(self):
        self.assert_noise_drops_and_edge_holds("L")

    def test_the_fixture_tells_it_apart_from_the_median_filter(self):
        """Today's median filter fails the edge criterion on the same fixture."""
        image = make_fixture("RGB")
        median = denoise.fallback(image, 100, 100)
        change = abs(rise_distance(median) / rise_distance(image) - 1.0)
        self.assertGreater(change, MAX_RISE_CHANGE)

    def test_result_names_the_venv_engine(self):
        result = denoise.denoise(make_fixture("RGB"), 30, 30, 50)
        self.assertEqual(result["engine"], denoise.ENGINE_NLM)
        self.assertIsNone(result["reason"])
        self.assertEqual(result["note"], denoise.ENGINE_NLM_NOTE)
        self.assertEqual(result["image"].mode, "RGB")

    def test_original_is_never_modified_and_output_is_deterministic(self):
        image = make_fixture("RGB")
        before = image.tobytes()
        first = noise_reduction.apply_pil(image, {"luminance": 40, "color": 20})
        second = noise_reduction.apply_pil(image, {"luminance": 40, "color": 20})
        self.assertEqual(image.tobytes(), before)
        self.assertIsNot(first, image)
        self.assertEqual(first.tobytes(), second.tobytes())

    def test_detail_puts_edge_detail_back(self):
        """More detail keeps the edge band closer to the original."""
        image = make_fixture("L")
        soft = denoise.denoise(image, 100, 0, 0)["image"]
        sharp = denoise.denoise(image, 100, 0, 100)["image"]

        def edge_band_error(out):
            a, b = list(image.tobytes()), list(out.tobytes())
            cols = range(150, 171)
            diffs = [abs(a[y * WIDTH + x] - b[y * WIDTH + x]) for y in range(HEIGHT) for x in cols]
            return sum(diffs) / len(diffs)

        self.assertLess(edge_band_error(sharp), edge_band_error(soft))
        # Flat areas keep their noise reduction whatever the detail.
        self.assertLess(flat_sigma(sharp), (1.0 - MIN_SIGMA_DROP) * flat_sigma(image))


@unittest.skipUnless(VENV_AVAILABLE, "the filmscan venv cannot run OpenCV denoising")
class ProbeTestsWhatIsCalledTests(_ScratchMixin, unittest.TestCase):
    """Issue #180's lesson: the probe runs the real calls, not just imports.

    A stand-in ``cv2`` on PYTHONPATH implements everything the denoise path
    calls except, in one case, ``fastNlMeansDenoisingColored``. Without it
    the probe must say unavailable; with it, available.
    """

    FAKE_CV2 = '''
import numpy
COLOR_RGB2BGR, COLOR_BGR2RGB, COLOR_RGB2GRAY, CV_32F = 4, 5, 7, 5
def cvtColor(src, code):
    if src.ndim == 3 and code == COLOR_RGB2GRAY:
        return src[:, :, 0].copy()
    return src.copy()
def fastNlMeansDenoising(src, dst, h, template, search):
    return src.copy()
def Sobel(src, depth, dx, dy, ksize=3):
    return numpy.zeros(src.shape, numpy.float32)
def GaussianBlur(src, size, sigma):
    return src.copy()
'''

    COLORED = '''
def fastNlMeansDenoisingColored(src, dst, h, hc, template, search):
    return src.copy()
'''

    def probe_with_fake_cv2(self, source):
        tmp = self.make_scratch()
        (tmp / "cv2.py").write_text(source)
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(tmp)}):
            return denoise._probe()

    def test_opencv_without_the_denoise_call_is_unavailable(self):
        status = self.probe_with_fake_cv2(self.FAKE_CV2)
        self.assertFalse(status["available"])
        self.assertEqual(status["reason"], denoise.REASON_PROBE_FAILED)

    def test_opencv_with_the_denoise_call_is_available(self):
        status = self.probe_with_fake_cv2(self.FAKE_CV2 + self.COLORED)
        self.assertTrue(status["available"])


# --- acceptance 2: the labelled fallback --------------------------------------


class FallbackTests(_ScratchMixin, unittest.TestCase):
    """Acceptance 2: the median fallback runs, is labelled, and says why."""

    def setUp(self):
        self.image = Image.radial_gradient("L").convert("RGB").resize((48, 32))

    def run_with_status(self, status, *args):
        with mock.patch.object(denoise, "check", return_value=status):
            return denoise.denoise(self.image, *args)

    def test_unavailable_venv_runs_the_median_filter_and_says_so(self):
        result = self.run_with_status(unavailable_status(), 50, 0, 50)
        self.assertEqual(result["engine"], denoise.ENGINE_MEDIAN)
        self.assertEqual(result["reason"], denoise.REASON_NO_VENV)
        self.assertEqual(
            result["note"],
            "Noise reduction: median-filter fallback — the filmscan venv is not installed.",
        )
        self.assertEqual(
            result["image"].tobytes(), adjust.reduce_grain(self.image, 4).tobytes()
        )

    def test_the_op_reports_the_fallback_engine_and_its_note(self):
        with mock.patch.object(denoise, "check", return_value=unavailable_status()):
            result = noise_reduction.render(self.image, {"luminance": 20})
        self.assertEqual(result["engine"], noise_reduction.ENGINE_MEDIAN)
        self.assertIn("median-filter fallback", result["note"])
        self.assertEqual(set(noise_reduction.ENGINE_NOTES), {noise_reduction.ENGINE_MEDIAN})

    def test_median_strength_follows_the_stronger_setting(self):
        for (luminance, color), expected in (
            ((0, 0), 0),
            ((1, 0), 1),
            ((50, 0), 4),
            ((0, 100), 7),
            ((30, 60), 5),
            ((100, 100), 7),
        ):
            with self.subTest(luminance=luminance, color=color):
                self.assertEqual(denoise.median_strength(luminance, color), expected)

    def test_colour_only_still_filters(self):
        result = self.run_with_status(unavailable_status(), 0, 40, 50)
        self.assertEqual(
            result["image"].tobytes(), adjust.reduce_grain(self.image, 3).tobytes()
        )

    def test_a_failed_venv_run_falls_back_with_its_reason(self):
        tmp = self.make_scratch()
        script = tmp / "fails.py"
        script.write_text("import sys\nsys.exit(1)\n")
        with mock.patch.object(denoise, "VENV_PYTHON", Path(sys.executable)), \
                mock.patch.object(denoise, "VENV_SCRIPT", script):
            result = self.run_with_status(available_status(), 50, 50, 50)
        self.assertEqual(result["engine"], denoise.ENGINE_MEDIAN)
        self.assertEqual(result["reason"], denoise.REASON_RUN_FAILED)
        self.assertIn(denoise.REASON_RUN_FAILED, result["note"])

    def test_a_wrong_sized_venv_output_falls_back(self):
        tmp = self.make_scratch()
        script = tmp / "tiny.py"
        script.write_text(
            "import sys\nfrom PIL import Image\n"
            "Image.new('RGB', (1, 1)).save(sys.argv[2], format='TIFF')\n"
        )
        with mock.patch.object(denoise, "VENV_PYTHON", Path(sys.executable)), \
                mock.patch.object(denoise, "VENV_SCRIPT", script):
            result = self.run_with_status(available_status(), 50, 50, 50)
        self.assertEqual(result["engine"], denoise.ENGINE_MEDIAN)
        self.assertEqual(result["reason"], denoise.REASON_RUN_FAILED)

    def test_a_timed_out_venv_run_falls_back(self):
        import subprocess

        def timed_out(*args, **kwargs):
            raise subprocess.TimeoutExpired(args[0], denoise.VENV_TIMEOUT)

        with mock.patch.object(denoise.subprocess, "run", timed_out):
            result = self.run_with_status(available_status(), 50, 50, 50)
        self.assertEqual(result["engine"], denoise.ENGINE_MEDIAN)
        self.assertEqual(result["reason"], denoise.REASON_TIMED_OUT)

    def test_the_original_is_never_modified(self):
        before = self.image.tobytes()
        result = self.run_with_status(unavailable_status(), 80, 80, 50)
        self.assertEqual(self.image.tobytes(), before)
        self.assertIsNot(result["image"], self.image)

    def test_other_modes_come_back_in_a_work_mode(self):
        """As the ``grain`` op does: L stays L, anything else becomes RGB."""
        for mode, expected in (("L", "L"), ("RGB", "RGB"), ("RGBA", "RGB"), ("P", "RGB")):
            with self.subTest(mode=mode):
                with mock.patch.object(denoise, "check", return_value=unavailable_status()):
                    out = denoise.denoise(self.image.convert(mode), 30, 0, 50)["image"]
                self.assertEqual(out.mode, expected)


# --- the availability probe ----------------------------------------------------


class ProbeTests(_CacheResetMixin, _ScratchMixin, unittest.TestCase):
    """The probe: what it runs, its cache, and that the UI never waits on it."""

    def setUp(self):
        self.reset_probe_cache()

    def test_a_missing_venv_python_never_starts_a_subprocess(self):
        with mock.patch.object(denoise, "VENV_PYTHON", Path("/nonexistent/python")), \
                mock.patch.object(denoise.subprocess, "run", side_effect=AssertionError):
            status = denoise.check()
        self.assertEqual(status, unavailable_status(denoise.REASON_NO_VENV))

    def run_probe_script(self, exit_code):
        tmp = self.make_scratch()
        argv_file = tmp / "argv.txt"
        script = tmp / "probe.py"
        script.write_text(
            "import sys\n"
            f"open({str(argv_file)!r}, 'w').write(' '.join(sys.argv[1:]))\n"
            f"sys.exit({exit_code})\n"
        )
        with mock.patch.object(denoise, "VENV_PYTHON", Path(sys.executable)), \
                mock.patch.object(denoise, "VENV_SCRIPT", script):
            status = denoise._probe()
        return status, argv_file.read_text()

    def test_the_probe_runs_the_venv_scripts_probe_mode(self):
        status, argv = self.run_probe_script(0)
        self.assertEqual(argv, "--probe")
        self.assertEqual(status, available_status())

    def test_a_failing_probe_means_the_fallback(self):
        for code in (1, 3):
            with self.subTest(exit_code=code):
                status, _argv = self.run_probe_script(code)
                self.assertEqual(status, unavailable_status(denoise.REASON_PROBE_FAILED))

    def test_the_probe_runs_once_however_many_threads_ask(self):
        calls = []

        def slow_probe():
            calls.append(threading.current_thread())
            time.sleep(0.1)
            return available_status()

        answers = []
        with mock.patch.object(denoise, "_probe", slow_probe):
            threads = [
                threading.Thread(target=lambda: answers.append(denoise.check()))
                for _ in range(5)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5)
            again = denoise.check()
        self.assertEqual(len(calls), 1)
        self.assertEqual(answers, [available_status()] * 5)
        self.assertEqual(again, available_status())

    def test_cached_check_never_probes(self):
        with mock.patch.object(denoise, "_probe", side_effect=AssertionError("probed")):
            self.assertIsNone(denoise.cached_check())
        with mock.patch.object(denoise, "_probe", return_value=available_status()):
            denoise.check()
        self.assertEqual(denoise.cached_check(), available_status())


# --- which engine ran: the engine log (issue #85, PR #154) -------------------


#: Active noise reduction (luminance on, colour off).
ACTIVE = {"luminance": 40.0, "color": 0.0, "detail": 50.0}


class EngineRecordTests(_ScratchMixin, unittest.TestCase):
    """Every render that runs records its engine, and a save says so."""

    def setUp(self):
        self.image = Image.radial_gradient("L").convert("RGB").resize((48, 32))
        self.tmp = self.make_scratch()

    def fallback(self):
        """The venv is unavailable: the median filter runs."""
        return mock.patch.object(denoise, "check", return_value=unavailable_status())

    @contextlib.contextmanager
    def venv(self):
        """The venv runs (stubbed: its result is a copy of the input)."""
        with mock.patch.object(denoise, "check", return_value=available_status()), \
                mock.patch.object(
                    denoise, "run_venv",
                    side_effect=lambda image, *args: (adjust._work_copy(image), None),
                ):
            yield

    def recipe(self):
        return Recipe(ops=[{"op": "noise_reduction", "v": 1, **ACTIVE}])

    def source(self):
        src = self.tmp / "src.tiff"
        self.image.save(src, format="TIFF")
        return src

    def test_the_fallback_records_pil_median(self):
        with self.fallback(), ops.recording_engines() as engines:
            noise_reduction.apply_pil(self.image, ACTIVE)
        self.assertEqual(engines, {"noise_reduction": denoise.ENGINE_MEDIAN})

    def test_the_venv_records_cv2_nlmeans(self):
        with self.venv(), ops.recording_engines() as engines:
            noise_reduction.apply_pil(self.image, ACTIVE)
        self.assertEqual(engines, {"noise_reduction": denoise.ENGINE_NLM})

    def test_a_failed_venv_run_records_the_fallback(self):
        with mock.patch.object(denoise, "check", return_value=available_status()), \
                mock.patch.object(
                    denoise, "run_venv", return_value=(None, denoise.REASON_RUN_FAILED)
                ), ops.recording_engines() as engines:
            noise_reduction.apply_pil(self.image, ACTIVE)
        self.assertEqual(engines, {"noise_reduction": denoise.ENGINE_MEDIAN})

    def test_identity_records_nothing(self):
        with ops.recording_engines() as engines:
            noise_reduction.apply_pil(self.image, {})
            noise_reduction.apply_pil(self.image, {"detail": 80.0})
        self.assertEqual(engines, {})

    def test_the_save_note_is_one_fixed_sentence(self):
        """The engine log holds the engine, not the reason, so the save
        message's sentence must not carry a reason placeholder."""
        notes = ops.engine_notes({"noise_reduction": denoise.ENGINE_MEDIAN})
        self.assertEqual(
            notes,
            [
                "Noise reduction: median-filter fallback — non-local means in "
                "the filmscan venv did not run."
            ],
        )
        self.assertEqual(ops.engine_notes({"noise_reduction": denoise.ENGINE_NLM}), [])

    def test_render_file_reports_and_describes_the_engine(self):
        src = self.source()
        before = src.read_bytes()
        with self.fallback():
            result = render_module.render_file(src, self.recipe(), self.tmp / "out.tiff")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["engines"], {"noise_reduction": "pil-median"})
        with Image.open(self.tmp / "out.tiff") as out:
            description = out.tag_v2.get(270)
        self.assertIn("engines noise_reduction=pil-median", description)
        self.assertEqual(src.read_bytes(), before)

    def test_the_save_message_names_the_fallback(self):
        with self.fallback():
            result = edit_io.save_edit(str(self.source()), self.recipe())
        self.assertTrue(result["ok"], result)
        self.assertIn(denoise.ENGINE_MEDIAN_NOTE, result["message"])

    def test_the_save_message_is_empty_when_the_venv_ran(self):
        with self.venv():
            result = edit_io.save_edit(str(self.source()), self.recipe())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["message"], "")

    def test_the_fingerprint_records_the_engine(self):
        with self.fallback():
            fingerprint = raw_archive.render_fingerprint(self.source(), self.recipe())
        self.assertEqual(fingerprint["engines"], {"noise_reduction": "pil-median"})

    def test_the_archive_save_message_names_the_fallback(self):
        archive = self.tmp / "archive"
        exported = raw_archive.export_raw_archive(str(self.source()), str(archive))
        self.assertTrue(exported["ok"], exported)

        class Page:
            def register_opener(self, opener, patterns, label):
                self.opener = opener

            def get_working_space(self):
                return "srgb"

            def _toast(self, text):
                raise AssertionError(text)

        page = Page()
        raw_archive.attach_to_edit_page(page)
        target = page.opener(str(archive))
        self.assertIsNotNone(target)
        with self.fallback():
            result = target.save(self.recipe())
        self.assertTrue(result["ok"], result)
        self.assertIn(denoise.ENGINE_MEDIAN_NOTE, result["message"])

    def test_the_live_render_tags_its_result_with_the_engine(self):
        import studio.ui.live_preview as live_preview

        with self.fallback():
            out = live_preview._default_render(self.image, self.recipe())
        self.assertEqual(
            out.info[ops.ENGINES_INFO_KEY], {"noise_reduction": "pil-median"}
        )
        self.assertNotIn(ops.ENGINES_INFO_KEY, self.image.info)


# --- the op ------------------------------------------------------------------


class OpTests(unittest.TestCase):
    """The op contract, its registration and the untouched ``grain`` op."""

    def setUp(self):
        self.image = Image.radial_gradient("L").convert("RGB").resize((40, 30))

    def test_registered_in_the_grain_and_noise_slot(self):
        self.assertIs(ops.REGISTRY["noise_reduction"], noise_reduction)
        order = ops.CANONICAL_ORDER
        self.assertEqual(order.index("noise_reduction"), order.index("grain") + 1)
        self.assertEqual(order.index("sharpen"), order.index("noise_reduction") + 1)

    def test_defaults_and_validation(self):
        self.assertEqual(
            noise_reduction.validate({}), {"luminance": 0.0, "color": 0.0, "detail": 50.0}
        )
        for bad in (
            {"luminance": -1},
            {"luminance": 100.5},
            {"color": 101},
            {"detail": -0.1},
            {"color": "lots"},
            {"strength": 3},
        ):
            with self.subTest(params=bad):
                with self.assertRaises(ValueError):
                    noise_reduction.validate(bad)

    def test_identity_runs_nothing(self):
        self.assertTrue(noise_reduction.is_identity({}))
        self.assertTrue(noise_reduction.is_identity({"detail": 90}))
        self.assertFalse(noise_reduction.is_identity({"color": 1}))
        with mock.patch.object(denoise, "denoise", side_effect=AssertionError("ran")):
            result = noise_reduction.render(self.image, {"detail": 90})
        self.assertIsNone(result["engine"])
        self.assertIsNot(result["image"], self.image)
        self.assertEqual(result["image"].tobytes(), self.image.tobytes())

    def test_apply_pil_returns_the_denoised_image(self):
        sentinel = Image.new("RGB", (40, 30))
        with mock.patch.object(
            denoise, "denoise", return_value={"image": sentinel, "engine": "x", "reason": None}
        ) as called:
            out = noise_reduction.apply_pil(self.image, {"luminance": 30, "detail": 10})
        self.assertIs(out, sentinel)
        called.assert_called_once_with(self.image, 30.0, 0.0, 10.0)

    def test_renders_in_a_recipe_without_touching_the_original(self):
        from studio import recipe as recipes
        from studio import render

        rec = recipes.Recipe(
            ops=[{"op": "noise_reduction", "v": 1, "luminance": 30, "color": 10}]
        )
        again = recipes.Recipe.from_dict(rec.to_dict())
        self.assertEqual(again.ops, rec.ops)
        before = self.image.tobytes()
        with mock.patch.object(denoise, "check", return_value=unavailable_status()):
            out, steps = render.render(self.image, rec)
        self.assertEqual(steps, ["noise reduction"])
        self.assertEqual(self.image.tobytes(), before)
        self.assertEqual(out.tobytes(), adjust.reduce_grain(self.image, 3).tobytes())

    def test_grain_op_v1_stays_for_old_recipes(self):
        self.assertEqual(grain_op.VERSION, 1)
        self.assertEqual([p.name for p in grain_op.PARAMS], ["strength"])
        self.assertIs(ops.REGISTRY["grain"], grain_op)


# --- the startup check ----------------------------------------------------------


class StartupCheckTests(unittest.TestCase):
    """The probe runs with the startup checks; building them never probes."""

    def test_overlay_lines(self):
        self.assertEqual(startup.NOISE_REDUCTION_STARTED_TEXT, "Checking noise reduction…")
        self.assertEqual(
            startup.describe_noise_reduction_result(available_status()),
            "Noise reduction: edge-preserving (filmscan venv)",
        )
        self.assertEqual(
            startup.describe_noise_reduction_result(unavailable_status()),
            "Noise reduction: median-filter fallback — the filmscan venv is not installed",
        )

    @unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
    def test_the_window_runs_the_probe_as_a_startup_check(self):
        from types import SimpleNamespace

        from studio.ui.window import StudioWindow

        fake_page = SimpleNamespace(get_adapters=lambda: [])
        fake_window = SimpleNamespace(_pages={"convert": fake_page, "queue": fake_page})
        probe = mock.Mock(side_effect=AssertionError("probed while building the checks"))
        with mock.patch.object(denoise, "check", probe):
            checks = StudioWindow._build_startup_checks(fake_window)
        by_id = {check.check_id: check for check in checks}
        noise = by_id[startup.CHECK_NOISE_REDUCTION]
        self.assertIs(noise.probe, probe)
        self.assertEqual(noise.started_text, startup.NOISE_REDUCTION_STARTED_TEXT)
        probe.assert_not_called()


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class PreviewWindowTests(unittest.TestCase):
    """The Preview window: since #158 (PR #245) an exposure keeps noise
    reduction in its ``extra_ops``, so scans apply it like every tool the
    preview shows, and no toast names it as not applied."""

    def test_an_exposure_keeps_it_so_scans_apply_it(self):
        from studio import jobs
        from studio import recipe as recipes
        from studio.ui import preview_window

        panel = recipes.Recipe(
            ops=[
                {"op": "grain", "v": 1, "strength": 3},
                {"op": "noise_reduction", "v": 1, "luminance": 30},
            ]
        )
        self.assertEqual(preview_window._dropped_tool_labels(panel), ["noise reduction"])
        extra = recipes.exposure_extra_ops(panel)
        self.assertEqual([op["op"] for op in extra], ["noise_reduction"])
        exposure = {
            "levels": (0, 1.0, 255), "profile": None, "sharpen": 0.0,
            "grain": 3, "heal": False, "heal_sensitivity": 50,
            "wb_gains": None, "extra_ops": extra,
        }
        self.assertIn("noise reduction", jobs.adjustment_steps(exposure))
        self.assertFalse(hasattr(preview_window, "SAVED_UNAPPLIED_PART"))


# --- the panel tool ------------------------------------------------------------


@unittest.skipUnless(GTK_AVAILABLE, "PyGObject/GTK4 unavailable")
class ToolTests(_CacheResetMixin, unittest.TestCase):
    """The Noise reduction tool beside Grain reduction; it never probes."""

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

    def setUp(self):
        self.reset_probe_cache()
        self.changes = []
        never = mock.patch.object(denoise, "_probe", side_effect=AssertionError("probed"))
        never.start()
        self.addCleanup(never.stop)
        from studio.ui.tools.noise_reduction_tool import NoiseReductionTool

        self.tool = NoiseReductionTool(lambda: self.changes.append(1))

    def test_building_the_tool_never_probes(self):
        self.assertIsNone(denoise.cached_check())

    def test_off_by_default(self):
        self.assertIsNone(self.tool.get_op())
        self.assertFalse(self.tool.detail_row.get_sensitive())
        self.assertFalse(self.tool.note_label.get_visible())

    def test_params_round_trip(self):
        self.tool.set_params({"luminance": 35.0, "color": 10.0, "detail": 70.0})
        self.assertEqual(self.changes, [])
        self.assertEqual(
            self.tool.get_op(),
            {"op": "noise_reduction", "v": 1, "luminance": 35.0, "color": 10.0, "detail": 70.0},
        )
        self.assertTrue(self.tool.detail_row.get_sensitive())
        self.assertTrue(self.tool.note_label.get_visible())
        self.tool.set_params(None)
        self.assertIsNone(self.tool.get_op())

    def test_moving_a_slider_emits(self):
        self.tool.color_row.set_value(20)
        self.assertEqual(self.changes, [1])
        self.assertEqual(self.tool.get_op()["color"], 20.0)

    def test_the_note_follows_the_engine_the_live_render_used(self):
        from studio.ui.tools.noise_reduction_tool import NOISE_REDUCTION_NOTE

        self.tool.set_params({"luminance": 30.0})
        self.assertEqual(self.tool.note_label.get_text(), NOISE_REDUCTION_NOTE)
        self.tool.set_live_engines({"noise_reduction": denoise.ENGINE_MEDIAN})
        self.assertEqual(self.tool.note_label.get_text(), denoise.ENGINE_MEDIAN_NOTE)
        self.tool.set_live_engines({"noise_reduction": denoise.ENGINE_NLM})
        self.assertEqual(self.tool.note_label.get_text(), denoise.ENGINE_NLM_NOTE)
        # A render with noise reduction off (only another op's engine, or
        # nothing) leaves the note alone; none of this is an edit.
        self.tool.set_live_engines({"adaptive_contrast": "pil-usm"})
        self.tool.set_live_engines({})
        self.assertEqual(self.tool.note_label.get_text(), denoise.ENGINE_NLM_NOTE)
        self.assertEqual(self.changes, [])

    def test_the_panel_passes_live_engines_to_the_tool(self):
        from studio.ui.adjust_panel import AdjustmentPanel

        panel = AdjustmentPanel()
        image = Image.new("RGB", (8, 8))
        image.info[ops.ENGINES_INFO_KEY] = {"noise_reduction": denoise.ENGINE_MEDIAN}
        self.assertIs(panel.decorate_live_result(image), image)
        self.assertEqual(
            panel.tools["noise_reduction"].note_label.get_text(),
            denoise.ENGINE_MEDIAN_NOTE,
        )

    def test_sits_beside_grain_reduction(self):
        from studio.ui.tools import TOOL_CLASSES, GrainTool, NoiseReductionTool

        names = list(TOOL_CLASSES)
        self.assertIn(GrainTool, names)
        self.assertEqual(names.index(NoiseReductionTool), names.index(GrainTool) + 1)


if __name__ == "__main__":
    unittest.main()
