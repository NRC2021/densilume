"""Issue #32 — output bit-depth conversion (studio.depth).

Headless, scanner-free checks mirroring tests/test_framedetect.py:

- 8-bit passthrough is a byte-for-byte copy (output SHA-256 ==
  input SHA-256) and the original scan's bytes never change
  (SHA-256 before/after — a hard project constraint).
- 16-bit grayscale reads back with PIL as mode ``I;16``, size
  preserved, values widened v -> v * 257 (a 0 input pixel reads
  back 0, a 255 pixel reads back 65535).
- 48-bit RGB / 64-bit RGBA run through the filmscan venv; the
  output is read back WITH THE VENV'S OWN tifffile (system PIL
  readback of multi-channel 16-bit TIFFs is not trustworthy):
  dtype uint16, 3 or 4 channels, v * 257 spot-checks, alpha 65535.
  These skip cleanly when the venv is absent; the honest
  "venv missing" error path is monkeypatched so it runs everywhere.
- ``available_depths()`` with and without the venv (monkeypatching
  ``venv_available`` and its module-level cache).
- ``convert_depth`` never raises: bad depth ids, missing inputs,
  output-equals-input and corrupt files all return error dicts.

No GTK, no scanner, no real converter tool. Runs under both the
system python3 and the filmscan venv's pytest.

Issue #208: the 16/48/64-bit outputs keep the capture's dpi (they
said 1 dpi with no unit, or nothing at all).

Issue #349: every 16/48/64-bit output carries exactly one
ImageDescription, the upconversion note (no tifffile JSON second tag).

Issue #360: a one-channel (grey) input gives a real 48-bit RGB and
64-bit RGBA file, one page of the input's size with three equal
channels (the same file as an equal-channel colour input), and colour
inputs are written exactly as before.

Issues: https://github.com/NRC2021/densilume/issues/32
        https://github.com/NRC2021/densilume/issues/208
        https://github.com/NRC2021/densilume/issues/360

Run from the repo root:

    python3 -m unittest tests.test_depth -v
"""

import hashlib
import json
import os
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

import studio.depth as depth

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-depth-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def _sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# --- synthetic fixtures --------------------------------------------------

GRADIENT_WIDTH = 256
GRADIENT_HEIGHT = 64


def build_gradient_tiff(path) -> Path:
    """Synthetic 8-bit RGB TIFF: pixel (x, y) = (x, x, x).

    A 256-wide grey ramp 0..255 — well over 1000 bytes, with exact
    0 and 255 ends for the widened readback spot-checks. Equal-
    channel triples convert to "L" losslessly (v -> v).
    """
    im = Image.new("RGB", (GRADIENT_WIDTH, GRADIENT_HEIGHT))
    im.putdata(
        [(x, x, x) for _ in range(GRADIENT_HEIGHT) for x in range(GRADIENT_WIDTH)]
    )
    im.save(path, format="TIFF")
    return path


def build_spotcheck_tiff(path) -> Path:
    """Tiny 4x2 RGB TIFF: each row is 0 / 1 / white / 17 pixels."""
    row = [(0, 0, 0), (1, 1, 1), (255, 255, 255), (17, 17, 17)]
    im = Image.new("RGB", (4, 2))
    im.putdata(row * 2)
    im.save(path, format="TIFF")
    return path


def build_dpi_tiff(path, dpi=2400) -> Path:
    """The spot-check TIFF, saved at ``dpi`` (inches)."""
    build_spotcheck_tiff(path)
    with Image.open(path) as im:
        im.load()
        im.save(path, format="TIFF", dpi=(dpi, dpi))
    return path


def resolution_of(path) -> tuple:
    """``(x_dpi, y_dpi, unit)`` from a TIFF's tags, read by PIL.

    Only the tags are read (no pixel decode), so a 16-bit RGB file
    is fine. Missing tags read back as None.
    """
    with Image.open(path) as im:
        tags = im.tag_v2
        x = tags.get(282)
        y = tags.get(283)
        unit = tags.get(296)
    return (
        None if x is None else float(x),
        None if y is None else float(y),
        unit,
    )


#: One-liner run BY the venv python: reads a TIFF with tifffile and
#: prints one JSON line describing dtype, shape and spot samples.
_VENV_READBACK = """
import json, sys, tifffile
arr = tifffile.imread(sys.argv[1])
info = {
    "shape": list(arr.shape),
    "dtype": str(arr.dtype),
    "origin": [int(v) for v in arr[0, 0]],
    "white": [int(v) for v in arr[0, 2]],
    "grey17": [int(v) for v in arr[0, 3]],
}
if arr.ndim == 3 and arr.shape[-1] == 4:
    info["alpha_min"] = int(arr[..., 3].min())
    info["alpha_max"] = int(arr[..., 3].max())
print(json.dumps(info))
"""


#: Run BY the venv python: every ImageDescription (tag 270) in page 0.
_VENV_DESCRIPTIONS = """
import json, sys, tifffile
with tifffile.TiffFile(sys.argv[1]) as tif:
    tags = tif.pages[0].tags
    print(json.dumps([t.value for t in tags if t.code == 270]))
"""


def descriptions_via_venv(path) -> list:
    """Every ImageDescription value in a TIFF's first page (venv tifffile)."""
    completed = subprocess.run(
        [str(depth.VENV_PYTHON), "-c", _VENV_DESCRIPTIONS, str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if completed.returncode != 0:
        raise AssertionError(f"venv readback failed: {completed.stderr}")
    return json.loads(completed.stdout.strip().splitlines()[-1])


def readback_via_venv(path) -> dict:
    """dtype/shape/samples of a TIFF, read by the venv's tifffile."""
    completed = subprocess.run(
        [str(depth.VENV_PYTHON), "-c", _VENV_READBACK, str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if completed.returncode != 0:
        raise AssertionError(
            f"venv readback failed ({completed.returncode}): {completed.stderr}"
        )
    return json.loads(completed.stdout.strip().splitlines()[-1])


class DepthTests(unittest.TestCase):
    """Headless conversion contract — no GTK, no scanner, no venv needed."""

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_8bit_passthrough_is_byte_identical(self):
        """"8" is a byte-for-byte copy; the original never changes."""
        source = build_gradient_tiff(self.tmp / "capture.tiff")
        before = _sha256(source)
        # A nested output path proves parent directories are created.
        out = self.tmp / "nested" / "dir" / "capture_8.tiff"

        result = depth.convert_depth(str(source), str(out), "8")

        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["depth"], "8")
        self.assertEqual(result["backend"], "copy")
        self.assertEqual(result["bits_per_sample"], 8)
        self.assertEqual(result["output_path"], str(out))
        self.assertTrue(result["input_unchanged"])
        self.assertEqual(_sha256(out), before)
        self.assertEqual(_sha256(source), before)

    def test_16bit_gray_keeps_the_capture_dpi(self):
        """#208: a 2400 dpi capture gives a 2400 dpi 16-gray file."""
        source = build_dpi_tiff(self.tmp / "capture.tiff")
        before = _sha256(source)
        out = self.tmp / "capture_16.tiff"

        result = depth.convert_depth(str(source), str(out), "16-gray")

        self.assertTrue(result["success"], result)
        self.assertEqual(resolution_of(out), (2400.0, 2400.0, 2))  # 2 = inch
        self.assertEqual(_sha256(source), before)

    def test_16bit_gray_readback(self):
        """16-gray reads back as I;16, size kept, v -> v * 257."""
        source = build_gradient_tiff(self.tmp / "capture.tiff")
        self.assertGreater(source.stat().st_size, 1000)
        before = _sha256(source)
        out = self.tmp / "capture_16gray.tiff"

        result = depth.convert_depth(str(source), str(out), "16-gray")

        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["backend"], "pil")
        self.assertEqual(result["bits_per_sample"], 16)
        self.assertTrue(result["input_unchanged"])

        with Image.open(out) as im:
            self.assertEqual(im.mode, "I;16")
            self.assertEqual(im.size, (GRADIENT_WIDTH, GRADIENT_HEIGHT))
            self.assertEqual(im.getpixel((0, 0)), 0)  # input 0 -> 0
            self.assertEqual(im.getpixel((255, 0)), 65535)  # 255 -> 65535
            self.assertEqual(im.getpixel((128, 32)), 128 * 257)
        self.assertEqual(_sha256(source), before)

    def test_unknown_depth_is_an_error_dict(self):
        """A bad depth id returns an error dict, never an exception."""
        source = build_gradient_tiff(self.tmp / "capture.tiff")
        out = self.tmp / "x.tiff"

        result = depth.convert_depth(str(source), str(out), "32-float")

        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertIn("32-float", result["error"])
        self.assertIsNone(result["backend"])
        self.assertIsNone(result["bits_per_sample"])
        self.assertFalse(out.exists())

    def test_missing_input_is_an_error_dict(self):
        """A nonexistent input returns an error dict."""
        missing = self.tmp / "nope.tiff"
        result = depth.convert_depth(str(missing), str(self.tmp / "x.tiff"), "16-gray")

        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertIn("nope", result["error"])
        self.assertIsNone(result["backend"])
        self.assertFalse((self.tmp / "x.tiff").exists())

    def test_output_over_input_is_refused(self):
        """Converting onto the original itself is refused outright."""
        source = build_gradient_tiff(self.tmp / "capture.tiff")
        before = _sha256(source)

        result = depth.convert_depth(str(source), str(source), "16-gray")

        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertEqual(_sha256(source), before)  # original untouched

    def test_corrupt_input_never_raises(self):
        """Garbage input returns an error dict, not a traceback."""
        bad = self.tmp / "bad.tif"
        bad.write_bytes(b"this is not a tiff at all" * 64)

        result = depth.convert_depth(str(bad), str(self.tmp / "x.tif"), "16-gray")

        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertTrue(result["input_unchanged"])

    def test_deep_depths_without_venv_are_honest(self):
        """48/64 without the venv: honest error dicts, no output file."""
        source = build_gradient_tiff(self.tmp / "capture.tiff")
        with mock.patch.object(depth, "venv_available", return_value=False):
            for depth_id in ("48-rgb", "64-rgba"):
                out = self.tmp / f"out_{depth_id}.tiff"
                result = depth.convert_depth(str(source), str(out), depth_id)
                self.assertFalse(result["success"], depth_id)
                self.assertIn("venv", result["error"], depth_id)
                self.assertIsNone(result["backend"])
                self.assertIsNone(result["bits_per_sample"])
                self.assertFalse(out.exists())
                self.assertTrue(result["input_unchanged"])

    def test_available_depths_without_venv(self):
        """Without the venv only 8-bit and 16-gray are offered."""
        with mock.patch.object(depth, "venv_available", return_value=False):
            self.assertEqual(depth.available_depths(), ("8", "16-gray"))

    def test_available_depths_with_venv(self):
        """With the venv all four depths are offered, in UI order."""
        with mock.patch.object(depth, "venv_available", return_value=True):
            self.assertEqual(
                depth.available_depths(),
                ("8", "16-gray", "48-rgb", "64-rgba"),
            )

    def test_venv_available_is_cached(self):
        """A pre-seeded cache short-circuits the subprocess probe."""
        with mock.patch.object(depth, "_probe_venv") as probe:
            with mock.patch.object(depth, "_VENV_CACHE", False):
                self.assertFalse(depth.venv_available())
                probe.assert_not_called()
            with mock.patch.object(depth, "_VENV_CACHE", True):
                self.assertTrue(depth.venv_available())
                probe.assert_not_called()

    def test_venv_available_probes_once(self):
        """The probe runs exactly once; later calls reuse the cache."""
        with mock.patch.object(depth, "_probe_venv", return_value=True) as probe:
            with mock.patch.object(depth, "_VENV_CACHE", None):
                self.assertTrue(depth.venv_available())
                self.assertEqual(probe.call_count, 1)
                self.assertTrue(depth.venv_available())
                self.assertEqual(probe.call_count, 1)
                # The probed value was stored for later calls.
                self.assertTrue(depth._VENV_CACHE)

    def test_labels_cover_every_depth(self):
        """Every selectable depth id has an honest human label."""
        self.assertEqual(set(depth.DEPTH_LABELS), set(depth.OUTPUT_DEPTHS))
        for label in depth.DEPTH_LABELS.values():
            self.assertTrue(label)
        self.assertIn("8-bit", depth.DEPTH_NOTE)


@unittest.skipUnless(
    depth.venv_available(), "filmscan venv (numpy/tifffile) not available"
)
class VenvDepthTests(unittest.TestCase):
    """48/64-bit output via the real venv, read back with its tifffile."""

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_48_and_64bit_keep_the_capture_dpi(self):
        """#208: a 2400 dpi capture gives 2400 dpi deep files, in inches."""
        source = build_dpi_tiff(self.tmp / "capture.tiff")
        before = _sha256(source)
        for depth_id in ("48-rgb", "64-rgba"):
            with self.subTest(depth=depth_id):
                out = self.tmp / f"capture_{depth_id}.tiff"
                result = depth.convert_depth(str(source), str(out), depth_id)
                self.assertTrue(result["success"], result)
                self.assertEqual(resolution_of(out), (2400.0, 2400.0, 2))
        self.assertEqual(_sha256(source), before)

    def test_deep_outputs_carry_only_the_upconversion_note(self):
        """#349: one ImageDescription, the note, for 16/48/64-bit."""
        source = build_dpi_tiff(self.tmp / "capture.tiff")
        before = _sha256(source)
        for depth_id in ("16-gray", "48-rgb", "64-rgba"):
            with self.subTest(depth=depth_id):
                out = self.tmp / f"capture_{depth_id}.tiff"
                result = depth.convert_depth(str(source), str(out), depth_id)
                self.assertTrue(result["success"], result)
                self.assertEqual(
                    descriptions_via_venv(out), [depth.DEPTH_NOTE]
                )
                with Image.open(out) as im:
                    self.assertEqual(im.tag_v2[270], depth.DEPTH_NOTE)
                self.assertEqual(resolution_of(out), (2400.0, 2400.0, 2))
        self.assertEqual(_sha256(source), before)

    def test_48bit_rgb_output(self):
        """48-rgb: uint16, 3 channels, v * 257 samples, input untouched."""
        source = build_spotcheck_tiff(self.tmp / "capture.tiff")
        before = _sha256(source)
        out = self.tmp / "capture_48.tiff"

        result = depth.convert_depth(str(source), str(out), "48-rgb")

        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["backend"], "venv")
        self.assertEqual(result["bits_per_sample"], [16, 16, 16])
        self.assertTrue(result["input_unchanged"])

        info = readback_via_venv(out)
        self.assertEqual(info["shape"], [2, 4, 3])
        self.assertEqual(info["dtype"], "uint16")
        self.assertEqual(info["origin"], [0, 0, 0])  # input 0 -> 0
        self.assertEqual(info["white"], [65535] * 3)  # 255 -> 255 * 257
        self.assertEqual(info["grey17"], [17 * 257] * 3)
        self.assertNotIn("alpha_min", info)
        self.assertEqual(_sha256(source), before)

    def test_64bit_rgba_output(self):
        """64-rgba: uint16, 4 channels, opaque alpha, input untouched."""
        source = build_spotcheck_tiff(self.tmp / "capture.tiff")
        before = _sha256(source)
        out = self.tmp / "capture_64.tiff"

        result = depth.convert_depth(str(source), str(out), "64-rgba")

        self.assertTrue(result["success"], result)
        self.assertIsNone(result["error"])
        self.assertEqual(result["backend"], "venv")
        self.assertEqual(result["bits_per_sample"], [16, 16, 16, 16])
        self.assertTrue(result["input_unchanged"])

        info = readback_via_venv(out)
        self.assertEqual(info["shape"], [2, 4, 4])
        self.assertEqual(info["dtype"], "uint16")
        self.assertEqual(info["origin"], [0, 0, 0, 65535])  # opaque alpha
        self.assertEqual(info["white"], [65535] * 4)  # 3 color + opaque alpha
        self.assertEqual(info["grey17"], [17 * 257] * 3 + [65535])
        self.assertEqual(info["alpha_min"], 65535)
        self.assertEqual(info["alpha_max"], 65535)
        self.assertEqual(_sha256(source), before)

    def test_venv_failure_on_garbage_is_an_error_dict(self):
        """Corrupt input through the venv: error dict, no traceback."""
        bad = self.tmp / "bad.tif"
        bad.write_bytes(b"definitely not a tiff" * 64)

        result = depth.convert_depth(str(bad), str(self.tmp / "x.tif"), "48-rgb")

        self.assertFalse(result["success"])
        self.assertTrue(result["error"])
        self.assertTrue(result["input_unchanged"])


# --- issue #360: one-channel inputs --------------------------------------

#: Run BY the venv python: page count and page 0's layout and first row,
#: for any shape (a grey input used to give 2-D or multi-page files).
_VENV_PAGES = """
import json, sys, tifffile
with tifffile.TiffFile(sys.argv[1]) as tif:
    page = tif.pages[0]
    arr = page.asarray()
    print(json.dumps({
        "pages": len(tif.pages),
        "shape": list(arr.shape),
        "dtype": str(arr.dtype),
        "samples": int(page.samplesperpixel),
        "photometric": int(page.photometric),
        "row": arr[0].tolist(),
    }))
"""

#: Run BY the venv python: a frozen copy of depth_venv_script.py's
#: writer as it was before #360, for colour (H, W, 3) inputs. Argv:
#: INPUT OUTPUT MODE NOTE.
_VENV_FROZEN_COLOUR_WRITER = """
import sys, numpy, tifffile
source, target, mode, note = sys.argv[1:5]
def resolution_of(path):
    with tifffile.TiffFile(path) as tif:
        tags = tif.pages[0].tags
        x = tags.get("XResolution")
        y = tags.get("YResolution")
        if x is None or y is None:
            return {}
        unit = tags.get("ResolutionUnit")
        return {
            "resolution": (tuple(x.value), tuple(y.value)),
            "resolutionunit": int(unit.value) if unit is not None else 2,
        }
widened = tifffile.imread(source).astype(numpy.uint16) * 257
if mode == "64":
    height, width = widened.shape[:2]
    alpha = numpy.full((height, width, 1), 65535, dtype=numpy.uint16)
    widened = numpy.concatenate([widened, alpha], axis=2)
tifffile.imwrite(target, widened, description=note, metadata=None, **resolution_of(source))
"""


def run_in_venv(script, *args) -> str:
    """Run ``script`` with the venv python; its stdout, or AssertionError."""
    completed = subprocess.run(
        [str(depth.VENV_PYTHON), "-c", script, *[str(a) for a in args]],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if completed.returncode != 0:
        raise AssertionError(f"venv script failed: {completed.stderr}")
    return completed.stdout


def build_grey_spotcheck_tiff(path, dpi=2400) -> Path:
    """The spot-check picture as a one-channel "L" TIFF: 0 / 1 / 255 / 17."""
    im = Image.new("L", (4, 2))
    im.putdata([0, 1, 255, 17] * 2)
    im.save(path, format="TIFF", dpi=(dpi, dpi))
    return path


@unittest.skipUnless(
    depth.venv_available(), "filmscan venv (numpy/tifffile) not available"
)
class GreyInputDeepOutputTests(unittest.TestCase):
    """Issue #360: a grey input's 48/64-bit files are real RGB and RGBA."""

    def setUp(self):
        self.tmp = make_scratch_dir()

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def check_one_page(self, depth_id, samples, row):
        source = build_grey_spotcheck_tiff(self.tmp / "grey.tiff")
        before = _sha256(source)
        out = self.tmp / f"grey_{depth_id}.tiff"
        result = depth.convert_depth(str(source), str(out), depth_id)
        self.assertTrue(result["success"], result)
        self.assertEqual(result["bits_per_sample"], [16] * samples)
        info = json.loads(run_in_venv(_VENV_PAGES, out).strip().splitlines()[-1])
        self.assertEqual(info["pages"], 1, "one page, not one per row")
        self.assertEqual(info["shape"], [2, 4, samples])
        self.assertEqual(info["dtype"], "uint16")
        self.assertEqual(info["samples"], samples)
        self.assertEqual(info["photometric"], 2)  # RGB
        self.assertEqual(info["row"], row)
        with Image.open(out) as im:
            self.assertEqual(getattr(im, "n_frames", 1), 1)
            self.assertEqual(im.size, (4, 2))
        self.assertEqual(descriptions_via_venv(out), [depth.DEPTH_NOTE])
        self.assertEqual(resolution_of(out), (2400.0, 2400.0, 2))
        self.assertEqual(_sha256(source), before)

    def test_a_grey_input_gives_a_48bit_rgb_file(self):
        """Fails before #360: a 2-D one-channel file reported as [16, 16, 16]."""
        self.check_one_page(
            "48-rgb", 3, [[0, 0, 0], [257, 257, 257], [65535] * 3, [17 * 257] * 3]
        )

    def test_a_grey_input_gives_a_64bit_rgba_file(self):
        """Fails before #360: one page per row of the picture, each 2 wide."""
        self.check_one_page(
            "64-rgba",
            4,
            [[0, 0, 0, 65535], [257, 257, 257, 65535], [65535] * 4, [17 * 257] * 3 + [65535]],
        )

    def test_a_grey_input_gives_the_same_file_as_an_equal_channel_colour_input(self):
        grey = build_grey_spotcheck_tiff(self.tmp / "grey.tiff")
        colour = build_dpi_tiff(self.tmp / "colour.tiff")  # (v, v, v), 2400 dpi
        for depth_id in ("48-rgb", "64-rgba"):
            with self.subTest(depth=depth_id):
                outs = []
                for source in (grey, colour):
                    out = self.tmp / f"{source.stem}_{depth_id}.tiff"
                    result = depth.convert_depth(str(source), str(out), depth_id)
                    self.assertTrue(result["success"], result)
                    outs.append(out.read_bytes())
                self.assertEqual(outs[0], outs[1])

    def test_colour_inputs_are_written_exactly_as_before(self):
        """A colour file's 48/64-bit output is byte-identical to the pre-#360 writer's."""
        source = self.tmp / "colour.tiff"
        im = Image.new("RGB", (4, 2))
        im.putdata([(0, 10, 20), (1, 128, 254), (255, 0, 255), (17, 34, 51)] * 2)
        im.save(source, format="TIFF", dpi=(1600, 1600))
        for depth_id, mode in (("48-rgb", "48"), ("64-rgba", "64")):
            with self.subTest(depth=depth_id):
                out = self.tmp / f"colour_{depth_id}.tiff"
                frozen = self.tmp / f"frozen_{depth_id}.tiff"
                result = depth.convert_depth(str(source), str(out), depth_id)
                self.assertTrue(result["success"], result)
                run_in_venv(_VENV_FROZEN_COLOUR_WRITER, source, frozen, mode, depth.DEPTH_NOTE)
                self.assertEqual(out.read_bytes(), frozen.read_bytes())


if __name__ == "__main__":
    unittest.main()
