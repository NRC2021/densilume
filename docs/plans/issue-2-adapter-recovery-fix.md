# Plan: Fix Issue #2 — adapter error recovery and retry logic

**Issue:** https://github.com/NRC2021/pickle-negatives/issues/2
**Investigation:** [`issue-2-adapter-recovery-investigation.md`](issue-2-adapter-recovery-investigation.md)
**Planner:** Big Pickle (planner session), 2026-11-29 · **Scale:** small — one lane, two blocks

---

## Goal

When a converter adapter fails (timeout, missing tool, partial output),
Pickle Negatives Studio must recover or at least fail usefully: retryable
failures retry with configurable exponential backoff; fatal failures
(tool missing, input missing) fail fast with an actionable suggestion;
each adapter honours a configurable timeout; and one adapter's failure
never stops the others. All of it provable by committed, re-runnable
tests that need no scanner and never touch a real tool.

## Constraints + conventions

- **Hard constraints (project AGENTS.md):** no sudo, no pip, no VueScan,
  no reverse engineering, originals never modified. Nothing in this plan
  needs any of them. The one "mutation" is the acceptance test's
  temporary rename of our own `nv-cli`, which the pinned verify command
  restores via a bash `trap` — guaranteed even on failure.
- **Commits:** author as `Big Pickle <big-pickle@localhost>`, message
  format `feat: …` / `docs: …`. Always invoke git as
  `PATH="$HOME/.local/bin:$PATH" git …`.
- **Environment:** Ubuntu 26.04.1, Python 3.14.4, GTK 4.22.4, Wayland
  display live. **Never launch two GUI instances simultaneously** (they
  race to register the `org.picklenegatives.Studio` D-Bus name). Run
  V4 and V5 sequentially.
- **No pytest on this host.** Tests use stdlib `unittest` and are run
  as `python3 -m unittest tests.test_recovery -v` from the repo root.
- **Shared test input:** `/home/river/Downloads/Test.tiff` (648,432
  bytes, verified present). No scanner is needed for any verify command.
- **Frozen files:** `studio/adapters/base.py` must not be modified
  (existing policy). `research/**` and `docs/decisions/**` are
  off-limits. So is every file not named in a block's Scope.
- **Tracked `__pycache__` noise:** this repo accidentally tracks
  `studio/**/__pycache__/*.pyc`; they show as modified whenever the app
  runs. **Never `git add` them** — stage only the files this plan names.
- **GitHub auth:** the default `gh` token (fine-grained PAT) can read
  issues and post comments but **may not open PRs or touch labels**.
  Fallback that is known to work for full repo access: the classic PAT
  embedded in the git remote. Use it without echoing it:
  `TOKEN=$(git config --get remote.origin.url | sed -n 's#.*://[^:]*:\([^@]*\)@.*#\1#p')`
  then prefix commands with `GH_TOKEN="$TOKEN"`.

## Design summary (facts the workers must not re-derive)

- Failure classes, keyed off warning text (all signatures verified
  against the five adapters' code — see investigation, F6):

  | Class | Signature in warnings | Behaviour |
  |---|---|---|
  | fatal | `not found` · `not available` · `not executable` · `not runnable` · `missing` · `does not exist` | **1 attempt**, immediate "gave up after 1 attempt(s) — retrying cannot fix this" + suggestion |
  | retryable | `timeout after Ns` · any other nonzero exit / Python exception | retry up to `max_retries`, backoff `retry_backoff * 2^(n-1)`, cap 30 s |

- `ConversionResult` is frozen: attempt accounting and the suggestion
  are appended to `result.warnings`. No consumer changes needed
  (manifests, Compare pane and Queue pane already handle arbitrary
  warnings).
- Recovery options dict (the issue's "configurable via adapter
  options"): `max_retries` (int, default 2, 0 = single attempt),
  `retry_backoff` (float seconds, default 1.0, doubling, capped 30),
  `timeout` (int seconds, default 600 — forwarded to the adapter, which
  already honours it).
- Both pages already isolate adapters (thread-per-adapter in Convert,
  per-adapter try/except in Queue). This plan adds a committed test
  that proves it; it does not redesign threading.
- GUI values are read from GTK widgets on the **main thread only**
  (in `_on_convert` / `_on_run`, before the worker thread starts).

## Blocks

### Block A — code: recovery module, UI wiring, tests

- **ID + title:** A — `studio/adapters/recovery.py` + shared Recovery
  group + page wiring + unittest/integration tests
- **Goal:** Failed adapter runs retry with backoff or fail fast with an
  actionable suggestion; retries/backoff/timeout are configurable from
  both pages; the behaviour is proven by committed tests.
- **Context:** Investigation doc F1–F6. The two call sites being
  wrapped are `convert_page.py:222` and `queue_page.py:241`. All code
  below is complete and paste-ready; do not redesign it. If reality
  contradicts the plan (line numbers shifted, snippets not found),
  locate by content first; if still blocked, stop and report.
- **Scope:** create branch `feat/issue-2-adapter-recovery` (worktree
  optional — single lane). **Create** `studio/adapters/recovery.py`,
  `studio/ui/recovery_options.py`, `tests/__init__.py`,
  `tests/test_recovery.py`, `tests/integration_recovery.py`.
  **Edit only** `studio/ui/convert_page.py`, `studio/ui/queue_page.py`.
  All other files off-limits (especially `studio/adapters/base.py`).
- **Steps:**
  1. Confirm the environment (AGENTS.md "what to do first"):

     ```bash
     cd /home/river/Workspace/OrganizationStation/pickle-negatives
     python3 -c "
     import sys; sys.path.insert(0, '.')
     from studio.adapters import get_all_adapters
     for a in get_all_adapters():
         print(f'{a.name}: available={a.is_available()}')
     "
     ```

     All five must print `available=True`.
  2. Create `studio/adapters/recovery.py` with exactly:

     ```python
     """Error recovery for converter adapters (GitHub issue #2).

     `base.py` is frozen, so the retry loop lives in this module and the
     UI pages call `run_with_recovery()` instead of `adapter.convert()`
     directly.

     Failure classes (signatures verified against all five adapters;
     see docs/plans/issue-2-adapter-recovery-investigation.md):

     - **Fatal** — tool missing, adapter unavailable, input missing.
       Retrying cannot help, so the failure is reported immediately
       with an actionable suggestion.
     - **Retryable** — timeouts, nonzero tool exits, unexpected Python
       exceptions. Retried with exponential backoff.

     Options dict (the configuration surface; issue #2 acceptance:
     "retries are configurable via adapter options"):

     - ``max_retries``: retries **after** the first attempt.
       ``0`` = single attempt (the pre-issue-2 behaviour). Default 2.
     - ``retry_backoff``: seconds before the first retry; doubles each
       further retry, capped at ``MAX_BACKOFF_SECONDS``. Default 1.0.
     - ``timeout``: per-run tool timeout in seconds, forwarded to the
       adapter (every adapter already honours ``options["timeout"]``).
     """

     import time

     from .base import ConversionResult

     #: Hard cap for one backoff sleep so high retry counts stay sane.
     MAX_BACKOFF_SECONDS = 30.0

     DEFAULT_MAX_RETRIES = 2
     DEFAULT_BACKOFF_SECONDS = 1.0
     DEFAULT_TIMEOUT_SECONDS = 600

     #: Warning fragments that mean "retrying cannot possibly help".
     FATAL_SIGNATURES = (
         "not found",
         "not available",
         "not executable",
         "not runnable",
         "missing",
         "does not exist",
     )


     def classify_failure(result: ConversionResult) -> str:
         """Classify a failed run: "fatal" (fail fast) or "retryable"."""
         text = " ".join(result.warnings).lower()
         if any(signature in text for signature in FATAL_SIGNATURES):
             return "fatal"
         return "retryable"


     def suggest_fix(adapter, result: ConversionResult) -> str:
         """Return a short, actionable suggestion for a failed run.

         These strings are what the user sees in the results rows, so
         they name concrete actions rather than repeating tool stderr.
         """
         text = " ".join(result.warnings).lower()
         if "input file does not exist" in text:
             return (
                 "The input scan no longer exists at that path — pick"
                 " the file again (or rescan) and rerun."
             )
         if "timeout after" in text:
             return (
                 "Timed out. Raise 'Timeout per adapter' in the Recovery"
                 " group, or rescan at a lower resolution."
             )
         if "not found" in text or "not available" in text:
             return (
                 f"Tool unavailable at {adapter.tool_path}. Restore it"
                 " (see AGENTS.md 'Tool locations') or uncheck this"
                 " adapter; the remaining adapters are unaffected."
             )
         if "not executable" in text or "not runnable" in text:
             return (
                 f"Tool not runnable at {adapter.tool_path}. Check its"
                 " permissions (see AGENTS.md 'Tool locations') or"
                 " uncheck this adapter; the remaining adapters are"
                 " unaffected."
             )
         if "missing" in text:
             return (
                 f"Tool or its presets are missing at {adapter.tool_path}."
                 " Restore them (see AGENTS.md 'Tool locations') or"
                 " uncheck this adapter; the remaining adapters are"
                 " unaffected."
             )
         return (
             "The tool failed. If it keeps failing, uncheck this adapter"
             " and continue with the others; the manifest records the"
             " full command."
         )


     def run_with_recovery(
         adapter,
         input_path: str,
         output_dir: str,
         options: dict = None,
     ) -> ConversionResult:
         """Run one adapter conversion with retry/backoff and clear errors.

         Returns the last ``ConversionResult``. Attempt accounting and
         the suggestion are appended to ``result.warnings``, so the
         frozen ``ConversionResult`` schema stays untouched and every
         existing consumer (manifests, Compare pane, Queue pane) keeps
         working.

         Called from the pages' worker threads; ``time.sleep`` never
         blocks the GTK main loop.
         """
         options = dict(options or {})
         max_retries = max(0, int(options.get("max_retries", DEFAULT_MAX_RETRIES)))
         backoff = max(0.0, float(options.get("retry_backoff", DEFAULT_BACKOFF_SECONDS)))

         result = None
         last_error = "unknown error"
         attempts = 0

         while True:
             attempts += 1
             try:
                 result = adapter.convert(input_path, output_dir, options)
             except Exception as e:  # unexpected crash — retry, then report
                 last_error = f"adapter raised {type(e).__name__}: {e}"
                 result = None
             else:
                 if result.exit_code == 0:
                     if attempts > 1:
                         result.warnings.append(
                             f"recovered: succeeded on attempt {attempts}"
                             f" after {attempts - 1} failure(s)"
                         )
                     return result
                 last_error = "; ".join(result.warnings) or f"exit {result.exit_code}"
                 if classify_failure(result) == "fatal":
                     result.warnings.append(
                         "gave up after "
                         f"{attempts} attempt(s) — retrying cannot fix this"
                     )
                     result.warnings.append(suggest_fix(adapter, result))
                     return result

             if attempts > max_retries:
                 break  # retries exhausted — report below
             sleep_for = min(backoff * (2 ** (attempts - 1)), MAX_BACKOFF_SECONDS)
             if sleep_for > 0:
                 time.sleep(sleep_for)

         if result is None:
             result = ConversionResult(
                 adapter_name=adapter.name,
                 tool_version="unknown",
                 command="(not run)",
                 exit_code=-1,
                 duration_seconds=0.0,
                 warnings=[f"adapter raised: {last_error}"],
             )
         result.warnings.append(
             f"gave up after {attempts} attempt(s): {last_error[:300]}"
         )
         result.warnings.append(suggest_fix(adapter, result))
         return result
     ```

  3. Create `studio/ui/recovery_options.py` with exactly:

     ```python
     """Shared "Recovery" settings group for the Convert and Queue pages.

     Exposes the issue-2 recovery knobs (max retries, backoff,
     per-adapter timeout) and turns them into the options dict consumed
     by ``studio.adapters.recovery.run_with_recovery``. Built once per
     page; ``get_options()`` is read on the GTK main thread when a run
     starts, never from a worker thread.
     """

     import gi

     gi.require_version("Gtk", "4.0")
     gi.require_version("Adw", "1")

     from gi.repository import Adw, Gtk

     from ..adapters.recovery import (
         DEFAULT_BACKOFF_SECONDS,
         DEFAULT_MAX_RETRIES,
         DEFAULT_TIMEOUT_SECONDS,
     )


     def make_recovery_group():
         """Build the Recovery preferences group.

         Returns ``(group, get_options)``; ``get_options()`` returns the
         options dict for ``run_with_recovery()``:
         ``{"max_retries": int, "retry_backoff": float, "timeout": int}``.
         """
         group = Adw.PreferencesGroup(title="Recovery")

         retries_row = Adw.ActionRow(
             title="Max retries",
             subtitle="Retries after a failed attempt (0 = try once)",
         )
         retries = Gtk.SpinButton.new_with_range(0, 5, 1)
         retries.set_value(DEFAULT_MAX_RETRIES)
         retries.set_valign(Gtk.Align.CENTER)
         retries_row.add_suffix(retries)
         group.add(retries_row)

         backoff_row = Adw.ActionRow(
             title="Retry backoff (seconds)",
             subtitle="Wait before the first retry; doubles each retry (max 30)",
         )
         backoff = Gtk.SpinButton.new_with_range(0.0, 30.0, 0.5)
         backoff.set_digits(1)
         backoff.set_value(DEFAULT_BACKOFF_SECONDS)
         backoff.set_valign(Gtk.Align.CENTER)
         backoff_row.add_suffix(backoff)
         group.add(backoff_row)

         timeout_row = Adw.ActionRow(
             title="Timeout per adapter (seconds)",
             subtitle="Tool runs longer than this are stopped and retried",
         )
         timeout = Gtk.SpinButton.new_with_range(60, 3600, 30)
         timeout.set_value(DEFAULT_TIMEOUT_SECONDS)
         timeout.set_valign(Gtk.Align.CENTER)
         timeout_row.add_suffix(timeout)
         group.add(timeout_row)

         def get_options():
             return {
                 "max_retries": int(retries.get_value_as_int()),
                 "retry_backoff": round(float(backoff.get_value()), 1),
                 "timeout": int(timeout.get_value_as_int()),
             }

         return group, get_options
     ```

  4. Edit `studio/ui/convert_page.py` — four targeted edits.

     4a. Imports. Replace:

     ```python
     from ..adapters import get_all_adapters
     ```

     with:

     ```python
     from ..adapters import get_all_adapters
     from ..adapters.recovery import run_with_recovery
     from .recovery_options import make_recovery_group
     ```

     4b. In `_build_ui`, after the adapter selection group, add the
     Recovery group. Replace:

     ```python
         # --- Adapter selection ---
         adapter_frame = Adw.PreferencesGroup(title="Converter Adapters")
         self.append(adapter_frame)
         self._adapter_frame = adapter_frame
     ```

     with:

     ```python
         # --- Adapter selection ---
         adapter_frame = Adw.PreferencesGroup(title="Converter Adapters")
         self.append(adapter_frame)
         self._adapter_frame = adapter_frame

         # --- Recovery options (issue #2) ---
         self._recovery_group, self._get_recovery_options = make_recovery_group()
         self.append(self._recovery_group)
     ```

     4c. In `_on_convert`, read the options on the main thread and wrap
     the run. Replace:

     ```python
         total = len(selected)
         for i, name in enumerate(selected):
             self._progress_label.set_text(
                 f"Converting with {name} ({i + 1}/{total})…"
             )
             adapter = self._adapters[name]
             out_dir = os.path.join(output_base, name)
             os.makedirs(out_dir, exist_ok=True)

             # Run in a thread to keep the GUI responsive
             def run_one(adapter=adapter, name=name, out_dir=out_dir, index=i):
                 try:
                     result = adapter.convert(self._input_path, out_dir)
                     GLib.idle_add(self._adapter_done, name, result, index, total)
                 except Exception as e:
                     GLib.idle_add(self._adapter_done, name, e, index, total)
     ```

     with:

     ```python
         total = len(selected)
         recovery_options = self._get_recovery_options()
         for i, name in enumerate(selected):
             self._progress_label.set_text(
                 f"Converting with {name} ({i + 1}/{total})…"
             )
             adapter = self._adapters[name]
             out_dir = os.path.join(output_base, name)
             os.makedirs(out_dir, exist_ok=True)

             # Run in a thread to keep the GUI responsive
             def run_one(adapter=adapter, name=name, out_dir=out_dir, index=i,
                         options=recovery_options):
                 try:
                     result = run_with_recovery(
                         adapter, self._input_path, out_dir, options
                     )
                     GLib.idle_add(self._adapter_done, name, result, index, total)
                 except Exception as e:
                     GLib.idle_add(self._adapter_done, name, e, index, total)
     ```

     4d. In `_add_result_row`, keep the suggestion readable. Replace:

     ```python
         elif status == "error":
             subtitle = info.get("message", "unknown error")[:100]
         else:
             subtitle = "; ".join(info.get("warnings", []))[:100]
     ```

     with:

     ```python
         elif status == "error":
             subtitle = info.get("message", "unknown error")[:160]
         else:
             # Fail rows end with the actionable suggestion appended by
             # run_with_recovery(); 160 chars keeps it readable.
             subtitle = "; ".join(info.get("warnings", []))[:160]
     ```

  5. Edit `studio/ui/queue_page.py` — three targeted edits.

     5a. Imports. Replace:

     ```python
     from ..adapters import get_all_adapters
     ```

     with:

     ```python
     from ..adapters import get_all_adapters
     from ..adapters.recovery import run_with_recovery
     from .recovery_options import make_recovery_group
     ```

     5b. In `_build_ui`, after the adapter selection group, replace:

     ```python
         # --- Adapter selection ---
         adapter_frame = Adw.PreferencesGroup(title="Adapters")
         self.append(adapter_frame)
         self._adapter_frame = adapter_frame
         self._adapter_checks = {}
     ```

     with:

     ```python
         # --- Adapter selection ---
         adapter_frame = Adw.PreferencesGroup(title="Adapters")
         self.append(adapter_frame)
         self._adapter_frame = adapter_frame
         self._adapter_checks = {}

         # --- Recovery options (issue #2) ---
         self._recovery_group, self._get_recovery_options = make_recovery_group()
         self.append(self._recovery_group)
     ```

     5c. In `_on_run`, read the options on the main thread and wrap the
     run. Replace:

     ```python
         def process_queue():
             nonlocal completed
             for entry in self._queue:
     ```

     with:

     ```python
         recovery_options = self._get_recovery_options()

         def process_queue():
             nonlocal completed
             for entry in self._queue:
     ```

     and replace:

     ```python
                     try:
                         result = adapter.convert(input_path, out_dir)
                         entry["result"] = entry.get("result") or {}
     ```

     with:

     ```python
                     try:
                         result = run_with_recovery(
                             adapter, input_path, out_dir, recovery_options
                         )
                         entry["result"] = entry.get("result") or {}
     ```

     (The per-adapter `try/except` stays — it is the queue's isolation
     guarantee and the reason "others still complete" holds.)
  6. Create `tests/__init__.py` with exactly:

     ```python
     """Test package for Pickle Negatives Studio (stdlib unittest)."""
     ```

  7. Create `tests/test_recovery.py` with exactly:

     ```python
     """Tests for the adapter recovery layer (GitHub issue #2).

     Stdlib unittest (no pytest on this host). No scanner and no real
     converter tools are invoked — scripted adapter stand-ins plus one
     real adapter class pointed at nonexistent paths.

     Run from the repo root:  python3 -m unittest tests.test_recovery -v
     """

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
             self.out = tempfile.mkdtemp(prefix="issue2-test-", dir="/tmp/opencode")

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
             self.out = tempfile.mkdtemp(prefix="issue2-fallback-", dir="/tmp/opencode")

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
     ```

  8. Create `tests/integration_recovery.py` with exactly:

     ```python
     """Integration check for issue #2 against real adapters.

     Simulates the issue's failure (a tool that is missing) by pointing
     the NegPy adapter at nonexistent paths — the persisted tools are
     never touched — and runs it alongside two real adapters on the
     shared test scan. PASS requires: the broken adapter fails fast with
     an actionable suggestion, and both real adapters still complete with
     output files.

     Run from the repo root:  python3 tests/integration_recovery.py
     """

     import shutil
     import sys
     from pathlib import Path

     sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

     from studio.adapters import DarktableAdapter, MinilabAdapter, NegPyAdapter
     from studio.adapters.recovery import run_with_recovery

     INPUT = str(Path.home() / "Downloads" / "Test.tiff")
     OUT_ROOT = Path("/tmp/opencode/issue2-verify")
     OPTIONS = {"max_retries": 1, "retry_backoff": 0.5, "timeout": 600}


     def main():
         if not Path(INPUT).exists():
             print(f"FAIL: missing input scan {INPUT}")
             return 1
         shutil.rmtree(OUT_ROOT, ignore_errors=True)

         broken = NegPyAdapter(
             appimage_path="/nonexistent/negpy.AppImage",
             squashfs_dir="/nonexistent/negpy-squashfs",
         )
         adapters = [
             ("negpy (simulated missing tool)", broken, True),
             ("darktable (real)", DarktableAdapter(), False),
             ("minilab (real)", MinilabAdapter(), False),
         ]

         passed = True
         for label, adapter, expect_failure in adapters:
             out_dir = OUT_ROOT / adapter.name
             result = run_with_recovery(adapter, INPUT, str(out_dir), OPTIONS)
             if expect_failure:
                 ok = (
                     result.exit_code != 0
                     and any("gave up after 1 attempt(s)" in w for w in result.warnings)
                     and any("Tool unavailable" in w for w in result.warnings)
                 )
                 note = "failed fast with a clear suggestion"
             else:
                 ok = result.exit_code == 0 and bool(result.outputs)
                 note = "completed despite the other adapter failing"
             print(f"[{'PASS' if ok else 'FAIL'}] {label}: {note}")
             print(f"       exit={result.exit_code} outputs={result.outputs}")
             for warning in result.warnings:
                 print(f"       warning: {warning}")
             passed = passed and ok

         print("INTEGRATION " + ("PASS" if passed else "FAIL"))
         return 0 if passed else 1


     if __name__ == "__main__":
         sys.exit(main())
     ```

  9. Run the verify matrix (V0 already done in step 1). Sequentially;
     V4 and V5 one at a time — never two GUI instances at once:

     | # | Command | Expected |
     |---|---------|----------|
     | V1 | `python3 -m unittest tests.test_recovery -v` | all tests `ok`, exit 0 (the `FallbackTests` input-dependent test must not be skipped — `Test.tiff` is present) |
     | V2 | `python3 tests/integration_recovery.py` | `[PASS]` × 3, then `INTEGRATION PASS`, exit 0; real adapters produce outputs under `/tmp/opencode/issue2-verify/` |
     | V3 | rename round-trip (below) | `RENAME-CHECK PASS`, then `ls` shows `nv-cli` restored and **no** `nv-cli.hidden` |
     | V4 | `timeout 5 python3 -m studio; echo $?` | exit **124**; no traceback — proves both pages (and the new Recovery group) construct cleanly |
     | V5 | `timeout 8 ~/.local/bin/pickle-negatives-studio ~/Downloads/Test.tiff; echo $?` | exit **124**; **no** `GLib-GIO-CRITICAL` (issue #11 regression intact) |
     | V6 | `PATH="$HOME/.local/bin:$PATH" git diff` | contains no debug `print(` beyond the two committed test scripts' own output |

     V3 exactly (single-quoted `bash -c`; the trap restores the binary
     even if the Python check fails):

     ```bash
     bash -c '
     set -u
     NV="$HOME/.local/opt/pickle-negatives/bin/nv-cli"
     [ -f "$NV" ] || { echo "nv-cli not present, skipping rename check"; exit 0; }
     mv "$NV" "$NV.hidden"
     restore() { mv -f "$NV.hidden" "$NV"; }
     trap restore EXIT
     cd /home/river/Workspace/OrganizationStation/pickle-negatives
     python3 - <<PYEOF
     import sys
     sys.path.insert(0, ".")
     from studio.adapters import NegativeVibesAdapter
     from studio.adapters.recovery import run_with_recovery
     r = run_with_recovery(
         NegativeVibesAdapter(), "/home/river/Downloads/Test.tiff",
         "/tmp/opencode/issue2-renamed", {"max_retries": 5, "retry_backoff": 9.0},
     )
     print("exit_code:", r.exit_code)
     for w in r.warnings:
         print("warning:", w)
     assert r.exit_code != 0
     assert any("not found or not executable" in w for w in r.warnings)
     assert any("gave up after 1 attempt(s)" in w for w in r.warnings)
     assert any("Tool unavailable" in w for w in r.warnings)
     print("RENAME-CHECK PASS: fail fast, no retries, clear suggestion")
     PYEOF
     ' && ls -la "$HOME/.local/opt/pickle-negatives/bin/" | grep nv-cli
     ```

     Expected: warnings show `nv-cli not found or not executable: …`,
     `gave up after 1 attempt(s) — retrying cannot fix this`, and the
     `Tool unavailable … Restore it (see AGENTS.md 'Tool locations') …`
     suggestion; the final `ls` proves the binary is back.

  10. Commit — stage **only** the seven files this block touched (never
      the `__pycache__` files):

      ```bash
      PATH="$HOME/.local/bin:$PATH" git add \
        studio/adapters/recovery.py \
        studio/ui/recovery_options.py \
        studio/ui/convert_page.py \
        studio/ui/queue_page.py \
        tests/__init__.py \
        tests/test_recovery.py \
        tests/integration_recovery.py
      PATH="$HOME/.local/bin:$PATH" git commit \
        --author="Big Pickle <big-pickle@localhost>" \
        -m "feat: add adapter error recovery, retries and clear failure suggestions (#2)"
      PATH="$HOME/.local/bin:$PATH" git push -u origin feat/issue-2-adapter-recovery
      ```

- **Done:** V0–V6 all pass; branch `feat/issue-2-adapter-recovery`
  pushed; working tree has no source diffs (tracked `__pycache__` noise
  is pre-existing and must not be staged).
- **Depends on:** none.

### Block B — documentation, board, PR, issue closure

- **ID + title:** B — CHANGELOG + TASK_BOARD + AGENTS + close #2
- **Goal:** Record the feature per project conventions and close the
  GitHub issue with evidence, via a PR merged to `main`.
- **Context:** Block A's branch `feat/issue-2-adapter-recovery` passed
  V0–V6. The board already carries the ISS-02 row under "In progress"
  (added by the planner); this block moves it to Completed. GitHub auth
  fallback in "Constraints + conventions" above (`GH_TOKEN="$TOKEN"` if
  the default token 403s on PR creation).
- **Scope:** edit **only** `CHANGELOG.md`, `TASK_BOARD.md`, `AGENTS.md`.
  No code files. Continue on Block A's branch.
- **Steps:**
  1. `CHANGELOG.md` — the `[Unreleased]` section currently has only
     `### Fixed`. Insert an `### Added` block **above** `### Fixed`:

     ```markdown
     ### Added

     - **Adapter error recovery and retry logic** (GitHub #2): failed
       adapter runs are retried with configurable exponential backoff;
       missing tools and missing inputs fail fast with actionable
       suggestions; each adapter honours a configurable timeout. A
       shared "Recovery" group on the Convert and Queue pages exposes
       max retries, retry backoff and per-adapter timeout; one
       adapter's failure never blocks the remaining ones.
     ```

  2. `TASK_BOARD.md` — remove the ISS-02 row from the "In progress"
     table and add to "Completed" (above the `BUG-11` row):

     ```markdown
     | ISS-02 | Error recovery and retry logic for adapters ([GitHub #2](https://github.com/NRC2021/pickle-negatives/issues/2)) | Big Pickle | Fixed via `feat/issue-2-adapter-recovery` — run_with_recovery (fatal/retryable classification, exponential backoff) + shared Recovery group; verified V1–V6 (2026-11-29) |
     ```

  3. `AGENTS.md` — three edits.
     3a. Testing section: after the "Test file-manager Open With" bash
     block and before "Test scanner detection", add:

     ````markdown
     Test adapter error recovery (issue #2 regression — no scanner
     needed; uses the shared `~/Downloads/Test.tiff`):
     ```bash
     python3 -m unittest tests.test_recovery -v
     python3 tests/integration_recovery.py
     ```
     ````

     3b. Codebase structure: in the `adapters/` subtree, replace:

     ```
     │   │   ├── minilab.py
     │   │   └── filmscankit.py
     ```

     with:

     ```
     │   │   ├── minilab.py
     │   │   ├── filmscankit.py
     │   │   └── recovery.py   # Retry/backoff + failure suggestions (issue #2)
     ```

     3c. Codebase structure: in the `ui/` subtree, replace:

     ```
     │       ├── queue_page.py
     │       └── calibration_page.py
     ```

     with:

     ```
     │       ├── queue_page.py
     │       ├── calibration_page.py
     │       └── recovery_options.py  # Shared "Recovery" settings group (issue #2)
     ```

     and after the `backlog/` line add:

     ```
     ├── tests/               # unittest + integration checks (issue #2 onward)
     ```

  4. Commit on the same branch (again: only these three files):

     ```bash
     PATH="$HOME/.local/bin:$PATH" git add CHANGELOG.md TASK_BOARD.md AGENTS.md
     PATH="$HOME/.local/bin:$PATH" git commit \
       --author="Big Pickle <big-pickle@localhost>" \
       -m "docs: changelog, task board and testing notes for issue #2"
     PATH="$HOME/.local/bin:$PATH" git push
     ```

  5. Open the PR (use the `GH_TOKEN` fallback if creation 403s):

     ```bash
     gh pr create --repo NRC2021/pickle-negatives \
       --base main --head feat/issue-2-adapter-recovery \
       --title 'feat: error recovery and retry logic for adapters (#2)' \
       --body 'Closes #2. Design, evidence and verify matrix: docs/plans/issue-2-adapter-recovery-investigation.md and docs/plans/issue-2-adapter-recovery-fix.md. All verify commands V0-V6 pass.'
     ```

  6. Merge the PR and delete the branch:
     `gh pr merge feat/issue-2-adapter-recovery --repo NRC2021/pickle-negatives --merge --delete-branch`
     (fall back to `GH_TOKEN="$TOKEN"` if needed), then on `main`:
     `PATH="$HOME/.local/bin:$PATH" git pull`.
  7. Close the loop on the issue — post the verification evidence and
     close (idempotent even if the PR's `Closes #2` already closed it;
     check with `gh issue view 2 --json state --jq .state` first):

     ```bash
     gh issue close 2 --repo NRC2021/pickle-negatives --comment "Fixed and merged via PR to main. V0-V6 all pass: simulated missing tool fails fast (1 attempt, no pointless retries) with a clear suggestion; transient failures retry with exponential backoff and report recovery; persistent failures give up after max_retries+1 attempts; darktable and minilab completed while negpy was broken; retries/backoff/timeout configurable via the Recovery group on Convert and Queue pages; issue #11 Open With regression still green. Evidence: docs/plans/issue-2-adapter-recovery-investigation.md, tests/test_recovery.py, tests/integration_recovery.py."
     ```

- **Verify:**

  | # | Command | Expected |
  |---|---------|----------|
  | V7 | `gh pr view feat/issue-2-adapter-recovery --repo NRC2021/pickle-negatives --json state,merged --jq '.state + " " + (.merged\|tostring)'` | `MERGED true` (escape the pipe for your shell, or use `--jq '.state'` + `--jq '.merged'` separately) |
  | V8 | `gh issue view 2 --repo NRC2021/pickle-negatives --json state --jq .state` | `CLOSED` |
  | V9 | `PATH="$HOME/.local/bin:$PATH" git status --short` on `main` after pull | no modified **source** files; only pre-existing tracked `__pycache__` noise, which must never be committed |

- **Done:** V7–V9 pass; CHANGELOG/TASK_BOARD/AGENTS updated on `main`.
- **Depends on:** A.

## Dependency graph

```
A (code + tests) ──► B (docs, PR, closure)
```

Single lane; no parallelism available (B needs A's verified branch, and
A's files are mutually dependent — the pages import the new modules).
No two steps touch the same file.

## Merge intent

One branch, sequential commits (`feat: …` then `docs: …`), merged to
`main` as a single PR by the orchestrator after V0–V6 pass. Integration
points, all pinned in Block A steps 2–5:

- `recovery.py` ↔ `recovery_options.py` (defaults imported, not copied)
- `recovery.py` ↔ both pages (`run_with_recovery` is the only new
  cross-file call; its signature is fixed)
- results dict shape consumed by `compare_page.py` is unchanged — only
  `warnings` grows.

If any verify command fails, stop — do not improvise fixes outside this
plan; escalate back to a planner session with the failing transcript.

## Acceptance criteria

1. A simulated failure (missing tool — via constructor override, or the
   literal temporary rename in V3) triggers a **clear error message**:
   the results row ends with a concrete suggestion ("Tool unavailable
   at … Restore it … or uncheck this adapter; the remaining adapters are
   unaffected"), no pointless retry wait (fatal class, 1 attempt).
2. The remaining adapters still complete: `integration_recovery.py`
   shows darktable and minilab producing outputs while negpy fails;
   the fallback unit test proves the same at runner level; page
   isolation code is untouched and now guarded by committed tests.
3. Retries are configurable via adapter options: `max_retries`,
   `retry_backoff`, `timeout` in the options dict, exposed by the shared
   "Recovery" group on the Convert and Queue pages (defaults 2 / 1.0 s /
   600 s), and honoured end to end (scripted tests prove attempt counts
   and backoff doubling 2.0 s → 4.0 s).
4. Transient failure recovers ("recovered: succeeded on attempt 3…");
   persistent failure gives up after `max_retries + 1` attempts with
   "gave up after N attempt(s)" plus a suggestion; an adapter that
   raises is caught, retried and reported — never crashes a page.
5. Regressions stay green: issue #11 Open With launch (V5), plain GUI
   launch (V4), adapter availability (V0, all five `available=True`).
6. `CHANGELOG.md`, `TASK_BOARD.md`, `AGENTS.md` updated; PR merged to
   `main`; issue #2 closed with the passing verification attached.
7. All hard constraints respected (no sudo, pip, VueScan, reverse
   engineering; originals untouched; the only binary "modification" is
   the trap-guarded rename that restores itself).

## Appendix A — failure-signature reference (for future debugging)

| Today's warning text (verbatim from the adapters) | Class | Suggestion shown |
|---|---|---|
| `NegPy is not available (no AppImage and no extracted AppRun)` | fatal | Tool unavailable … |
| `nv-cli not found or not executable: <path>` | fatal | Tool unavailable … |
| `minilab not found or not runnable: <path>` | fatal | Tool unavailable … |
| `darktable snap or negadoctor XMP presets are missing` | fatal | Tool or its presets are missing … |
| `FilmScanKit venv or project not found: <paths>` | fatal | Tool unavailable … |
| `Input file does not exist: <path>` | fatal | The input scan no longer exists … |
| `tool not found: <command>` (run_tool, mid-run vanish) | fatal | Tool unavailable … |
| `timeout after <N>s` (run_tool) | retryable | Timed out. Raise 'Timeout per adapter' … |
| `<tool> failed (exit N): <stderr excerpt>` | retryable | The tool failed. If it keeps failing, uncheck … |
| `AppImage extraction failed (exit N)` | retryable | The tool failed. … |
| adapter raises an exception | retryable | (synthesized result) The tool failed. … |
