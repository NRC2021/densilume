"""Tests for the adapter recovery layer (GitHub issue #2).

Stdlib unittest (no pytest on this host). No scanner and no real
converter tools are invoked — scripted adapter stand-ins plus one
real adapter class pointed at nonexistent paths.

Run from the repo root:  python3 -m unittest tests.test_recovery -v
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio.adapters import NegPyAdapter
from studio.adapters.base import ConversionResult
from studio.adapters.recovery import classify_failure, run_with_recovery, suggest_fix

INPUT_TIFF = Path.home() / "Downloads" / "Test.tiff"


def _result(exit_code=0, warnings=None):
    return ConversionResult(
        adapter_name="scripted",
        tool_version="test",
        command="(test)",
        exit_code=exit_code,
        duration_seconds=0.0,
        warnings=list(warnings or []),
    )


class _ScriptedAdapter:
    """Adapter stand-in: run_with_recovery only needs ``name``,
    ``tool_path`` and ``convert()``. Scripted results, no tool run."""

    name = "scripted"
    tool_path = "/nonexistent/tool"

    def __init__(self, script):
        self.script = list(script)
        self.convert_calls = 0

    def convert(self, input_path, output_dir, options=None):
        self.convert_calls += 1
        return self.script[min(self.convert_calls, len(self.script)) - 1]


class _CrashingAdapter(_ScriptedAdapter):
    def convert(self, input_path, output_dir, options=None):
        self.convert_calls += 1
        raise RuntimeError("boom")


class _OkAdapter(_ScriptedAdapter):
    def convert(self, input_path, output_dir, options=None):
        self.convert_calls += 1
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "positive.tif").write_bytes(b"fake-but-present")
        return _result(0)


class ClassifyTests(unittest.TestCase):
    def test_fatal_signatures(self):
        warnings = [
            "tool not found: /x",
            "NegPy is not available (no AppImage and no extracted AppRun)",
            "nv-cli not found or not executable: /x",
            "minilab not found or not runnable: /x",
            "darktable snap or negadoctor XMP presets are missing",
            "FilmScanKit venv or project not found: /x",
            "Input file does not exist: /x.tif",
        ]
        for warning in warnings:
            self.assertEqual(classify_failure(_result(1, [warning])), "fatal", warning)

    def test_retryable_signatures(self):
        warnings = [
            "timeout after 600s",
            "minilab develop failed (exit 1): oops",
            "NegPy render failed (exit 2): traceback text",
        ]
        for warning in warnings:
            self.assertEqual(
                classify_failure(_result(1, [warning])), "retryable", warning
            )


class SuggestTests(unittest.TestCase):
    def _adapter(self):
        return _ScriptedAdapter([])

    def test_timeout_suggestion(self):
        text = suggest_fix(self._adapter(), _result(1, ["timeout after 600s"]))
        self.assertIn("Timed out", text)
        self.assertIn("Timeout per adapter", text)

    def test_missing_tool_suggestion(self):
        text = suggest_fix(self._adapter(), _result(1, ["tool not found: /x"]))
        self.assertIn("Tool unavailable", text)
        self.assertIn("/nonexistent/tool", text)

    def test_missing_input_suggestion(self):
        text = suggest_fix(
            self._adapter(), _result(1, ["Input file does not exist: /x.tif"])
        )
        self.assertIn("input scan", text)

    def test_generic_suggestion(self):
        text = suggest_fix(self._adapter(), _result(1, ["render failed (exit 2)"]))
        self.assertIn("The tool failed", text)


class RetryTests(unittest.TestCase):
    def setUp(self):
        # /tmp/opencode is the development workspace's preferred scratch
        # location; fall back to the platform default elsewhere (CI).
        scratch = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None
        self.out = tempfile.mkdtemp(prefix="issue2-test-", dir=scratch)

    def test_transient_failure_retries_to_success(self):
        adapter = _ScriptedAdapter([
            _result(1, ["timeout after 1s"]),
            _result(1, ["timeout after 1s"]),
            _result(0),
        ])
        with mock.patch("time.sleep") as sleep:
            result = run_with_recovery(
                adapter, "in.tif", self.out,
                {"max_retries": 2, "retry_backoff": 2.0},
            )
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(adapter.convert_calls, 3)
        self.assertTrue(
            any("recovered: succeeded on attempt 3" in w for w in result.warnings)
        )
        # exponential backoff: 2.0 then 4.0
        self.assertEqual(sleep.call_args_list, [mock.call(2.0), mock.call(4.0)])

    def test_persistent_failure_gives_up(self):
        adapter = _ScriptedAdapter([_result(1, ["timeout after 1s"])])
        with mock.patch("time.sleep"):
            result = run_with_recovery(
                adapter, "in.tif", self.out,
                {"max_retries": 1, "retry_backoff": 0.0},
            )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(adapter.convert_calls, 2)  # 1 attempt + 1 retry
        self.assertTrue(
            any("gave up after 2 attempt(s)" in w for w in result.warnings)
        )
        self.assertTrue(any("Timed out" in w for w in result.warnings))

    def test_crashing_adapter_is_caught_and_reported(self):
        adapter = _CrashingAdapter([])
        with mock.patch("time.sleep"):
            result = run_with_recovery(
                adapter, "in.tif", self.out,
                {"max_retries": 1, "retry_backoff": 0.0},
            )
        self.assertEqual(result.exit_code, -1)
        self.assertEqual(adapter.convert_calls, 2)
        joined = " ".join(result.warnings)
        self.assertIn("gave up after 2 attempt(s)", joined)
        self.assertIn("RuntimeError", joined)

    def test_zero_retries_is_single_attempt(self):
        adapter = _ScriptedAdapter([_result(1, ["timeout after 1s"])])
        with mock.patch("time.sleep") as sleep:
            result = run_with_recovery(
                adapter, "in.tif", self.out,
                {"max_retries": 0, "retry_backoff": 9.0},
            )
        self.assertEqual(result.exit_code, 1)
        self.assertEqual(adapter.convert_calls, 1)
        sleep.assert_not_called()


class FallbackTests(unittest.TestCase):
    """Issue #2 acceptance: one adapter failing must not stop others."""

    def setUp(self):
        # Same portability rule as RetryTests: /tmp/opencode is a
        # development-workspace convention; CI runners lack it.
        scratch = "/tmp/opencode" if os.path.isdir("/tmp/opencode") else None
        self.out = tempfile.mkdtemp(prefix="issue2-fallback-", dir=scratch)

    @unittest.skipUnless(INPUT_TIFF.exists(), "shared test scan not present")
    def test_missing_tool_fails_fast_with_suggestion(self):
        # The issue's own scenario: a tool that is not there. Simulated
        # via constructor overrides — no real binary is touched.
        adapter = NegPyAdapter(
            appimage_path="/nonexistent/negpy.AppImage",
            squashfs_dir="/nonexistent/negpy-squashfs",
        )
        with mock.patch("time.sleep") as sleep:
            result = run_with_recovery(
                adapter, str(INPUT_TIFF), self.out,
                {"max_retries": 5, "retry_backoff": 9.0},
            )
        self.assertNotEqual(result.exit_code, 0)
        self.assertTrue(
            any("gave up after 1 attempt(s)" in w for w in result.warnings)
        )
        self.assertTrue(any("Tool unavailable" in w for w in result.warnings))
        sleep.assert_not_called()  # fatal: never a pointless retry wait

    def test_broken_adapter_does_not_stop_the_ok_one(self):
        broken = _ScriptedAdapter([_result(1, ["tool not found: /x"])])
        ok = _OkAdapter([_result(0)])
        options = {"max_retries": 1, "retry_backoff": 0.0}

        broken_result = run_with_recovery(broken, "in.tif", self.out + "/b", options)
        ok_result = run_with_recovery(ok, "in.tif", self.out + "/o", options)

        self.assertNotEqual(broken_result.exit_code, 0)
        self.assertEqual(ok_result.exit_code, 0)
        self.assertTrue((Path(self.out + "/o") / "positive.tif").exists())


if __name__ == "__main__":
    unittest.main()
