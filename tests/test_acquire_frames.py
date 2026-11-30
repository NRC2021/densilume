"""Issues #33/#45 — acquisition core: preview, per-frame, multi-pass.

Headless contract tests for the frame-level `studio.acquire` entry
points (`scan_8bit`'s brightness/contrast flags, `preview_scan` v2,
`scan_frame`, `scan_frames`' passes-as-dict). Every test monkeypatches
``studio.acquire.subprocess.run`` with a fake backend that (a) answers
the ``scanimage -L`` probe with a healthy V550 line and (b) writes a
real ≥1000-byte 8-bit RGB TIFF to each scan command's ``-o`` path, so
the module's output-size check passes. NO SCANNER IS EVER TOUCHED —
the real ``scanimage`` never runs under this module, and no GTK is
imported, so these run under both the system python3 and the filmscan
venv's pytest.

Issues: https://github.com/NRC2021/pickle-negatives/issues/33
        https://github.com/NRC2021/pickle-negatives/issues/45

Run from the repo root:

    python3 -m unittest tests.test_acquire_frames -v

or with the pre-existing venv's pytest:

    /home/river/.venvs/filmscan/bin/python -m pytest tests/test_acquire_frames.py -q
"""

import os
import random
import shutil
import subprocess  # only for subprocess.TimeoutExpired inside the fakes
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import studio.acquire as acquire  # noqa: E402  (needs the path bootstrap)

_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None

V550_DEVICE = "epkowa:interpreter:001:041"
SCANNER_LIST_STDOUT = (
    f"device `{V550_DEVICE}' is a Epson Perfection V550 Photo "
    "flatbed scanner\n"
)
STUB_SIZE = (64, 64)  # 64*64*3 bytes of RGB noise — well over 1000


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(
        tempfile.mkdtemp(prefix="pn-acquire-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def write_stub_tiff(path, dpi=None, size=STUB_SIZE) -> None:
    """Write a real 8-bit RGB noise TIFF to ``path``.

    Deterministic noise (one shared ``random.Random(42)``; one noisy
    row repeated down the image so large stubs stay cheap — pixel
    content is never inspected by these tests). Passing ``dpi`` bakes
    real resolution tags into the TIFF; omitting it produces a TIFF
    with no resolution tags at all.
    """
    rng = random.Random(42)
    width, height = size
    row = bytes(rng.randrange(256) for _ in range(width * 3))
    img = Image.frombytes("RGB", size, row * height)
    if dpi is not None:
        img.save(str(path), format="TIFF", dpi=dpi)
    else:
        img.save(str(path), format="TIFF")


class FakeProc:
    """Stub of subprocess.run()'s result — the fields acquire reads."""

    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeScannerBackend:
    """Drop-in ``studio.acquire.subprocess.run`` — no hardware involved.

    - ``scanimage -L`` probes answer with one healthy V550 line,
      unless ``scanner_absent=True`` (then empty output).
    - Scan commands get a real stub TIFF of ``size`` pixels written to
      their ``-o`` path (carrying ``dpi`` when given) and return rc 0 —
      unless the output path is in ``fail_outputs`` (rc 1, no file), or
      the scan-call number is in ``timeout_at`` (raises
      subprocess.TimeoutExpired).
    """

    def __init__(self, dpi=None, fail_outputs=(), timeout_at=(),
                 scanner_absent=False, size=STUB_SIZE):
        self.calls = []          # every command, in order
        self.dpi = dpi
        self.fail_outputs = set(fail_outputs)
        self.timeout_at = set(timeout_at)
        self.scanner_absent = scanner_absent
        self.size = size

    def _scan_calls(self):
        return [c for c in self.calls if "-L" not in c]

    def run(self, cmd, capture_output=True, text=True, timeout=None):
        self.calls.append(list(cmd))
        if "-L" in cmd:
            stdout = "" if self.scanner_absent else SCANNER_LIST_STDOUT
            return FakeProc(0, stdout, "")
        out = cmd[cmd.index("-o") + 1]
        scan_no = len(self._scan_calls())
        if scan_no in self.timeout_at:
            raise subprocess.TimeoutExpired(cmd="scanimage", timeout=timeout)
        rc = 1 if out in self.fail_outputs else 0
        if rc == 0:
            write_stub_tiff(out, dpi=self.dpi, size=self.size)
        return FakeProc(
            rc,
            "",
            "" if rc == 0 else "scanimage: SANE error: could not start scan",
        )


class AcquireFramesTests(unittest.TestCase):
    """Headless contract tests — the real scanner is never touched."""

    def setUp(self):
        self.scratch = make_scratch_dir()

    def tearDown(self):
        shutil.rmtree(self.scratch, ignore_errors=True)

    def install_backend(self, **kwargs) -> FakeScannerBackend:
        """Monkeypatch studio.acquire.subprocess.run for this test."""
        backend = FakeScannerBackend(**kwargs)
        patcher = mock.patch("studio.acquire.subprocess.run", new=backend.run)
        patcher.start()
        self.addCleanup(patcher.stop)
        return backend

    def _path(self, name: str) -> str:
        return str(self.scratch / name)

    # --- scan_8bit brightness -------------------------------------------

    def test_scan_8bit_default_command_is_unchanged(self):
        """Default brightness/contrast → no such flags; source first.

        The canonical order puts --source before the scanning options
        (epkowa resets them on source change — see the ordering
        regression test); this pins the exact command at defaults.
        """
        backend = self.install_backend()
        out = self._path("plain.tiff")
        result = acquire.scan_8bit(out, device=V550_DEVICE)
        expected = (
            f"scanimage -d {V550_DEVICE} --source Flatbed "
            "--mode Color --depth 8 "
            "--resolution 400 --format tiff "
            f"-o {out} -l 0 -t 0 -x 215.9 -y 297.18"
        )
        self.assertEqual(result["command"], expected)
        self.assertNotIn("--brightness", result["command"])
        self.assertNotIn("--contrast", result["command"])
        self.assertEqual(len(backend.calls), 1)

    def test_scan_8bit_brightness_flag_present_when_nonzero(self):
        """Nonzero brightness → --brightness <value>, after film-type."""
        backend = self.install_backend()
        acquire.scan_8bit(
            self._path("b1.tiff"), device=V550_DEVICE, brightness=25
        )
        cmd = backend.calls[0]
        self.assertIn("--brightness", cmd)
        self.assertEqual(cmd[cmd.index("--brightness") + 1], "25")

        acquire.scan_8bit(
            self._path("b2.tiff"), device=V550_DEVICE, brightness=-40
        )
        cmd = backend.calls[1]
        self.assertEqual(cmd[cmd.index("--brightness") + 1], "-40")

        # The flag is appended after the film-type handling.
        acquire.scan_8bit(
            self._path("b3.tiff"),
            device=V550_DEVICE,
            source="Transparency Unit",
            film_type="Negative Film",
            brightness=15,
        )
        cmd = backend.calls[2]
        self.assertGreater(cmd.index("--brightness"), cmd.index("--film-type"))

    def test_scan_8bit_brightness_zero_omits_flag(self):
        """Explicit brightness=0 behaves exactly like the default."""
        backend = self.install_backend()
        acquire.scan_8bit(
            self._path("zero.tiff"), device=V550_DEVICE, brightness=0
        )
        self.assertNotIn("--brightness", backend.calls[0])

    def test_scan_8bit_contrast_flag_present_when_nonzero(self):
        """Nonzero contrast → --contrast <value>, right after brightness."""
        backend = self.install_backend()
        acquire.scan_8bit(
            self._path("c1.tiff"), device=V550_DEVICE, contrast=10
        )
        cmd = backend.calls[0]
        self.assertIn("--contrast", cmd)
        self.assertEqual(cmd[cmd.index("--contrast") + 1], "10")

        acquire.scan_8bit(
            self._path("c2.tiff"), device=V550_DEVICE, contrast=-15
        )
        cmd = backend.calls[1]
        self.assertEqual(cmd[cmd.index("--contrast") + 1], "-15")

        # With both flags, --contrast comes right after --brightness.
        acquire.scan_8bit(
            self._path("c3.tiff"),
            device=V550_DEVICE,
            brightness=-40,
            contrast=10,
        )
        cmd = backend.calls[2]
        self.assertEqual(cmd[cmd.index("--brightness") + 1], "-40")
        self.assertEqual(
            cmd.index("--contrast"), cmd.index("--brightness") + 2
        )

    def test_scan_8bit_contrast_zero_omits_flag(self):
        """Explicit contrast=0 behaves exactly like the default."""
        backend = self.install_backend()
        acquire.scan_8bit(
            self._path("c0.tiff"), device=V550_DEVICE, contrast=0
        )
        self.assertNotIn("--contrast", backend.calls[0])

    def test_scan_8bit_timeout_raises_acquisition_error(self):
        backend = self.install_backend(timeout_at={1})
        with self.assertRaises(acquire.AcquisitionError):
            acquire.scan_8bit(
                self._path("slow.tiff"), device=V550_DEVICE, timeout=5
            )

    # --- scan_frame -----------------------------------------------------

    def test_scan_frame_geometry_flags(self):
        backend = self.install_backend()
        out = self._path("frame01.tiff")
        result = acquire.scan_frame(out, (10, 20, 30, 40), device=V550_DEVICE)
        cmd = backend.calls[0]
        self.assertEqual(cmd[cmd.index("-l") + 1], "10")
        self.assertEqual(cmd[cmd.index("-t") + 1], "20")
        self.assertEqual(cmd[cmd.index("-x") + 1], "30")
        self.assertEqual(cmd[cmd.index("-y") + 1], "40")
        self.assertFalse(result["clamped"])
        self.assertTrue(Path(out).exists())

    def test_scan_frame_forwards_brightness(self):
        backend = self.install_backend()
        acquire.scan_frame(
            self._path("frame_b.tiff"),
            (10, 20, 30, 40),
            brightness=30,
            device=V550_DEVICE,
        )
        cmd = backend.calls[0]
        self.assertEqual(cmd[cmd.index("--brightness") + 1], "30")

    def test_scan_frame_forwards_contrast(self):
        backend = self.install_backend()
        acquire.scan_frame(
            self._path("frame_c.tiff"),
            (10, 20, 30, 40),
            contrast=15,
            device=V550_DEVICE,
        )
        cmd = backend.calls[0]
        self.assertEqual(cmd[cmd.index("--contrast") + 1], "15")

        # Default contrast=0 omits the flag entirely.
        acquire.scan_frame(
            self._path("frame_c0.tiff"),
            (10, 20, 30, 40),
            device=V550_DEVICE,
        )
        self.assertNotIn("--contrast", backend.calls[1])

    def test_scan_frame_clamps_out_of_platen(self):
        backend = self.install_backend()

        # Negative left/top stick out — clamped to the platen origin.
        result = acquire.scan_frame(
            self._path("c1.tiff"), (-5, -10, 100, 50), device=V550_DEVICE
        )
        self.assertTrue(result["clamped"])
        cmd = backend.calls[0]
        self.assertEqual(float(cmd[cmd.index("-l") + 1]), 0.0)
        self.assertEqual(float(cmd[cmd.index("-t") + 1]), 0.0)
        self.assertEqual(float(cmd[cmd.index("-x") + 1]), 95.0)
        self.assertEqual(float(cmd[cmd.index("-y") + 1]), 40.0)

        # Right edge past the platen — width shrinks to fit.
        result = acquire.scan_frame(
            self._path("c2.tiff"), (200, 0, 100, 50), device=V550_DEVICE
        )
        self.assertTrue(result["clamped"])
        cmd = backend.calls[1]
        self.assertAlmostEqual(float(cmd[cmd.index("-x") + 1]), 15.9, places=6)

        # Bottom edge past the platen — height shrinks to fit.
        result = acquire.scan_frame(
            self._path("c3.tiff"), (0, 280, 50, 100), device=V550_DEVICE
        )
        self.assertTrue(result["clamped"])
        cmd = backend.calls[2]
        self.assertAlmostEqual(float(cmd[cmd.index("-y") + 1]), 17.18, places=6)

    def test_scan_frame_rejects_bad_areas(self):
        """Malformed/degenerate areas raise before any scanner call."""
        backend = self.install_backend()
        out = self._path("bad.tiff")
        cases = [
            ("a", 1, 2, 3),       # non-numeric
            (10, "20", 30, 40),   # non-numeric
            (10, 20, 0, 40),      # zero width, in bounds
            (10, 20, -5, 40),     # negative width, in bounds
            (300, 300, 50, 50),   # fully outside → degenerate after clamp
            (1, 2, 3),            # not a 4-tuple
            None,                 # not unpackable
        ]
        for area in cases:
            with self.assertRaises(acquire.AcquisitionError):
                acquire.scan_frame(out, area, device=V550_DEVICE)
        # Validation happens before the scanner is ever contacted.
        self.assertEqual(backend.calls, [])

    def test_film_type_flag_only_for_transparency_unit(self):
        backend = self.install_backend()
        acquire.scan_frame(
            self._path("tpu.tiff"),
            (0, 0, 36, 24),
            device=V550_DEVICE,
            source="Transparency Unit",
            film_type="Negative Film",
        )
        self.assertIn("--film-type", backend.calls[0])
        acquire.scan_frame(
            self._path("flat.tiff"),
            (0, 0, 36, 24),
            device=V550_DEVICE,
            source="Flatbed",
            film_type="Negative Film",
        )
        self.assertNotIn("--film-type", backend.calls[1])

    def test_source_and_film_type_set_before_scanning_options(self):
        """Regression (live 2026-11-29): epkowa resets resolution/preview
        options when --source changes, so source (and film-type) must be
        set BEFORE every scanning parameter or the request is silently
        discarded (a TPU "400 dpi" scan arrived at the hidden 300x320
        defaults)."""
        backend = self.install_backend()
        acquire.scan_frame(
            self._path("order.tiff"),
            (0, 0, 36, 24),
            device=V550_DEVICE,
            resolution=800,
            source="Transparency Unit",
            film_type="Negative Film",
        )
        cmd = backend.calls[0]
        self.assertLess(cmd.index("--source"), cmd.index("--resolution"))
        self.assertLess(cmd.index("--film-type"), cmd.index("--resolution"))

        acquire.preview_scan(
            self._path("order_fast.tiff"),
            device=V550_DEVICE,
            source="Transparency Unit",
            quality="fast",
        )
        fast = backend.calls[1]
        self.assertLess(fast.index("--source"), fast.index("--preview=yes"))

        acquire.preview_scan(
            self._path("order_detail.tiff"),
            device=V550_DEVICE,
            source="Transparency Unit",
            quality="detailed",
        )
        detailed = backend.calls[2]
        self.assertLess(detailed.index("--source"), detailed.index("--resolution"))

    def test_scan_frame_timeout_raises_acquisition_error(self):
        backend = self.install_backend(timeout_at={1})
        with self.assertRaises(acquire.AcquisitionError):
            acquire.scan_frame(
                self._path("slow.tiff"),
                (10, 20, 30, 40),
                device=V550_DEVICE,
                timeout=5,
            )

    # --- preview_scan ---------------------------------------------------

    def test_preview_scan_detailed_is_normal_scan(self):
        """Default quality="detailed": 400 dpi normal scan, no --preview."""
        backend = self.install_backend()
        out = self._path("preview.tiff")
        result = acquire.preview_scan(out, device=V550_DEVICE)

        cmd = backend.calls[0]
        self.assertIn("--resolution", cmd)
        self.assertEqual(cmd[cmd.index("--resolution") + 1], "400")
        self.assertFalse(any(a.startswith("--preview") for a in cmd))
        # Full-platen geometry for the Flatbed source.
        self.assertEqual(cmd[cmd.index("-l") + 1], "0")
        self.assertEqual(cmd[cmd.index("-t") + 1], "0")
        self.assertEqual(cmd[cmd.index("-x") + 1], "215.9")
        self.assertEqual(cmd[cmd.index("-y") + 1], "297.18")
        self.assertEqual(cmd[cmd.index("--mode") + 1], "Color")
        self.assertEqual(cmd[cmd.index("--depth") + 1], "8")

        # Geometry actually sent and pixels actually delivered.
        self.assertEqual(result["requested_mm"], (0, 0, 215.9, 297.18))
        self.assertEqual(result["width"], STUB_SIZE[0])
        self.assertEqual(result["height"], STUB_SIZE[1])
        self.assertNotIn("dpi_assumed", result)
        # Effective dpi is computed from those, never read from the tag.
        self.assertAlmostEqual(
            result["dpi"][0], STUB_SIZE[0] * 25.4 / 215.9, places=4
        )
        self.assertAlmostEqual(
            result["dpi"][1], STUB_SIZE[1] * 25.4 / 297.18, places=4
        )

    def test_preview_scan_fast_uses_preview_flag(self):
        """quality="fast": --preview=yes (equals form), no resolution flag."""
        backend = self.install_backend()
        out = self._path("preview_fast.tiff")
        acquire.preview_scan(out, device=V550_DEVICE, quality="fast")

        cmd = backend.calls[0]
        self.assertIn("--preview=yes", cmd)
        self.assertNotIn("--resolution", cmd)
        self.assertEqual(cmd[cmd.index("-x") + 1], "215.9")
        self.assertEqual(cmd[cmd.index("-y") + 1], "297.18")

    def test_preview_scan_rejects_unknown_quality(self):
        """Bad quality → AcquisitionError before any subprocess call."""
        backend = self.install_backend()
        with self.assertRaises(acquire.AcquisitionError):
            acquire.preview_scan(
                self._path("q.tiff"), device=V550_DEVICE, quality="bogus"
            )
        self.assertEqual(backend.calls, [])

    def test_preview_scan_source_geometry(self):
        """TPU sends the TPU constants; Flatbed the platen; else error."""
        backend = self.install_backend()
        acquire.preview_scan(
            self._path("tpu.tiff"),
            device=V550_DEVICE,
            source="Transparency Unit",
        )
        cmd = backend.calls[0]
        self.assertEqual(cmd[cmd.index("-l") + 1], "0")
        self.assertEqual(cmd[cmd.index("-t") + 1], "0")
        self.assertEqual(cmd[cmd.index("-x") + 1], "68.58")
        self.assertEqual(cmd[cmd.index("-y") + 1], "242.316")

        acquire.preview_scan(
            self._path("flat.tiff"), device=V550_DEVICE, source="Flatbed"
        )
        cmd = backend.calls[1]
        self.assertEqual(cmd[cmd.index("-x") + 1], "215.9")
        self.assertEqual(cmd[cmd.index("-y") + 1], "297.18")

        # Unknown source → AcquisitionError, no subprocess call at all.
        with self.assertRaises(acquire.AcquisitionError):
            acquire.preview_scan(
                self._path("bad.tiff"), device=V550_DEVICE, source="Film Feeder"
            )
        self.assertEqual(len(backend.calls), 2)

    def test_preview_scan_computed_dpi_overrides_the_tag(self):
        """Live-evidence case (2026-11-29, TPU preview): the TIFF tag
        claimed 400x400 while 808x3052 px over 68.58x242.316 mm is
        really ~(299.3, 319.9). The computed value wins; the tag is
        reported separately and never used."""
        backend = self.install_backend(dpi=(400, 400), size=(808, 3052))
        out = self._path("tpu_preview.tiff")
        result = acquire.preview_scan(
            out,
            device=V550_DEVICE,
            source="Transparency Unit",
            quality="fast",
        )

        self.assertEqual(result["requested_mm"], (0, 0, 68.58, 242.316))
        self.assertEqual((result["width"], result["height"]), (808, 3052))
        # Computed effective dpi ≈ the live measurement.
        self.assertAlmostEqual(result["dpi"][0], 299.3, delta=0.05)
        self.assertAlmostEqual(result["dpi"][1], 319.9, delta=0.05)
        # The tag is kept for the report only — and NOT used.
        self.assertEqual(result["dpi_tag"], (400.0, 400.0))
        self.assertNotEqual(result["dpi"], result["dpi_tag"])

    def test_preview_scan_dpi_tag_reported_separately(self):
        """dpi_tag is the tag's claim, independent of the computed dpi."""
        backend = self.install_backend(dpi=(150, 150))
        out = self._path("preview_tag.tiff")
        result = acquire.preview_scan(out, device=V550_DEVICE)

        self.assertEqual(result["dpi_tag"], (150.0, 150.0))
        # Computed over the full platen — nothing like the tag.
        self.assertAlmostEqual(
            result["dpi"][0], STUB_SIZE[0] * 25.4 / 215.9, places=4
        )
        self.assertNotEqual(result["dpi"], result["dpi_tag"])

    def test_preview_scan_dpi_tag_none_when_missing(self):
        """Tag-less TIFF → dpi_tag is None, but dpi is still computed."""
        backend = self.install_backend()  # stub TIFF without dpi tags
        out = self._path("preview_nodpi.tiff")
        result = acquire.preview_scan(out, device=V550_DEVICE)

        # The stub TIFF really carries no resolution tags. (Pillow's
        # reader still synthesises info["dpi"] == (1, 1) for such
        # files — preview_scan must recognise that as "no claim".)
        with Image.open(out) as im:
            self.assertNotIn(282, im.tag_v2)  # XResolution
            self.assertNotIn(283, im.tag_v2)  # YResolution

        self.assertIsNone(result["dpi_tag"])
        # No fallback, no assumption: the dpi is computed regardless.
        self.assertNotIn("dpi_assumed", result)
        self.assertAlmostEqual(
            result["dpi"][0], STUB_SIZE[0] * 25.4 / 215.9, places=4
        )
        self.assertAlmostEqual(
            result["dpi"][1], STUB_SIZE[1] * 25.4 / 297.18, places=4
        )

    def test_preview_scan_zero_pixel_output_raises(self):
        """Zero pixels over the geometry is 'nothing sensible' → error."""
        backend = self.install_backend()
        out = self._path("zero_px.tiff")

        class _ZeroImage:
            size = (0, 10)
            info = {}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        with mock.patch(
            "studio.acquire.Image.open", return_value=_ZeroImage()
        ):
            with self.assertRaises(acquire.AcquisitionError):
                acquire.preview_scan(out, device=V550_DEVICE)

    def test_preview_scan_film_type_only_for_transparency_unit(self):
        backend = self.install_backend()
        acquire.preview_scan(
            self._path("p1.tiff"),
            device=V550_DEVICE,
            source="Transparency Unit",
            film_type="Negative Film",
        )
        self.assertIn("--film-type", backend.calls[0])
        acquire.preview_scan(
            self._path("p2.tiff"),
            device=V550_DEVICE,
            source="Flatbed",
            film_type="Negative Film",
        )
        self.assertNotIn("--film-type", backend.calls[1])

    def test_preview_scan_failure_raises(self):
        out = self._path("failed.tiff")
        backend = self.install_backend(fail_outputs={out})
        with self.assertRaises(acquire.AcquisitionError):
            acquire.preview_scan(out, device=V550_DEVICE)

    def test_preview_scan_requires_scanner(self):
        backend = self.install_backend(scanner_absent=True)
        with self.assertRaises(acquire.ScannerNotReady):
            acquire.preview_scan(self._path("preview.tiff"))

    # --- scan_frames ----------------------------------------------------

    def test_scan_frames_single_pass_naming(self):
        backend = self.install_backend()
        frames = [(0, 0, 36, 24), (40, 0, 36, 24)]
        pattern = self._path("roll_frame{index:02d}.tiff")
        result = acquire.scan_frames(frames, pattern)

        self.assertFalse(result["stopped"])
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["completed"], 2)

        f1, f2 = result["frames"]
        self.assertEqual(f1["index"], 1)
        self.assertEqual(f1["area_mm"], (0, 0, 36, 24))
        self.assertEqual(
            f1["files"], [self._path("roll_frame01.tiff")]
        )
        self.assertEqual(
            f2["files"], [self._path("roll_frame02.tiff")]
        )
        for frame in result["frames"]:
            self.assertIsNone(frame["error"])
            self.assertIsInstance(frame["duration"], float)
            for path in frame["files"]:
                self.assertTrue(Path(path).exists())

    def test_scan_frames_multi_pass_naming_and_brightness(self):
        backend = self.install_backend()
        pattern = self._path("roll_frame{index:02d}.tiff")
        result = acquire.scan_frames(
            [(0, 0, 36, 24)], pattern, passes=(0, -40)
        )

        f1 = result["frames"][0]
        self.assertIsNone(f1["error"])
        self.assertEqual(
            f1["files"],
            [
                self._path("roll_frame01_p1.tiff"),
                self._path("roll_frame01_p2.tiff"),
            ],
        )
        for path in f1["files"]:
            self.assertTrue(Path(path).exists())

        scan_cmds = backend._scan_calls()
        # Pass 1 (offset 0) → no brightness flag; pass 2 → --brightness -40.
        self.assertNotIn("--brightness", scan_cmds[0])
        self.assertIn("--brightness", scan_cmds[1])
        self.assertEqual(scan_cmds[1][scan_cmds[1].index("--brightness") + 1], "-40")

    def test_scan_frames_passes_dict_brightness_and_contrast(self):
        """Dict passes forward both flags; _pN naming is unchanged."""
        backend = self.install_backend()
        pattern = self._path("roll_frame{index:02d}.tiff")
        result = acquire.scan_frames(
            [(0, 0, 36, 24)],
            pattern,
            passes=(
                {"brightness": -40, "contrast": 10},
                {"brightness": 5, "contrast": -5},
            ),
        )

        f1 = result["frames"][0]
        self.assertIsNone(f1["error"])
        self.assertEqual(
            f1["files"],
            [
                self._path("roll_frame01_p1.tiff"),
                self._path("roll_frame01_p2.tiff"),
            ],
        )
        c1, c2 = backend._scan_calls()
        self.assertEqual(c1[c1.index("--brightness") + 1], "-40")
        self.assertEqual(c1[c1.index("--contrast") + 1], "10")
        self.assertEqual(c2[c2.index("--brightness") + 1], "5")
        self.assertEqual(c2[c2.index("--contrast") + 1], "-5")

    def test_scan_frames_passes_dict_missing_keys_default_to_zero(self):
        """Partial dicts: missing keys omit their flag entirely."""
        backend = self.install_backend()
        pattern = self._path("part{index:02d}.tiff")
        result = acquire.scan_frames(
            [(0, 0, 36, 24)],
            pattern,
            passes=(
                {"brightness": -40},   # no contrast key
                {"contrast": 10},      # no brightness key
                {},                    # neither
            ),
        )

        for frame in result["frames"]:
            self.assertIsNone(frame["error"])
        c1, c2, c3 = backend._scan_calls()
        self.assertEqual(c1[c1.index("--brightness") + 1], "-40")
        self.assertNotIn("--contrast", c1)
        self.assertEqual(c2[c2.index("--contrast") + 1], "10")
        self.assertNotIn("--brightness", c2)
        self.assertNotIn("--brightness", c3)
        self.assertNotIn("--contrast", c3)

    def test_scan_frames_mixed_passes_keep_naming_rules(self):
        """[0, {...}] mixes legacy ints and dicts; naming rules hold."""
        backend = self.install_backend()
        pattern = self._path("mix{index:02d}.tiff")
        result = acquire.scan_frames(
            [(0, 0, 36, 24)], pattern, passes=[0, {"brightness": -40}]
        )

        f1 = result["frames"][0]
        self.assertIsNone(f1["error"])
        self.assertEqual(
            f1["files"],
            [self._path("mix01_p1.tiff"), self._path("mix01_p2.tiff")],
        )
        c1, c2 = backend._scan_calls()
        self.assertNotIn("--brightness", c1)
        self.assertNotIn("--contrast", c1)
        self.assertEqual(c2[c2.index("--brightness") + 1], "-40")
        self.assertNotIn("--contrast", c2)

    def test_scan_frames_dict_pass_single_names_without_suffix(self):
        """Exactly one pass → no _pN suffix, even as a dict."""
        backend = self.install_backend()
        pattern = self._path("one{index:02d}.tiff")
        result = acquire.scan_frames(
            [(0, 0, 36, 24)],
            pattern,
            passes=({"brightness": -40, "contrast": 10},),
        )

        f1 = result["frames"][0]
        self.assertEqual(f1["files"], [self._path("one01.tiff")])
        cmd = backend._scan_calls()[0]
        self.assertEqual(cmd[cmd.index("--brightness") + 1], "-40")
        self.assertEqual(cmd[cmd.index("--contrast") + 1], "10")

    def test_scan_frames_stop_check_cancelled_rest(self):
        backend = self.install_backend()
        frames = [(0, 0, 36, 24)] * 3
        pattern = self._path("frame{index:02d}.tiff")
        started, done = [], []
        state = {"checks": 0}

        def stop_check():
            state["checks"] += 1
            return state["checks"] > 1  # stop before frame 2

        result = acquire.scan_frames(
            frames,
            pattern,
            on_frame_start=lambda i, total: started.append((i, total)),
            on_frame_done=lambda i, r: done.append((i, r)),
            stop_check=stop_check,
        )

        self.assertTrue(result["stopped"])
        self.assertEqual(result["total"], 3)
        self.assertEqual(result["completed"], 1)

        f1, f2, f3 = result["frames"]
        self.assertIsNone(f1["error"])
        self.assertEqual(f2["error"], "cancelled")
        self.assertEqual(f3["error"], "cancelled")
        self.assertEqual(f2["files"], [])
        self.assertEqual(f3["files"], [])
        self.assertEqual(f3["duration"], 0.0)

        # Only frame 1 was ever attempted/scanned.
        self.assertEqual(started, [(1, 3)])
        self.assertEqual([d[0] for d in done], [1, 2, 3])
        self.assertEqual(done[1][1]["error"], "cancelled")
        self.assertEqual(len(backend._scan_calls()), 1)

    def test_scan_frames_failure_isolation(self):
        frame2 = self._path("f02.tiff")
        backend = self.install_backend(fail_outputs={frame2})
        frames = [(0, 0, 36, 24)] * 3
        pattern = self._path("f{index:02d}.tiff")

        result = acquire.scan_frames(frames, pattern)

        self.assertFalse(result["stopped"])
        self.assertEqual(result["completed"], 3)
        f1, f2, f3 = result["frames"]
        self.assertIsNone(f1["error"])
        self.assertIsNone(f3["error"])
        self.assertIsNotNone(f2["error"])
        self.assertIn("exit 1", f2["error"])
        self.assertEqual(f2["files"], [])
        # The batch kept going: frames 1 and 3 produced real files.
        self.assertTrue(Path(self._path("f01.tiff")).exists())
        self.assertTrue(Path(self._path("f03.tiff")).exists())

    def test_scan_frames_scanner_absent_isolates_per_frame(self):
        backend = self.install_backend(scanner_absent=True)
        frames = [(0, 0, 36, 24), (40, 0, 36, 24)]
        pattern = self._path("g{index:02d}.tiff")

        result = acquire.scan_frames(frames, pattern)

        self.assertFalse(result["stopped"])
        self.assertEqual(result["completed"], 2)
        for frame in result["frames"]:
            self.assertIsNotNone(frame["error"])
            self.assertIn("V550", frame["error"])
            self.assertEqual(frame["files"], [])

    def test_scan_frames_timeout_is_isolated(self):
        backend = self.install_backend(timeout_at={2})
        frames = [(0, 0, 36, 24)] * 3
        pattern = self._path("t{index:02d}.tiff")

        result = acquire.scan_frames(frames, pattern)

        f1, f2, f3 = result["frames"]
        self.assertIsNone(f1["error"])
        self.assertIsNone(f3["error"])
        self.assertIn("timed out", f2["error"])
        self.assertEqual(result["completed"], 3)

    def test_scan_frames_rejects_template_without_index(self):
        backend = self.install_backend()
        for bad in ("frame.tiff", "frame{idx:02d}.tiff", "{i}_out.tiff"):
            with self.assertRaises(ValueError):
                acquire.scan_frames([(0, 0, 36, 24)], self._path(bad))
        # Validation happens before any scanner interaction.
        self.assertEqual(backend.calls, [])

    def test_scan_frames_callbacks_receive_indices_and_results(self):
        backend = self.install_backend()
        frames = [(0, 0, 36, 24), (40, 0, 36, 24)]
        pattern = self._path("cb{index:02d}.tiff")
        started, done = [], []

        result = acquire.scan_frames(
            frames,
            pattern,
            on_frame_start=lambda i, total: started.append((i, total)),
            on_frame_done=lambda i, r: done.append((i, r)),
        )

        self.assertEqual(started, [(1, 2), (2, 2)])
        self.assertEqual([d[0] for d in done], [1, 2])
        self.assertEqual(done[0][1]["index"], 1)
        self.assertEqual(done[0][1]["files"], [self._path("cb01.tiff")])
        self.assertEqual(done[1][1]["index"], 2)
        self.assertIsNone(done[1][1]["error"])


if __name__ == "__main__":
    unittest.main()
