"""Issue #1 — unit test suite for all five converter adapters.

Covers NegPy, darktable (negadoctor), Negative Vibes (nv-cli), minilab and
FilmScanKit through their uniform BaseAdapter contract:

- ``is_available()`` returns the correct boolean for present/absent tools
- ``validate_input()`` handles missing files, non-image files and real TIFFs
- ``convert()`` returns a ConversionResult with all fields populated
- the manifest JSON is written next to the outputs and parses cleanly
- output hashes are SHA-256 of the actual output bytes
- image stats are computed from real (small) image files
- a missing tool degrades gracefully: no exception, exit code -1, warning

No scanner and no real converter tool is ever invoked. Every adapter is
pointed at tiny stub executables (shell scripts) or nonexistent paths, and
all image fixtures are 8x6 in-memory TIFFs written by PIL. The darktable
adapter's snap plumbing is exercised through a fake ``snap`` on PATH, so
the real snap is never called.

Issue: https://github.com/NRC2021/densilume/issues/1

Run from the repo root:

    python3 -m unittest discover -s tests -v

or, if pytest is available (e.g. the pre-existing filmscan venv):

    /home/river/.venvs/filmscan/bin/python -m pytest tests/ -q

The file is written unittest-style, so both runners execute the same
tests. Uses only the standard library plus PIL (project-blessed dep).
"""

import hashlib
import json
import os
import shlex
import shutil
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image  # noqa: E402

from studio.adapters import (  # noqa: E402
    ConversionResult,
    DarktableAdapter,
    FilmScanKitAdapter,
    MinilabAdapter,
    NegPyAdapter,
    NegativeVibesAdapter,
    get_all_adapters,
    image_stats,
    run_tool,
    sha256_file,
)
from studio.adapters import darktable as darktable_module  # noqa: E402
from studio.adapters._common import (  # noqa: E402
    command_to_str,
    new_files,
    package_result,
    snapshot_files,
)
from studio.adapters.base import BaseAdapter  # noqa: E402

# md5-free zone: the empty-file SHA-256, for the hash tests.
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

# Where throwaway test data goes. /tmp/opencode is the workspace's
# preferred scratch location; fall back to the platform default.
_SCRATCH_BASE = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None


def make_scratch_dir() -> Path:
    """A private throwaway directory for one test."""
    return Path(tempfile.mkdtemp(prefix="pn-adapter-tests-", dir=_SCRATCH_BASE)).resolve()


def write_stub_script(path: Path, body: str) -> Path:
    """Write an executable /bin/sh stub script and return its path."""
    path.write_text("#!/bin/sh\n" + body.rstrip("\n") + "\n")
    path.chmod(0o755)
    return path


class AdapterTestBase(unittest.TestCase):
    """Shared fixtures and assertions for the adapter tests."""

    def setUp(self):
        self.tmp = make_scratch_dir()
        # Real, tiny scan fixture: 8x6 RGB TIFF with a deterministic gradient.
        self.input_path = self.tmp / "scan.tiff"
        image = Image.new("RGB", (8, 6))
        for y in range(6):
            for x in range(8):
                image.putpixel((x, y), (x * 30, y * 40, 128))
        image.save(self.input_path, format="TIFF")
        self.input_sha = sha256_file(str(self.input_path))
        # A file that exists but is not an image.
        self.garbage_path = self.tmp / "garbage.tif"
        self.garbage_path.write_bytes(b"this is definitely not a TIFF")
        # Fresh output directory for every test.
        self.out_dir = self.tmp / "out"
        self.out_dir.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- helpers

    def assertInputUntouched(self):
        """Hard constraint: the original scan file is never modified."""
        self.assertEqual(
            sha256_file(str(self.input_path)),
            self.input_sha,
            "the original scan file was modified during conversion",
        )

    def assertResultShape(self, result, name, exit_code):
        """A ConversionResult with every field correctly typed."""
        self.assertIsInstance(result, ConversionResult)
        self.assertEqual(result.adapter_name, name)
        self.assertEqual(result.exit_code, exit_code)
        self.assertIsInstance(result.command, str)
        self.assertGreaterEqual(result.duration_seconds, 0.0)
        self.assertIsInstance(result.tool_version, str)
        self.assertTrue(result.tool_version, "tool_version must be non-empty")
        self.assertIsInstance(result.warnings, list)
        self.assertIsInstance(result.outputs, list)
        self.assertIsInstance(result.output_hashes, dict)
        self.assertIsInstance(result.image_stats, dict)

    def assertManifest(self, result, name):
        """The manifest JSON exists, parses, and mirrors the result."""
        self.assertIsNotNone(result.manifest_path)
        manifest_path = Path(result.manifest_path)
        self.assertEqual(manifest_path.name, f"{name}_manifest.json")
        self.assertTrue(manifest_path.is_file(), f"manifest missing: {manifest_path}")
        loaded = json.loads(manifest_path.read_text())
        self.assertEqual(loaded, result.to_dict())
        self.assertEqual(loaded["adapter"], name)

    def assertWarningContaining(self, result, fragment):
        """Some warning in the result mentions the given fragment."""
        self.assertTrue(
            any(fragment in warning for warning in result.warnings),
            f"no warning contains {fragment!r}; warnings={result.warnings}",
        )

    def assertPackagedOutputs(self, result, names, copy_of_input=True):
        """Outputs, hashes and image stats are all consistent.

        Every stub "converter" copies the input unchanged, so each output
        must be hashed as the input bytes and profiled as the same TIFF.
        """
        self.assertEqual(result.outputs, [str(self.out_dir / n) for n in names])
        self.assertEqual(sorted(result.output_hashes), sorted(names))
        self.assertEqual(sorted(result.image_stats), sorted(names))
        for name in names:
            output_file = self.out_dir / name
            self.assertTrue(output_file.is_file(), f"output missing: {output_file}")
            self.assertEqual(
                result.output_hashes[name],
                sha256_file(str(output_file)),
                f"stored hash does not match {name}",
            )
            if copy_of_input:
                self.assertEqual(
                    result.output_hashes[name],
                    self.input_sha,
                    f"{name} should be a byte copy of the input",
                )
            stats = result.image_stats[name]
            self.assertNotIn("error", stats)
            self.assertEqual(stats["format"], "TIFF")
            self.assertEqual(stats["mode"], "RGB")
            self.assertEqual(stats["size"], [8, 6])
            self.assertEqual(stats["mean_rgb"], [105.0, 100.0, 128.0])


class SharedHelpersTests(AdapterTestBase):
    """The base-module plumbing every adapter relies on."""

    def test_sha256_file_known_values(self):
        """sha256_file matches hashlib for real and empty files."""
        blob = self.tmp / "blob.bin"
        blob.write_bytes(b"densilume")
        self.assertEqual(
            sha256_file(str(blob)), hashlib.sha256(b"densilume").hexdigest()
        )
        empty = self.tmp / "empty.bin"
        empty.write_bytes(b"")
        self.assertEqual(sha256_file(str(empty)), EMPTY_SHA256)

    def test_image_stats_rgb_tiff(self):
        """Stats of a real RGB TIFF: format, mode, size, mean, stddev."""
        stats = image_stats(str(self.input_path))
        self.assertEqual(stats["format"], "TIFF")
        self.assertEqual(stats["mode"], "RGB")
        self.assertEqual(stats["size"], [8, 6])
        self.assertEqual(stats["mean_rgb"], [105.0, 100.0, 128.0])
        mean, stddev = stats["mean_rgb"], stats["stddev_rgb"]
        self.assertEqual(len(stddev), 3)
        # Uniform 0..7 scaled by 30 -> population stddev 30*sqrt(5.25).
        self.assertAlmostEqual(stddev[0], 68.74, places=1)
        # Uniform 0..5 scaled by 40 -> 40*sqrt(35/12).
        self.assertAlmostEqual(stddev[1], 68.31, places=1)
        self.assertEqual(stddev[2], 0.0)
        self.assertGreaterEqual(mean[0], 0.0)

    def test_image_stats_l_mode(self):
        """The grayscale branch reports mean/stddev keys."""
        grey = self.tmp / "grey.tiff"
        Image.new("L", (4, 4), 77).save(grey, format="TIFF")
        stats = image_stats(str(grey))
        self.assertEqual(stats["format"], "TIFF")
        self.assertEqual(stats["mode"], "L")
        self.assertEqual(stats["mean"], 77.0)
        self.assertEqual(stats["stddev"], 0.0)
        self.assertNotIn("mean_rgb", stats)

    def test_image_stats_invalid_file(self):
        """A non-image yields an error dict, not an exception."""
        stats = image_stats(str(self.garbage_path))
        self.assertIn("error", stats)

    def test_conversion_result_to_dict_has_all_fields(self):
        """to_dict exposes the nine manifest fields."""
        result = ConversionResult(
            adapter_name="x",
            tool_version="1.0",
            command="x --in",
            exit_code=0,
            duration_seconds=1.23456,
            outputs=["a.tif"],
            output_hashes={"a.tif": "deadbeef"},
            image_stats={"a.tif": {"format": "TIFF"}},
            warnings=["w"],
        )
        as_dict = result.to_dict()
        self.assertEqual(
            sorted(as_dict),
            sorted(
                [
                    "adapter",
                    "tool_version",
                    "command",
                    "exit_code",
                    "duration_seconds",
                    "outputs",
                    "output_hashes",
                    "image_stats",
                    "warnings",
                ]
            ),
        )
        self.assertEqual(as_dict["adapter"], "x")
        self.assertEqual(as_dict["duration_seconds"], 1.235)

    def test_conversion_result_defaults_are_independent(self):
        """Two fresh results never share mutable default fields."""
        first, second = ConversionResult("a", "1", "c", 0, 0.0), ConversionResult(
            "b", "1", "c", 0, 0.0
        )
        first.outputs.append("leak.tif")
        first.warnings.append("leak")
        self.assertEqual(second.outputs, [])
        self.assertEqual(second.warnings, [])

    def test_save_manifest_writes_parseable_json(self):
        """save_manifest creates the dir, writes JSON, sets manifest_path."""
        result = ConversionResult("negpy", "9.9.9", "cmd", 0, 0.5)
        target = self.tmp / "fresh" / "manifests"
        returned = result.save_manifest(str(target))
        self.assertEqual(result.manifest_path, returned)
        path = Path(returned)
        self.assertEqual(path.name, "negpy_manifest.json")
        self.assertTrue(path.is_file())
        text = path.read_text()
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(json.loads(text), result.to_dict())

    def test_run_tool_captures_success(self):
        """A succeeding command: exit code, stdout, duration."""
        code, stdout, stderr, duration = run_tool(
            [sys.executable, "-c", "print('hello')"]
        )
        self.assertEqual(code, 0)
        self.assertEqual(stdout, "hello\n")
        self.assertEqual(stderr, "")
        self.assertGreaterEqual(duration, 0.0)

    def test_run_tool_reports_missing_binary(self):
        """A missing executable degrades to exit -1, never an exception."""
        missing = str(self.tmp / "no-such-tool")
        code, _, stderr, _ = run_tool([missing, "--flag"])
        self.assertEqual(code, -1)
        self.assertIn("tool not found", stderr)

    def test_run_tool_reports_timeout(self):
        """A hanging command is killed at the timeout and reported."""
        code, _, stderr, _ = run_tool(
            [sys.executable, "-c", "import time; time.sleep(30)"], timeout=1
        )
        self.assertEqual(code, -1)
        self.assertIn("timeout after 1s", stderr)

    def test_snapshot_and_new_files(self):
        """new_files returns only files created after the snapshot."""
        existing = self.out_dir / "existing.tif"
        existing.write_bytes(b"old")
        nested = self.out_dir / "sub"
        nested.mkdir()
        before = snapshot_files(self.out_dir)
        self.assertIn(existing, before)
        (nested / "new.tif").write_bytes(b"new")
        self.assertEqual(new_files(self.out_dir, before), [nested / "new.tif"])

    def test_package_result_hashes_and_profiles_outputs(self):
        """package_result: outputs found, hashed, profiled, manifest saved."""
        keep = self.out_dir / "keep.tif"
        keep.write_bytes(b"keep")
        before = snapshot_files(self.out_dir)
        created = self.out_dir / "created.tif"
        created.write_bytes(self.input_path.read_bytes())
        result = package_result(
            "negpy", "9.9.9", "cmd", 0, 0.25, self.out_dir, [], before
        )
        self.assertEqual(result.outputs, [str(created)])
        self.assertEqual(result.output_hashes, {"created.tif": sha256_file(str(created))})
        self.assertEqual(result.image_stats["created.tif"]["format"], "TIFF")
        self.assertEqual(result.warnings, [])
        self.assertManifest(result, "negpy")

    def test_package_result_warns_when_tool_produced_nothing(self):
        """Exit 0 with no new files is reported as a warning, not silence."""
        (self.out_dir / "preexisting").write_bytes(b"x")
        before = snapshot_files(self.out_dir)
        result = package_result(
            "minilab", "9", "cmd", 0, 0.1, self.out_dir, ["prior"], before
        )
        self.assertEqual(result.outputs, [])
        self.assertIn("tool exited successfully but produced no output files", result.warnings)
        self.assertIn("prior", result.warnings)

    def test_command_to_str(self):
        """Empty command is recorded as '(not run)'."""
        self.assertEqual(command_to_str([]), "(not run)")
        self.assertEqual(command_to_str(["a", "b c"]), "a 'b c'")


class ValidateInputTests(AdapterTestBase):
    """Issue #1: every adapter's validate_input handles bad input."""

    def test_missing_file_warns_for_every_adapter(self):
        missing = str(self.tmp / "nope.tiff")
        for adapter in get_all_adapters():
            with self.subTest(adapter=adapter.name):
                warnings = adapter.validate_input(missing)
                self.assertEqual(warnings, [f"Input file does not exist: {missing}"])

    def test_non_image_file_warns_for_every_adapter(self):
        for adapter in get_all_adapters():
            with self.subTest(adapter=adapter.name):
                warnings = adapter.validate_input(str(self.garbage_path))
                self.assertEqual(len(warnings), 1)
                self.assertTrue(warnings[0].startswith("Cannot open input as image"))

    def test_valid_tiff_is_silent_for_every_adapter(self):
        for adapter in get_all_adapters():
            with self.subTest(adapter=adapter.name):
                self.assertEqual(adapter.validate_input(str(self.input_path)), [])


class NegPyAdapterTests(AdapterTestBase):
    """NegPy: AppImage availability, AppRun extraction shortcut, packaging."""

    def setUp(self):
        super().setUp()
        self.appimage = self.tmp / "NegPy-9.9.9-x86_64.AppImage"
        self.appimage.write_bytes(b"fake appimage payload")
        self.squashfs_dir = self.tmp / "negpy-squashfs"
        self.squashfs_dir.mkdir()
        # Stub AppRun: renders by copying the --render input into --output-dir.
        # It also drops a file named like the manifest to prove that the
        # packaging step never lists the manifest as a converter output.
        write_stub_script(
            self.squashfs_dir / "AppRun",
            "\n".join(
                [
                    "input=''",
                    "outdir=''",
                    "prev=''",
                    "for arg in \"$@\"; do",
                    '  case "$prev" in',
                    '    --render) input="$arg" ;;',
                    '    --output-dir) outdir="$arg" ;;',
                    "  esac",
                    '  prev="$arg"',
                    "done",
                    'cp "$input" "$outdir/negpy_stub.tif"',
                    'cp "$input" "$outdir/negpy_manifest.json"',
                ]
            ),
        )

    def make_adapter(self, appimage=None, squashfs=None):
        return NegPyAdapter(
            appimage_path=str(appimage or self.appimage),
            squashfs_dir=str(squashfs or self.squashfs_dir),
        )

    def test_is_available_true_with_extracted_apprun(self):
        self.assertTrue(self.make_adapter().is_available())

    def test_is_available_true_with_appimage_only(self):
        empty_squashfs = self.tmp / "empty-squashfs"
        empty_squashfs.mkdir()
        self.assertTrue(self.make_adapter(squashfs=empty_squashfs).is_available())

    def test_is_available_false_when_tool_missing(self):
        adapter = self.make_adapter(
            appimage=self.tmp / "absent.AppImage", squashfs=self.tmp / "absent-dir"
        )
        self.assertFalse(adapter.is_available())

    def test_convert_missing_input_is_graceful(self):
        adapter = self.make_adapter(
            appimage=self.tmp / "absent.AppImage", squashfs=self.tmp / "absent-dir"
        )
        result = adapter.convert(str(self.tmp / "missing.tiff"), str(self.out_dir))
        self.assertResultShape(result, "negpy", -1)
        self.assertWarningContaining(result, "Input file does not exist")
        self.assertEqual(result.command, "(not run)")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "negpy")

    def test_convert_missing_tool_is_graceful(self):
        adapter = self.make_adapter(
            appimage=self.tmp / "absent.AppImage", squashfs=self.tmp / "absent-dir"
        )
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "negpy", -1)
        self.assertWarningContaining(result, "NegPy is not available")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "negpy")
        self.assertInputUntouched()

    def test_convert_success_with_stub_apprun(self):
        result = self.make_adapter().convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "negpy", 0)
        self.assertEqual(result.warnings, [])
        # The manifest-named decoy written by the stub is never packaged.
        self.assertPackagedOutputs(result, ["negpy_stub.tif"])
        self.assertIn("--render", result.command)
        self.assertIn("--original-size", result.command)
        self.assertManifest(result, "negpy")
        self.assertInputUntouched()

    def test_convert_options_passthrough(self):
        result = self.make_adapter().convert(
            str(self.input_path),
            str(self.out_dir),
            options={"format": "png", "bit_depth": 8, "original_size": False},
        )
        self.assertEqual(result.exit_code, 0)
        self.assertIn("--format png", result.command)
        self.assertIn("--bit-depth 8", result.command)
        self.assertNotIn("--original-size", result.command)


class DarktableAdapterTests(AdapterTestBase):
    """darktable: snap discovery, preset handling, staged export flow."""

    def setUp(self):
        super().setUp()
        # Fake XMP preset directory with all three named presets.
        self.xmp_dir = self.tmp / "xmp"
        self.xmp_dir.mkdir()
        for name in darktable_module.XMP_PRESETS.values():
            (self.xmp_dir / name).write_text("<xmp>stub preset</xmp>\n")
        # A fake `snap` executable: run --shell <snap> executes stdin.
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        write_stub_script(
            self.bin_dir / "snap",
            "shift 2\nexec sh -s",
        )
        # Stub darktable-cli: INPUT XMP OUTPUT [flags] -> copy input to output.
        self.stub_cli = write_stub_script(
            self.tmp / "stub-darktable-cli", 'cp "$1" "$3"'
        )
        # A darktable-cli that exits 0 without producing anything.
        self.stub_cli_empty = write_stub_script(self.tmp / "stub-cli-empty", "exit 0")
        self.staging_root = self.tmp / "staging"
        self.absent_cli = self.tmp / "absent-cli"

    def make_adapter(self, xmp_dir=None):
        return DarktableAdapter(
            xmp_dir=str(xmp_dir or self.xmp_dir),
            staging_root=str(self.staging_root),
        )

    @contextmanager
    def patched_environment(self, cli=None):
        """Wire PATH to the fake snap and point DARKTABLE_CLI at a stub."""
        with mock.patch.dict(
            os.environ,
            {"PATH": str(self.bin_dir) + os.pathsep + os.environ.get("PATH", "")},
        ), mock.patch.object(
            darktable_module, "DARKTABLE_CLI", str(cli or self.stub_cli)
        ):
            yield

    def staging_leftovers(self):
        if self.staging_root.exists():
            return list(self.staging_root.iterdir())
        return []

    def test_is_available_true_with_stubs(self):
        with self.patched_environment():
            self.assertTrue(self.make_adapter().is_available())

    def test_is_available_false_when_preset_missing(self):
        empty_xmp = self.tmp / "empty-xmp"
        empty_xmp.mkdir()
        self.assertFalse(self.make_adapter(xmp_dir=empty_xmp).is_available())

    def test_is_available_false_when_snap_missing(self):
        with mock.patch("shutil.which", return_value=None):
            self.assertFalse(self.make_adapter().is_available())

    def test_is_available_false_when_cli_missing(self):
        with self.patched_environment(cli=self.absent_cli):
            self.assertFalse(self.make_adapter().is_available())

    def test_convert_missing_input_is_graceful(self):
        result = self.make_adapter().convert(
            str(self.tmp / "missing.tiff"), str(self.out_dir)
        )
        self.assertResultShape(result, "darktable", -1)
        self.assertWarningContaining(result, "Input file does not exist")
        self.assertEqual(result.command, "(not run)")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "darktable")

    def test_convert_snap_missing_is_graceful(self):
        with mock.patch("shutil.which", return_value=None):
            result = self.make_adapter().convert(
                str(self.input_path), str(self.out_dir)
            )
        self.assertResultShape(result, "darktable", -1)
        self.assertWarningContaining(
            result, "darktable snap or negadoctor XMP presets are missing"
        )
        self.assertEqual(result.outputs, [])
        self.assertEqual(self.staging_leftovers(), [])
        self.assertManifest(result, "darktable")
        self.assertInputUntouched()

    def test_convert_xmp_preset_not_found_is_graceful(self):
        with self.patched_environment():
            result = self.make_adapter().convert(
                str(self.input_path),
                str(self.out_dir),
                options={"xmp_path": str(self.tmp / "absent.xmp")},
            )
        self.assertResultShape(result, "darktable", -1)
        self.assertWarningContaining(result, "XMP preset not found")
        self.assertEqual(result.outputs, [])
        self.assertEqual(self.staging_leftovers(), [])
        self.assertManifest(result, "darktable")

    def test_convert_unknown_preset_falls_back_to_color(self):
        with self.patched_environment():
            result = self.make_adapter().convert(
                str(self.input_path),
                str(self.out_dir),
                options={"preset": "bogus"},
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(
            result.warnings, ["unknown preset 'bogus', falling back to 'color'"]
        )
        self.assertPackagedOutputs(result, ["scan.jpg"])
        self.assertManifest(result, "darktable")

    def test_convert_success_with_fake_snap(self):
        with self.patched_environment():
            result = self.make_adapter().convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "darktable", 0)
        self.assertEqual(result.warnings, [])
        self.assertPackagedOutputs(result, ["scan.jpg"])
        self.assertIn("snap run --shell darktable.cli", result.command)
        self.assertIn("--core", result.command)
        self.assertEqual(self.staging_leftovers(), [])
        self.assertManifest(result, "darktable")
        self.assertInputUntouched()

    def test_convert_exit_zero_without_output_warns(self):
        with self.patched_environment(cli=self.stub_cli_empty):
            result = self.make_adapter().convert(str(self.input_path), str(self.out_dir))
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.outputs, [])
        self.assertWarningContaining(result, "darktable exited 0 but produced no output")
        self.assertWarningContaining(
            result, "tool exited successfully but produced no output files"
        )
        self.assertManifest(result, "darktable")


class DarktableShellQuotingTests(AdapterTestBase):
    """Issue #210: scan names with spaces, brackets, quotes or ``$`` convert.

    The adapter feeds a script to the darktable snap's shell. These tests run
    that exact script through ``bash`` (a fake ``snap`` on PATH execs
    ``bash -s`` in a private sandbox directory) with a stub ``darktable-cli``
    that records its argv NUL-separated and copies INPUT to OUTPUT. No real
    snap or darktable is ever run.

    Issue: https://github.com/NRC2021/densilume/issues/210

    Run from the repo root:

        python3 -m unittest tests.test_adapters.DarktableShellQuotingTests -v
    """

    def setUp(self):
        super().setUp()
        self.xmp_dir = self.tmp / "xmp"
        self.xmp_dir.mkdir()
        for name in darktable_module.XMP_PRESETS.values():
            (self.xmp_dir / name).write_text("<xmp>stub preset</xmp>\n")
        # The fake snap's shell works in this directory, so anything a name
        # might run as a command (`touch pwned`) would land here.
        self.sandbox = self.tmp / "sandbox"
        self.sandbox.mkdir()
        self.bin_dir = self.tmp / "bin"
        self.bin_dir.mkdir()
        write_stub_script(
            self.bin_dir / "snap",
            f"cd {shlex.quote(str(self.sandbox))} || exit 97\nexec bash -s",
        )
        self.argv_log = self.tmp / "cli-argv"
        self.stub_cli = write_stub_script(
            self.tmp / "stub-darktable-cli",
            f"printf '%s\\0' \"$@\" > {shlex.quote(str(self.argv_log))}\n"
            'cp "$1" "$3"',
        )
        self.staging_root = self.tmp / "staging"

    @contextmanager
    def patched_environment(self, cli=None):
        with mock.patch.dict(
            os.environ,
            {"PATH": str(self.bin_dir) + os.pathsep + os.environ.get("PATH", "")},
        ), mock.patch.object(
            darktable_module, "DARKTABLE_CLI", str(cli or self.stub_cli)
        ):
            yield

    def convert_named(self, name, staging_root=None):
        """Copy the fixture scan to `name` and convert it; return the result."""
        source = self.tmp / name
        shutil.copy2(self.input_path, source)
        source_sha = sha256_file(str(source))
        adapter = DarktableAdapter(
            xmp_dir=str(self.xmp_dir),
            staging_root=str(staging_root or self.staging_root),
        )
        if self.argv_log.exists():
            self.argv_log.unlink()
        for leftover in self.sandbox.iterdir():  # each subtest starts clean
            leftover.unlink()
        with self.patched_environment():
            result = adapter.convert(str(source), str(self.out_dir))
        self.assertEqual(sha256_file(str(source)), source_sha, "original modified")
        return result

    def recorded_argv(self):
        self.assertTrue(self.argv_log.is_file(), "the stub darktable-cli never ran")
        return self.argv_log.read_bytes().decode().split("\0")[:-1]

    def assertConvertedAsOneArgument(self, name, result):
        stem = Path(name).stem
        self.assertEqual(result.exit_code, 0, result.warnings)
        self.assertEqual(result.warnings, [])
        self.assertEqual(result.outputs, [str(self.out_dir / f"{stem}.jpg")])
        argv = self.recorded_argv()
        # INPUT XMP OUTPUT, each one whole argument, then the fixed flags.
        # The output is staged under a fixed name (darktable expands $(...)
        # in it) and copied back as <stem>.jpg.
        self.assertEqual(Path(argv[0]).name, name)
        self.assertEqual(Path(argv[1]).name, "preset.xmp")
        self.assertEqual(Path(argv[2]).name, "output.jpg")
        self.assertEqual(Path(argv[0]).parent, Path(argv[2]).parent)
        self.assertEqual(argv[3:5], ["--verbose", "--core"])
        self.assertEqual(argv[-1], "--disable-opencl")
        self.assertEqual(len(argv), 20, argv)
        self.assertEqual(list(self.sandbox.iterdir()), [])
        if self.staging_root.exists():
            self.assertEqual(list(self.staging_root.iterdir()), [])
        self.assertManifest(result, "darktable")

    def test_names_with_spaces_brackets_and_quotes_convert(self):
        for name in ("Roll 1.tif", "scan (1).tif", "Mum's roll.tif"):
            with self.subTest(name=name):
                result = self.convert_named(name)
                self.assertConvertedAsOneArgument(name, result)
                (self.out_dir / f"{Path(name).stem}.jpg").unlink()

    def test_shell_syntax_in_a_name_runs_nothing(self):
        for name in (
            "$(touch pwned).tif",
            "`touch pwned`.tif",
            "a; touch pwned; b.tif",
            "x && touch pwned.tif",
            'say "$HOME" $USER.tif',
        ):
            with self.subTest(name=name):
                result = self.convert_named(name)
                self.assertEqual(
                    list(self.sandbox.iterdir()), [], "a command in the name ran"
                )
                self.assertConvertedAsOneArgument(name, result)
                (self.out_dir / f"{Path(name).stem}.jpg").unlink()

    def test_darktable_variables_in_a_name_still_give_stem_jpg(self):
        # darktable-cli expands $(VARIABLE) and drops backslashes in its
        # OUTPUT argument (darktable 5.4 src/common/variables.c). This stub
        # does the same to OUTPUT before writing it, so the adapter must not
        # rely on darktable writing the scan's own name.
        self.stub_cli = write_stub_script(
            self.tmp / "expanding-darktable-cli",
            f"printf '%s\\0' \"$@\" > {shlex.quote(str(self.argv_log))}\n"
            "out=$(printf '%s' \"$3\" | sed -e 's/[$]([A-Za-z._]*)/2026/g' "
            "-e 's/[\\\\]\\(.\\)/\\1/g')\n"
            'cp "$1" "$out"',
        )
        for name in ("Roll $(YEAR).tif", "back\\slash.tif"):
            with self.subTest(name=name):
                result = self.convert_named(name)
                self.assertConvertedAsOneArgument(name, result)
                (self.out_dir / f"{Path(name).stem}.jpg").unlink()

    def test_staging_and_tool_paths_with_spaces_are_quoted(self):
        # The snap-private home, its config/cache dirs and the CLI path may
        # all contain spaces too; each must still be one argument.
        spaced_cli = self.tmp / "tool dir (x)" / "darktable-cli"
        spaced_cli.parent.mkdir()
        shutil.copy2(self.stub_cli, spaced_cli)
        self.stub_cli = spaced_cli
        self.staging_root = self.tmp / "snap home (2)" / "staging"
        result = self.convert_named("Roll 2.tif", staging_root=self.staging_root)
        self.assertConvertedAsOneArgument("Roll 2.tif", result)
        argv = self.recorded_argv()
        for flag in ("--configdir", "--cachedir"):
            value = argv[argv.index(flag) + 1]
            self.assertTrue(
                value.startswith(str(self.staging_root) + os.sep), (flag, value)
            )


class NegativeVibesAdapterTests(AdapterTestBase):
    """Negative Vibes: nv-cli availability, flags, failure propagation."""

    def setUp(self):
        super().setUp()
        self.stub_cli = write_stub_script(
            self.tmp / "stub-nv-cli",
            "\n".join(
                [
                    "input=''",
                    "output=''",
                    "prev=''",
                    "for arg in \"$@\"; do",
                    '  case "$prev" in',
                    '    render) input="$arg" ;;',
                    '    -o) output="$arg" ;;',
                    "  esac",
                    '  prev="$arg"',
                    "done",
                    'cp "$input" "$output"',
                ]
            ),
        )
        self.failing_cli = write_stub_script(self.tmp / "stub-nv-fail", "exit 4")

    def test_is_available_true_with_stub(self):
        self.assertTrue(NegativeVibesAdapter(cli_path=str(self.stub_cli)).is_available())

    def test_is_available_false_when_missing(self):
        adapter = NegativeVibesAdapter(cli_path=str(self.tmp / "absent-cli"))
        self.assertFalse(adapter.is_available())

    def test_is_available_false_when_not_executable(self):
        locked = self.tmp / "locked-cli"
        locked.write_text("#!/bin/sh\n")
        locked.chmod(0o644)
        self.assertFalse(NegativeVibesAdapter(cli_path=str(locked)).is_available())

    def test_convert_missing_input_is_graceful(self):
        adapter = NegativeVibesAdapter(cli_path=str(self.tmp / "absent-cli"))
        result = adapter.convert(str(self.tmp / "missing.tiff"), str(self.out_dir))
        self.assertResultShape(result, "negative_vibes", -1)
        self.assertWarningContaining(result, "Input file does not exist")
        self.assertEqual(result.command, "(not run)")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "negative_vibes")

    def test_convert_missing_tool_is_graceful(self):
        adapter = NegativeVibesAdapter(cli_path=str(self.tmp / "absent-cli"))
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "negative_vibes", -1)
        self.assertWarningContaining(result, "nv-cli not found or not executable")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "negative_vibes")
        self.assertInputUntouched()

    def test_convert_success_with_stub(self):
        adapter = NegativeVibesAdapter(cli_path=str(self.stub_cli))
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "negative_vibes", 0)
        self.assertEqual(result.warnings, [])
        self.assertPackagedOutputs(result, ["negative_vibes.ppm"])
        self.assertIn("render", result.command)
        self.assertIn("--diagnose", result.command)
        self.assertManifest(result, "negative_vibes")
        self.assertInputUntouched()

    def test_convert_options_passthrough(self):
        adapter = NegativeVibesAdapter(cli_path=str(self.stub_cli))
        result = adapter.convert(
            str(self.input_path),
            str(self.out_dir),
            options={"exposure": 0.5, "no_auto_crop": True, "diagnose": False},
        )
        self.assertEqual(result.exit_code, 0)
        self.assertIn("--exposure 0.5", result.command)
        self.assertIn("--no-auto-crop", result.command)
        self.assertNotIn("--diagnose", result.command)

    def test_convert_failure_is_propagated(self):
        adapter = NegativeVibesAdapter(cli_path=str(self.failing_cli))
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "negative_vibes", 4)
        self.assertWarningContaining(result, "nv-cli render failed (exit 4)")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "negative_vibes")


class MinilabAdapterTests(AdapterTestBase):
    """minilab: --version handshake, develop packaging, empty-output guard."""

    def setUp(self):
        super().setUp()
        self.version_cli = write_stub_script(
            self.tmp / "stub-minilab",
            "\n".join(
                [
                    'if [ "$1" = "--version" ]; then',
                    '  echo "minilab 9.9.9"',
                    "  exit 0",
                    "fi",
                    'cp "$2" "$3"',
                ]
            ),
        )
        self.noop_cli = write_stub_script(
            self.tmp / "stub-minilab-noop",
            "\n".join(
                [
                    'if [ "$1" = "--version" ]; then',
                    '  echo "minilab 9.9.9"',
                    "  exit 0",
                    "fi",
                    "exit 0",
                ]
            ),
        )
        self.broken_cli = write_stub_script(
            self.tmp / "stub-minilab-broken", 'echo "not minilab"\nexit 1'
        )

    def test_is_available_true_with_version_stub(self):
        adapter = MinilabAdapter(cli_path=str(self.version_cli))
        self.assertTrue(adapter.is_available())
        self.assertEqual(adapter._get_version(), "9.9.9")

    def test_is_available_false_when_version_fails(self):
        adapter = MinilabAdapter(cli_path=str(self.broken_cli))
        self.assertFalse(adapter.is_available())

    def test_is_available_false_when_missing(self):
        adapter = MinilabAdapter(cli_path=str(self.tmp / "absent-cli"))
        self.assertFalse(adapter.is_available())

    def test_convert_missing_input_is_graceful(self):
        adapter = MinilabAdapter(cli_path=str(self.tmp / "absent-cli"))
        result = adapter.convert(str(self.tmp / "missing.tiff"), str(self.out_dir))
        self.assertResultShape(result, "minilab", -1)
        self.assertWarningContaining(result, "Input file does not exist")
        self.assertEqual(result.command, "(not run)")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "minilab")

    def test_convert_missing_tool_is_graceful(self):
        adapter = MinilabAdapter(cli_path=str(self.tmp / "absent-cli"))
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "minilab", -1)
        self.assertWarningContaining(result, "minilab not found or not runnable")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "minilab")
        self.assertInputUntouched()

    def test_convert_success_with_stub(self):
        adapter = MinilabAdapter(cli_path=str(self.version_cli))
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "minilab", 0)
        self.assertEqual(result.warnings, [])
        self.assertEqual(result.tool_version, "9.9.9")
        self.assertPackagedOutputs(result, ["minilab.tif"])
        self.assertIn("develop", result.command)
        self.assertIn("--film colour", result.command)
        self.assertManifest(result, "minilab")
        self.assertInputUntouched()

    def test_convert_look_passthrough(self):
        adapter = MinilabAdapter(cli_path=str(self.version_cli))
        result = adapter.convert(
            str(self.input_path), str(self.out_dir), options={"look": "fuji"}
        )
        self.assertEqual(result.exit_code, 0)
        self.assertIn("--look fuji", result.command)

    def test_convert_exit_zero_without_output_warns(self):
        adapter = MinilabAdapter(cli_path=str(self.noop_cli))
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.outputs, [])
        self.assertWarningContaining(result, "minilab exited 0 but the expected output is missing")
        self.assertWarningContaining(
            result, "tool exited successfully but produced no output files"
        )
        self.assertManifest(result, "minilab")


class FilmScanKitAdapterTests(AdapterTestBase):
    """FilmScanKit: venv/project discovery, package version, cwd handling."""

    def setUp(self):
        super().setUp()
        # A stub "project": versioned package plus the CLI entry point.
        self.project_dir = self.tmp / "FilmScanKit"
        (self.project_dir / "filmscan").mkdir(parents=True)
        (self.project_dir / "filmscan" / "__init__.py").write_text(
            '__version__ = "9.9.9"\n'
        )
        (self.project_dir / "filmscan" / "cli.py").write_text("# stub cli\n")
        # A stub "python": process INPUT --out OUTDIR -> copy input there.
        self.stub_python = write_stub_script(
            self.tmp / "stub-python",
            "\n".join(
                [
                    "input=''",
                    "outdir=''",
                    "prev=''",
                    "for arg in \"$@\"; do",
                    '  case "$prev" in',
                    '    process) input="$arg" ;;',
                    '    --out) outdir="$arg" ;;',
                    "  esac",
                    '  prev="$arg"',
                    "done",
                    'cp "$input" "$outdir/filmscankit_stub.tif"',
                ]
            ),
        )
        self.failing_python = write_stub_script(self.tmp / "stub-python-fail", "exit 5")

    def make_adapter(self, project_dir=None, python_path=None):
        return FilmScanKitAdapter(
            project_dir=str(project_dir or self.project_dir),
            python_path=str(python_path or self.stub_python),
        )

    def test_is_available_true_with_stubs(self):
        self.assertTrue(self.make_adapter().is_available())

    def test_is_available_false_without_cli_module(self):
        (self.project_dir / "filmscan" / "cli.py").unlink()
        self.assertFalse(self.make_adapter().is_available())

    def test_is_available_false_without_python(self):
        adapter = self.make_adapter(python_path=self.tmp / "absent-python")
        self.assertFalse(adapter.is_available())

    def test_tool_version_read_from_package(self):
        self.assertEqual(self.make_adapter()._tool_version(), "9.9.9")

    def test_convert_missing_input_is_graceful(self):
        result = self.make_adapter().convert(
            str(self.tmp / "missing.tiff"), str(self.out_dir)
        )
        self.assertResultShape(result, "filmscankit", -1)
        self.assertWarningContaining(result, "Input file does not exist")
        self.assertEqual(result.command, "(not run)")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "filmscankit")

    def test_convert_missing_project_is_graceful(self):
        empty_project = self.tmp / "empty-project"
        empty_project.mkdir()
        adapter = self.make_adapter(project_dir=empty_project)
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "filmscankit", -1)
        self.assertWarningContaining(result, "FilmScanKit venv or project not found")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "filmscankit")
        self.assertInputUntouched()

    def test_convert_success_with_stub(self):
        result = self.make_adapter().convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "filmscankit", 0)
        self.assertEqual(result.warnings, [])
        self.assertEqual(result.tool_version, "9.9.9")
        self.assertPackagedOutputs(result, ["filmscankit_stub.tif"])
        self.assertTrue(result.command.startswith("(cwd: "))
        self.assertIn("-m filmscan.cli", result.command)
        self.assertIn("--negative", result.command)
        self.assertManifest(result, "filmscankit")
        self.assertInputUntouched()

    def test_convert_failure_is_propagated(self):
        adapter = self.make_adapter(python_path=self.failing_python)
        result = adapter.convert(str(self.input_path), str(self.out_dir))
        self.assertResultShape(result, "filmscankit", 5)
        self.assertWarningContaining(result, "FilmScanKit process failed (exit 5)")
        self.assertEqual(result.outputs, [])
        self.assertManifest(result, "filmscankit")


class RegistryTests(AdapterTestBase):
    """get_all_adapters: the uniform five-adapter registry."""

    def test_returns_all_five_named_adapters(self):
        adapters = get_all_adapters()
        self.assertEqual([a.name for a in adapters], [
            "negpy",
            "darktable",
            "negative_vibes",
            "minilab",
            "filmscankit",
        ])
        for adapter in adapters:
            with self.subTest(adapter=adapter.name):
                self.assertIsInstance(adapter, BaseAdapter)
                self.assertTrue(adapter.description)
                self.assertTrue(adapter.tool_path)


if __name__ == "__main__":
    unittest.main()
