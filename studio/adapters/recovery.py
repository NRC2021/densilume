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
