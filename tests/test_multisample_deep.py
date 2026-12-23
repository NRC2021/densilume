"""Issue #336: noise reduction by averaging keeps its precision in 16-bit outputs.

``Noise reduction by averaging`` scans one frame N times and averages
the passes. The average is saved at 8 bits; before this issue the 16-,
48- and 64-bit outputs were plain upconversions of that 8-bit file
(every value a multiple of 257), so the finer tones the averaging
measured were rounded away. Now an exposure with N >= 2 averaged passes,
no software adjustments and a deeper output gets that output straight
from the passes (``hdr.average_passes_deep``), each value
``round(mean x 257)``.

Layers (the scanner is ALWAYS stubbed: ``acquire.scan_frame`` writes
synthetic passes and the real ``acquire.scan_frames`` drives it):

1. ``DeepAverageOutputTests`` (venv): passes whose mean falls between
   8-bit levels give a 16-bit output that holds the mean to 16-bit
   rounding, in all three deep depths; passes that agree give exactly
   today's upconversion; the description says it was averaged from N
   8-bit passes and never claims a 16-bit capture; the scan's dpi is
   kept (issue #283); the 8-bit averaged file is byte-identical to the
   one ``hdr.average_passes`` writes and to a run with an 8-bit output;
   a failed precision run falls back to today's upconversion.
2. ``TodaysBehaviourTests``: an exposure with software adjustments,
   any run with the venv probes stubbed off, an 8-bit output and an
   unknown depth make the output (or the error) and its label exactly
   as before (issue Assumptions 2 and 3).
3. ``AveragePassesDeepContractTests``: the ``average_passes_deep``
   contract: unknown depth raises ``ValueError``; too few passes, an
   output that is an input, mismatched sizes, a missing venv and a
   failed venv run are failure results that leave no file behind; the
   venv script rounds every possible sum half to even and puts a level
   every pass agrees on at exactly ``v x 257``.

Issue: https://github.com/NRC2021/densilume/issues/336

Run from the repo root:

    python3 -m unittest tests.test_multisample_deep -v
"""

import array
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.acquire as acquire_module  # noqa: E402
import studio.depth as depth_module  # noqa: E402
import studio.hdr as hdr_module  # noqa: E402
from studio import jobs  # noqa: E402

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

#: Synthetic pass size and dpi (issue #283: the deep file keeps it).
WIDTH, HEIGHT = 160, 120
DPI = 1600

#: Per-pass brightness offsets: the mean of four passes is base + 0.25,
#: a quarter of the way between two 8-bit levels.
QUARTER_OFFSETS = (0, 0, 0, 1)

VENV_READY = hdr_module.venv_available() and depth_module.venv_available()


def make_scratch_dir():
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="multisample-deep-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def base_rgb(x, y):
    """The noise-free scene: a textured colour pattern, every value <= 230.

    Texture on every channel keeps the venv's ECC alignment at the exact
    identity, and no value clips when a pass adds +1.
    """
    return (
        60 + (x * 7 + y * 3) % 120,
        70 + (x * 2 + y * 5) % 110,
        80 + ((x // 8 + y // 8) % 2) * 60 + (x + y) % 17,
    )


def write_pass(path, offset):
    """One synthetic 8-bit RGB pass: the scene plus ``offset`` levels."""
    data = bytearray()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            data.extend(v + offset for v in base_rgb(x, y))
    image = Image.frombytes("RGB", (WIDTH, HEIGHT), bytes(data))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="TIFF", dpi=(DPI, DPI))


def make_exposure(**values):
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
    exposure.update(values)
    return exposure


#: Run BY the venv python: reads the deep TIFF (and the passes) with
#: tifffile and prints one JSON line about it. ``description`` is the
#: FIRST ImageDescription tag: today's 48/64-bit upconversions carry a
#: second one (tifffile's shape JSON), which PIL would report instead.
_VENV_READBACK = r"""
import json, sys
import numpy as np, tifffile
deep_path, depth, passes = sys.argv[1], sys.argv[2], sys.argv[3:]
with tifffile.TiffFile(deep_path) as tif:
    page = tif.pages[0]
    deep = page.asarray()
    tags = page.tags
    description = tags["ImageDescription"].value if "ImageDescription" in tags else None
    x = tags.get("XResolution")
    unit = tags.get("ResolutionUnit")
    dpi = (x.value[0] / x.value[1]) if x is not None else None
info = {
    "shape": list(deep.shape),
    "dtype": str(deep.dtype),
    "description": description,
    "dpi": dpi,
    "unit": int(unit.value) if unit is not None else None,
    "not_multiple_of_257": float(np.mean(deep[..., :3] % 257 != 0)
                                 if deep.ndim == 3 else np.mean(deep % 257 != 0)),
}
if deep.ndim == 3 and deep.shape[2] == 4:
    info["alpha"] = [int(deep[..., 3].min()), int(deep[..., 3].max())]
if passes:
    stack = [tifffile.imread(p).astype(np.uint32) for p in passes]
    if depth == "16-gray":
        stack = [(s[..., 0] * 19595 + s[..., 1] * 38470 + s[..., 2] * 7471
                  + 0x8000) >> 16 for s in stack]
        values = deep.astype(np.float64)
    else:
        values = deep[..., :3].astype(np.float64)
    mean = sum(s.astype(np.float64) for s in stack) / len(stack)
    info["max_error_16bit"] = float(np.abs(values - mean * 257).max())
    info["max_error_8bit_steps"] = float(np.abs(values / 257 - mean).max())
print(json.dumps(info))
"""


def readback(deep_path, depth, passes=()):
    """Shape, dtype, description, dpi and precision of a deep TIFF (venv)."""
    completed = subprocess.run(
        [str(depth_module.VENV_PYTHON), "-c", _VENV_READBACK, str(deep_path), depth]
        + [str(p) for p in passes],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if completed.returncode != 0:
        raise AssertionError(f"venv readback failed: {completed.stderr}")
    return json.loads(completed.stdout.strip().splitlines()[-1])


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def description_of(path):
    """The ImageDescription tag of a TIFF, read by PIL (no pixel decode)."""
    with Image.open(path) as im:
        return im.tag_v2.get(270)


class _MultisampleCase(unittest.TestCase):
    """Stubbed scanner: each ``scan_frame`` call writes the next pass."""

    offsets = QUARTER_OFFSETS

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.scanned = []
        patcher = mock.patch.object(
            acquire_module, "scan_frame", self.fake_scan_frame
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def fake_scan_frame(self, output_path, area_mm, *args, **kwargs):
        offset = self.offsets[len(self.scanned) % len(self.offsets)]
        write_pass(output_path, offset)
        self.scanned.append(str(output_path))
        return {"exit_code": 0, "output_path": str(output_path)}

    def run_exposure(self, depth_id, out="out", passes=4, **values):
        out_dir = self.tmp / out
        out_dir.mkdir(parents=True, exist_ok=True)
        self.scanned = []
        result = jobs.run_exposure(
            make_exposure(multisample=passes, **values),
            str(out_dir),
            "roll_exposure01",
            {"depth": depth_id},
        )
        self.assertTrue(result["ok"], result["error"])
        return result, out_dir


@unittest.skipUnless(VENV_READY, "filmscan venv (cv2/numpy/tifffile) not available")
class DeepAverageOutputTests(_MultisampleCase):
    """The precision path: no adjustments, N >= 2 passes, a deeper output."""

    def test_the_16bit_output_holds_an_average_between_8bit_levels(self):
        result, out_dir = self.run_exposure("48-rgb")
        deep = out_dir / "roll_exposure01.tiff"
        self.assertEqual(result["files"], [str(deep)])
        info = readback(deep, "48-rgb", self.scanned)
        self.assertEqual(info["shape"], [HEIGHT, WIDTH, 3])
        self.assertEqual(info["dtype"], "uint16")
        # Today every value is a multiple of 257 (the 8-bit mean, x 257).
        self.assertGreater(info["not_multiple_of_257"], 0.99)
        # The mean is held to 16-bit rounding (<= half a 16-bit step),
        # far better than one 8-bit step (257).
        self.assertLessEqual(info["max_error_16bit"], 0.5)

    def test_grey_and_rgba_outputs_hold_the_average_too(self):
        for depth_id, shape in (
            ("16-gray", [HEIGHT, WIDTH]),
            ("64-rgba", [HEIGHT, WIDTH, 4]),
        ):
            with self.subTest(depth=depth_id):
                _result, out_dir = self.run_exposure(depth_id, out=depth_id)
                info = readback(
                    out_dir / "roll_exposure01.tiff", depth_id, self.scanned
                )
                self.assertEqual(info["shape"], shape)
                self.assertEqual(info["dtype"], "uint16")
                self.assertGreater(info["not_multiple_of_257"], 0.5)
                self.assertLessEqual(info["max_error_16bit"], 0.5)
                if depth_id == "64-rgba":
                    self.assertEqual(info["alpha"], [65535, 65535])

    def test_the_description_says_averaged_from_n_8bit_passes(self):
        for depth_id in ("16-gray", "48-rgb", "64-rgba"):
            with self.subTest(depth=depth_id):
                _result, out_dir = self.run_exposure(depth_id, out=depth_id)
                text = readback(out_dir / "roll_exposure01.tiff", depth_id)[
                    "description"
                ]
                self.assertIn("Averaged from 4 aligned 8-bit passes", text)
                self.assertIn("Capture is 8-bit", text)
                self.assertEqual(
                    text, hdr_module.AVERAGED_DEEP_DESCRIPTION.format(count=4)
                )
                lowered = text.lower()
                for claim in ("16-bit capture", "48-bit capture", "captured in 16",
                              "captured at 16", "16-bit scan", " ai ", " ice ",
                              "infrared"):
                    self.assertNotIn(claim, lowered)

    def test_the_deep_output_keeps_the_scan_dpi(self):
        for depth_id in ("16-gray", "48-rgb", "64-rgba"):
            with self.subTest(depth=depth_id):
                _result, out_dir = self.run_exposure(depth_id, out=depth_id)
                info = readback(out_dir / "roll_exposure01.tiff", depth_id)
                self.assertEqual(info["dpi"], DPI)
                self.assertEqual(info["unit"], 2)  # inches

    def test_the_8bit_average_is_byte_identical_to_todays(self):
        _result, deep_dir = self.run_exposure("48-rgb", out="deep")
        deep_passes = list(self.scanned)
        _result, flat_dir = self.run_exposure("8", out="flat")
        capture8 = deep_dir / "roll_exposure01_capture8.tiff"
        eight = flat_dir / "roll_exposure01.tiff"
        # The averaging step itself, called the way it always has been.
        direct = self.tmp / "direct.tiff"
        average = hdr_module.average_passes(deep_passes, str(direct), mode="mean")
        self.assertTrue(average["success"], average["error"])
        self.assertEqual(sha256(capture8), sha256(direct))
        self.assertEqual(sha256(capture8), sha256(eight))
        self.assertEqual(
            description_of(capture8),
            hdr_module.AVERAGED_DESCRIPTION.format(count=4, mode="mean"),
        )

    def test_passes_that_agree_give_exactly_todays_upconversion(self):
        self.offsets = (0,)
        for depth_id in ("16-gray", "48-rgb", "64-rgba"):
            with self.subTest(depth=depth_id):
                _result, out_dir = self.run_exposure(depth_id, out=depth_id)
                deep = out_dir / "roll_exposure01.tiff"
                today = self.tmp / f"today-{depth_id}.tiff"
                conversion = depth_module.convert_depth(
                    out_dir / "roll_exposure01_capture8.tiff", today, depth_id
                )
                self.assertTrue(conversion["success"], conversion["error"])
                self.assertEqual(
                    self._pixels_digest(deep), self._pixels_digest(today)
                )
                self.assertEqual(readback(deep, depth_id)["not_multiple_of_257"], 0.0)

    def test_two_passes_keep_the_half_level(self):
        self.offsets = (0, 1)
        _result, out_dir = self.run_exposure("48-rgb", passes=2)
        info = readback(out_dir / "roll_exposure01.tiff", "48-rgb", self.scanned)
        self.assertGreater(info["not_multiple_of_257"], 0.99)
        self.assertLessEqual(info["max_error_16bit"], 0.5)

    def test_a_failed_precision_run_falls_back_to_todays_upconversion(self):
        failure = {
            "success": False,
            "error": "venv backend exited 4: stubbed",
            "method": "venv",
            "depth": "48-rgb",
            "output_path": None,
            "report": {},
        }
        with mock.patch.object(
            hdr_module, "average_passes_deep", return_value=failure
        ) as deep_call:
            _result, out_dir = self.run_exposure("48-rgb")
        deep_call.assert_called_once()
        info = readback(out_dir / "roll_exposure01.tiff", "48-rgb")
        self.assertEqual(info["description"], depth_module.DEPTH_NOTE)
        self.assertEqual(info["not_multiple_of_257"], 0.0)

    def _pixels_digest(self, path):
        completed = subprocess.run(
            [
                str(depth_module.VENV_PYTHON),
                "-c",
                "import sys, hashlib, tifffile; a = tifffile.imread(sys.argv[1]);"
                " print(a.dtype, a.shape, hashlib.sha256(a.tobytes()).hexdigest())",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        return completed.stdout.strip()


class TodaysBehaviourTests(_MultisampleCase):
    """Issue Assumptions 2 and 3: these runs are made exactly as before."""

    def assert_todays_16bit_grey(self, out_dir):
        deep = out_dir / "roll_exposure01.tiff"
        self.assertEqual(description_of(deep), depth_module.DEPTH_NOTE)
        with Image.open(deep) as im:
            self.assertTrue(im.mode.startswith("I;16"), im.mode)
            values = list(array.array("i", im.convert("I").tobytes()))
        self.assertTrue(all(value % 257 == 0 for value in values))
        source = out_dir / "roll_exposure01_adjusted.tiff"
        if not source.is_file():
            source = out_dir / "roll_exposure01_capture8.tiff"
        with Image.open(source) as im:
            expected = [v * 257 for v in im.convert("L").tobytes()]
        self.assertEqual(values, expected)

    def test_with_the_venv_probes_stubbed_off_the_output_is_todays(self):
        with mock.patch.object(hdr_module, "venv_available", lambda: False), \
                mock.patch.object(depth_module, "venv_available", lambda: False):
            _result, out_dir = self.run_exposure("16-gray")
        self.assert_todays_16bit_grey(out_dir)
        self.assertEqual(
            description_of(out_dir / "roll_exposure01_capture8.tiff"),
            hdr_module.AVERAGED_DESCRIPTION.format(count=4, mode="mean"),
        )

    def test_with_the_venv_off_the_precision_path_writes_nothing(self):
        calls = []
        real = hdr_module.average_passes_deep

        def spy(*args, **kwargs):
            outcome = real(*args, **kwargs)
            calls.append(outcome)
            return outcome

        with mock.patch.object(hdr_module, "venv_available", lambda: False), \
                mock.patch.object(depth_module, "venv_available", lambda: False), \
                mock.patch.object(hdr_module, "average_passes_deep", spy):
            _result, out_dir = self.run_exposure("16-gray")
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0]["success"])
        self.assertIn("filmscan venv", calls[0]["error"])
        self.assert_todays_16bit_grey(out_dir)

    @unittest.skipUnless(
        depth_module.venv_available(), "filmscan venv (numpy/tifffile) not available"
    )
    def test_with_only_the_alignment_venv_off_48bit_is_todays_upconversion(self):
        with mock.patch.object(hdr_module, "venv_available", lambda: False):
            _result, out_dir = self.run_exposure("48-rgb")
        info = readback(out_dir / "roll_exposure01.tiff", "48-rgb")
        self.assertEqual(info["description"], depth_module.DEPTH_NOTE)
        self.assertEqual(info["not_multiple_of_257"], 0.0)

    def test_an_adjusted_exposure_keeps_todays_upconversion(self):
        with mock.patch.object(
            hdr_module, "average_passes_deep",
            side_effect=AssertionError("adjusted exposures keep today's path"),
            create=True,
        ):
            result, out_dir = self.run_exposure("16-gray", sharpen=1.0)
        self.assertEqual(
            result["adjusted"], str(out_dir / "roll_exposure01_adjusted.tiff")
        )
        self.assert_todays_16bit_grey(out_dir)

    def test_an_unknown_depth_fails_exactly_as_before(self):
        out_dir = self.tmp / "odd"
        out_dir.mkdir()
        result = jobs.run_exposure(
            make_exposure(multisample=2), str(out_dir), "roll_exposure01",
            {"depth": "32-float"},
        )
        self.assertFalse(result["ok"])
        self.assertIn("depth conversion failed: unknown depth '32-float'",
                      result["error"])

    def test_an_8bit_output_never_asks_for_the_precision_path(self):
        with mock.patch.object(
            hdr_module, "average_passes_deep",
            side_effect=AssertionError("8-bit output keeps today's path"),
            create=True,
        ):
            result, out_dir = self.run_exposure("8")
        self.assertEqual(result["files"], [str(out_dir / "roll_exposure01.tiff")])
        self.assertFalse((out_dir / "roll_exposure01_capture8.tiff").exists())


class AveragePassesDeepContractTests(unittest.TestCase):
    """``hdr.average_passes_deep``: parameter and failure contracts."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.passes = []
        for index, offset in enumerate((0, 1)):
            path = self.tmp / f"p{index + 1}.tiff"
            write_pass(path, offset)
            self.passes.append(str(path))
        self.out = self.tmp / "deep.tiff"

    def test_an_unknown_depth_raises_value_error(self):
        for depth_id in ("8", "32-float", None):
            with self.subTest(depth=depth_id):
                with self.assertRaises(ValueError):
                    hdr_module.average_passes_deep(self.passes, self.out, depth_id)

    def test_failures_are_results_and_leave_no_file(self):
        small = self.tmp / "small.tiff"
        Image.new("RGB", (20, 20), (9, 9, 9)).save(small, format="TIFF")
        cases = {
            "one pass": (self.passes[:1], self.out),
            "missing pass": (self.passes + [str(self.tmp / "nope.tiff")], self.out),
            "output is an input": (self.passes, self.passes[0]),
            "no passes": (None, self.out),
        }
        if hdr_module.venv_available():
            cases["sizes differ"] = (self.passes + [str(small)], self.out)
        for label, (passes, out) in cases.items():
            with self.subTest(case=label):
                before = {p: sha256(p) for p in self.passes}
                result = hdr_module.average_passes_deep(passes, out, "48-rgb")
                self.assertFalse(result["success"])
                self.assertTrue(result["error"])
                self.assertEqual(result["depth"], "48-rgb")
                self.assertFalse(self.out.exists())
                self.assertEqual(before, {p: sha256(p) for p in self.passes})

    def test_without_the_venv_nothing_is_written(self):
        with mock.patch.object(hdr_module, "venv_available", lambda: False):
            result = hdr_module.average_passes_deep(self.passes, self.out, "16-gray")
        self.assertFalse(result["success"])
        self.assertIsNone(result["method"])
        self.assertIn("filmscan venv", result["error"])
        self.assertFalse(self.out.exists())

    def test_a_failed_venv_run_leaves_no_partial_file(self):
        def failing_run(script_args):
            Path(script_args[1]).write_bytes(b"partial")
            return {"error": "venv backend exited 4: stubbed", "report": {}}

        with mock.patch.object(hdr_module, "venv_available", lambda: True), \
                mock.patch.object(hdr_module, "_run_venv", failing_run):
            result = hdr_module.average_passes_deep(self.passes, self.out, "48-rgb")
        self.assertFalse(result["success"])
        self.assertIn("stubbed", result["error"])
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(
        hdr_module.venv_available(), "filmscan venv (cv2/numpy/tifffile) not available"
    )
    def test_success_reports_the_passes_and_alignments(self):
        result = hdr_module.average_passes_deep(self.passes, self.out, "48-rgb")
        self.assertTrue(result["success"], result["error"])
        self.assertEqual(result["method"], "venv")
        self.assertEqual(result["output_path"], str(self.out))
        report = result["report"]
        self.assertEqual(report["depth"], "48-rgb")
        self.assertEqual(report["pass_count"], 2)
        self.assertEqual(
            [a["method"] for a in report["alignments"]], ["reference", "venv-ecc"]
        )

    @unittest.skipUnless(
        hdr_module.venv_available(), "filmscan venv (cv2/numpy/tifffile) not available"
    )
    def test_every_sum_rounds_half_to_even_and_agreeing_passes_land_on_v_x_257(self):
        check = r"""
import importlib.util, sys
from fractions import Fraction
import numpy as np
spec = importlib.util.spec_from_file_location("hdr_script", sys.argv[1])
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)
for count in (2, 3, 4, 8):
    sums = np.arange(count * 255 + 1, dtype=np.uint16).reshape(-1, 1)
    deep = script.deep_from_sum(sums, count)
    assert deep.dtype == np.uint16, deep.dtype
    for total, value in zip(sums[:, 0].tolist(), deep[:, 0].tolist()):
        assert value == round(Fraction(total * 257, count)), (count, total, value)
    for level in range(256):
        assert deep[level * count, 0] == level * 257
print("ok")
"""
        completed = subprocess.run(
            [str(hdr_module.VENV_PYTHON), "-c", check, str(hdr_module.SCRIPT_PATH)],
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stdout.strip(), "ok")

    def test_the_script_description_matches_the_module(self):
        script = (REPO_ROOT / "studio" / "hdr_venv_script.py").read_text()
        for line in (
            '"Averaged from {count} aligned 8-bit passes (mean, Densilume "',
            '"Studio). Capture is 8-bit (verified V550/epkowa limit); the extra "',
            '"precision comes from averaging the passes after the scan."',
        ):
            self.assertTrue(line in script, f"hdr_venv_script.py lacks {line}")
        self.assertEqual(
            hdr_module.AVERAGED_DEEP_DESCRIPTION,
            "Averaged from {count} aligned 8-bit passes (mean, Densilume "
            "Studio). Capture is 8-bit (verified V550/epkowa limit); the extra "
            "precision comes from averaging the passes after the scan.",
        )


if __name__ == "__main__":
    unittest.main()
