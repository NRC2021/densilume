"""Issue #54 — preview quality modes: "ultra" (800 dpi), pinned contract.

Headless contract tests for ``studio.acquire.preview_scan``'s three
quality modes. Every test monkeypatches ``studio.acquire.subprocess.run``
with a fake backend that (a) answers the ``scanimage -L`` probe with a
healthy V550 line and (b) writes a real ≥1000-byte 8-bit RGB TIFF to
each scan command's ``-o`` path, so the module's output-size check
passes. NO SCANNER IS EVER TOUCHED — the real ``scanimage`` never runs
under this module, and no GTK is imported.

Pinned historical bugs these tests guard:
- "ultra" is a NORMAL scan at 800 dpi with NO ``--preview`` flag —
  epkowa's preview mode lies about its DPI (never trust it for quality
  modes).
- "fast" uses the equals form ``--preview=yes`` and no resolution flag
  (PR #41).
- ``--source`` / ``--film-type`` come FIRST in every command, before
  all scanning parameters (PR #51: epkowa resets options on source
  change).
- Invalid quality strings raise ``AcquisitionError`` BEFORE any
  scanner/subprocess contact.
- Effective per-axis DPI stays computed from requested mm vs delivered
  px — never read from the TIFF tag.

Issue: https://github.com/NRC2021/pickle-negatives/issues/54

Run from the repo root:

    python3 -m unittest tests.test_acquire_quality -v
"""

import os
import random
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
        tempfile.mkdtemp(prefix="pn-quality-tests-", dir=_SCRATCH_BASE)
    ).resolve()


def write_stub_tiff(path, dpi=None, size=STUB_SIZE) -> None:
    """Write a real 8-bit RGB noise TIFF to ``path``.

    Deterministic noise (one shared ``random.Random(42)``; one noisy
    row repeated down the image). Passing ``dpi`` bakes real resolution
    tags into the TIFF; omitting it produces a TIFF with no resolution
    tags at all.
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

    ``scanimage -L`` probes answer with one healthy V550 line; scan
    commands get a real stub TIFF written to their ``-o`` path
    (carrying ``dpi`` when given) and return rc 0.
    """

    def __init__(self, dpi=None, size=STUB_SIZE):
        self.calls = []          # every command, in order
        self.dpi = dpi
        self.size = size

    def run(self, cmd, capture_output=True, text=True, timeout=None):
        self.calls.append(list(cmd))
        if "-L" in cmd:
            return FakeProc(0, SCANNER_LIST_STDOUT, "")
        out = cmd[cmd.index("-o") + 1]
        write_stub_tiff(out, dpi=self.dpi, size=self.size)
        return FakeProc(0, "", "")


class AcquireQualityTests(unittest.TestCase):
    """Quality-mode contract tests — the real scanner is never touched."""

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

    def _scan_cmd(self, backend, index=0):
        """The index-th non-probe command (skips `scanimage -L`)."""
        return [c for c in backend.calls if "-L" not in c][index]

    # --- the three quality modes ----------------------------------------

    def test_ultra_is_normal_scan_at_800_without_preview(self):
        """quality="ultra": --resolution 800, NO --preview flag at all.

        epkowa's preview mode lies about its DPI, so it is never used
        for a quality mode — ultra is a plain high-resolution scan.
        """
        backend = self.install_backend()
        out = self._path("ultra.tiff")
        result = acquire.preview_scan(out, device=V550_DEVICE, quality="ultra")

        cmd = self._scan_cmd(backend)
        self.assertIn("--resolution", cmd)
        self.assertEqual(cmd[cmd.index("--resolution") + 1], "800")
        self.assertFalse(
            any(a.startswith("--preview") for a in cmd),
            f"ultra must never use preview mode, got: {cmd}",
        )
        # Normal scan shape, unchanged from detailed.
        self.assertEqual(cmd[cmd.index("--mode") + 1], "Color")
        self.assertEqual(cmd[cmd.index("--depth") + 1], "8")
        self.assertEqual(cmd[cmd.index("--format") + 1], "tiff")
        self.assertEqual(result["exit_code"], 0)

    def test_ultra_dpi_computed_from_geometry_not_the_tag(self):
        """The TIFF tag is never trusted: dpi is computed from the
        requested mm and the delivered px even in ultra mode."""
        backend = self.install_backend(dpi=(400, 400))
        out = self._path("ultra_tag.tiff")
        result = acquire.preview_scan(out, device=V550_DEVICE, quality="ultra")

        self.assertEqual(result["requested_mm"], (0, 0, 215.9, 297.18))
        self.assertAlmostEqual(
            result["dpi"][0], STUB_SIZE[0] * 25.4 / 215.9, places=4
        )
        self.assertAlmostEqual(
            result["dpi"][1], STUB_SIZE[1] * 25.4 / 297.18, places=4
        )
        self.assertEqual(result["dpi_tag"], (400.0, 400.0))
        self.assertNotEqual(result["dpi"], result["dpi_tag"])

    def test_detailed_is_normal_scan_at_400_without_preview(self):
        """quality="detailed": --resolution 400, NO --preview flag."""
        backend = self.install_backend()
        out = self._path("detailed.tiff")
        acquire.preview_scan(out, device=V550_DEVICE, quality="detailed")

        cmd = self._scan_cmd(backend)
        self.assertIn("--resolution", cmd)
        self.assertEqual(cmd[cmd.index("--resolution") + 1], "400")
        self.assertFalse(any(a.startswith("--preview") for a in cmd))

    def test_fast_uses_preview_equals_form_without_resolution(self):
        """quality="fast": --preview=yes (equals form), no --resolution."""
        backend = self.install_backend()
        out = self._path("fast.tiff")
        acquire.preview_scan(out, device=V550_DEVICE, quality="fast")

        cmd = self._scan_cmd(backend)
        self.assertIn("--preview=yes", cmd)
        self.assertNotIn("--resolution", cmd)
        # The space form must never appear (PR #41).
        self.assertNotIn("--preview", cmd)

    # --- invalid quality ------------------------------------------------

    def test_invalid_quality_raises_before_any_subprocess_call(self):
        """Bad quality → AcquisitionError, subprocess.run never called."""
        backend = self.install_backend()
        out = self._path("bad.tiff")
        for bad in ("bogus", "", "ULTRA", "Ultra ", "hi-res", None):
            with self.assertRaises(acquire.AcquisitionError):
                acquire.preview_scan(out, device=V550_DEVICE, quality=bad)
        # Validation happens before the scanner is ever contacted —
        # not even the scanimage -L probe ran.
        self.assertEqual(backend.calls, [])

    # --- command order invariant (PR #51) -------------------------------

    def test_source_and_film_type_come_first_in_all_quality_modes(self):
        """--source and --film-type precede EVERY scanning parameter in
        all three modes: epkowa resets option values when the source
        changes, so anything sent earlier is silently discarded."""
        backend = self.install_backend()
        scanning_flags = (
            "--mode", "--depth", "--resolution", "--preview=yes",
            "--format", "-l", "-t", "-x", "-y",
        )
        for index, quality in enumerate(("ultra", "detailed", "fast")):
            out = self._path(f"order_{quality}.tiff")
            acquire.preview_scan(
                out,
                device=V550_DEVICE,
                source="Transparency Unit",
                film_type="Negative Film",
                quality=quality,
            )
            cmd = self._scan_cmd(backend, index=index)
            self.assertIn("--source", cmd)
            self.assertIn("--film-type", cmd)
            source_at = cmd.index("--source")
            film_at = cmd.index("--film-type")
            for flag in scanning_flags:
                if flag not in cmd:
                    continue
                self.assertLess(source_at, cmd.index(flag),
                                f"{quality}: --source after {flag}")
                self.assertLess(film_at, cmd.index(flag),
                                f"{quality}: --film-type after {flag}")


if __name__ == "__main__":
    unittest.main()
