# Investigation: Issue #2 — adapter error recovery and retry logic

**Issue:** https://github.com/NRC2021/pickle-negatives/issues/2
**Date:** 2026-11-29 · **Investigator:** Big Pickle (planner session)
**Status:** COMPLETE — current failure behavior mapped by code audit + probes; recovery design validated against real warning strings
**Handoff:** [`issue-2-adapter-recovery-fix.md`](issue-2-adapter-recovery-fix.md)

---

## Goal

Establish exactly how adapter failures (timeout, missing tool, partial
output) surface in the GUI today, decide what "recovery" must add, and
validate every failure-classification signature empirically before
writing the implementation plan.

## Method

Code audit first (all five adapters, both consuming pages, the Compare
pane contract), then the cheapest possible empirical probes: simulated
failures produced via adapter **constructor overrides** — no real tool
is ever moved, renamed or run to produce failure evidence.

## Steps and results

| # | Step | Result |
|---|------|--------|
| 1 | Read the issue | Failure today = an error row, no recovery. Wanted: retries w/ backoff, per-adapter timeout config, error messages that suggest fixes, others still complete |
| 2 | Audit all five adapters (`negpy.py`, `darktable.py`, `negative_vibes.py`, `minilab.py`, `filmscankit.py`) | Every adapter: checks input exists, checks `is_available()`, runs the tool with `int(options.get("timeout", 600))`, and **always returns a `ConversionResult`** (exit code + warnings; partial outputs recorded via snapshot diff). Timeout support already exists per adapter |
| 3 | Grep call sites: `adapter.convert(` | Exactly two: `convert_page.py:222` and `queue_page.py:241`. **Neither passes `options`** — timeout/retry config is dead code from the GUI's perspective |
| 4 | Audit isolation | Convert page: one thread per adapter (`convert_page.py:220-228`). Queue page: single worker thread with per-adapter `try/except` (`queue_page.py:240-254`). "Others still complete" is already structurally true — but has **no committed test** keeping it true |
| 5 | Audit error presentation | Fail rows: `"; ".join(warnings)` truncated to **100 chars** (`convert_page.py:281-283`). Warnings are raw tool stderr excerpts (≤500 chars). Nothing suggests a fix |
| 6 | Probe: simulated missing tool — `NegPyAdapter(appimage_path="/nonexistent.AppImage", squashfs_dir="/nonexistent-squashfs").convert(Test.tiff, out)` | `is_available: False`, `exit_code: -1`, single warning `"NegPy is not available (no AppImage and no extracted AppRun)"`, 0 outputs, 0.0 s. Confirms the issue's premise: bare message, no retry, no suggestion |
| 7 | Probe: timeout signature — `run_tool(["sleep", "5"], timeout=1)` | `exit -1`, stderr `"timeout after 1s"` — a **distinct, greppable signature** for the retryable class |
| 8 | Probe: vanished-binary signature — `run_tool(["/nonexistent-tool-bin"], timeout=5)` | `exit -1`, stderr `"tool not found: /nonexistent-tool-bin"` — greppable signature for the fatal class (covers the issue's "temporarily renaming a tool binary" mid-run) |
| 9 | Audit Compare pane contract (`compare_page.py:66-95`) | Reads the results dict defensively via `.get()`; requires only `status`/`outputs`/`stats`. Adding warnings-based retry info cannot break it |
| 10 | Check test runner | No `pytest` binary and no importable module on this host → tests must use stdlib `unittest` (matches issue #1's fallback note) |
| 11 | Check shared test input | `~/Downloads/Test.tiff` exists (648,432 bytes, 368x584 8-bit TIFF, ENV-04). Used by the integration check; no scanner needed |

## Findings

- **F1 — No retry anywhere.** Every adapter run is a single attempt. A
  transient failure (timeout, tool crash) is final.
- **F2 — Timeout config is implemented but unreachable.** All five
  adapters honour `options["timeout"]`, but neither call site passes
  `options`. The issue's "timeout configuration per adapter" is a wiring
  problem, not a missing feature.
- **F3 — Messages describe, never advise.** Failure warnings are raw
  stderr excerpts; availability failures name a path but suggest
  nothing; the UI truncates at 100 chars. The "clear error message"
  criterion is unmet.
- **F4 — Isolation is real but untested.** Threads / per-adapter
  try-except already keep one failure from blocking the rest. The
  acceptance criterion needs a **committed regression test**, not new
  isolation code.
- **F5 — `base.py` is frozen.** The retry loop must live outside it.
  `ConversionResult` has no attempts/suggestion fields and must not
  gain any — attempt accounting and suggestions ride in the existing
  `warnings` list, which every consumer (manifest, Compare, Queue)
  already handles.
- **F6 — Failure classes are separable by warning text.** Probes 6–8
  confirm today's warning strings contain greppable, distinct
  signatures: `"not available"` / `"not found"` / `"not executable"` /
  `"not runnable"` / `"missing"` / `"does not exist"` (fatal — retrying
  cannot help) vs `"timeout after"` / nonzero-exit stderr excerpts
  (retryable). All five adapters' availability checks emit exactly
  these phrases (verified against the code of each).

## Already working (build on, don't replace)

- `ConversionResult` is always returned, even on failure — partial
  outputs and manifests are recorded today.
- Per-adapter timeout plumbing inside every adapter.
- Page-level isolation (threads / try-except).
- The Compare pane's defensive `.get()` contract.

## Fix direction (validated)

A wrapper — `run_with_recovery(adapter, input_path, output_dir, options)`
in a new `studio/adapters/recovery.py` — that the two pages call instead
of `adapter.convert()`:

1. **Classify** each failure via F6 signatures: fatal → return
   immediately with a suggestion (fast, clear — the renamed-binary
   acceptance case must not sit through pointless retries); retryable →
   retry with exponential backoff (`max_retries`, `retry_backoff` from
   `options`).
2. **Suggest** — a small table maps each failure class to a concrete
   action (restore the tool / raise the timeout / uncheck the adapter),
  appended as the final warning so existing consumers need no changes.
3. **Surface config** — a shared "Recovery" group (max retries, backoff,
   per-adapter timeout) on the Convert and Queue pages feeds the options
   dict, making retries "configurable via adapter options" per the
   acceptance criteria.
4. **Prove it** — stdlib `unittest` suite (scripted adapters, no real
   tools) + an integration script that runs a broken adapter beside two
   real ones on the shared test scan + one literal rename-round-trip
   check with a guaranteed-restore trap.

No frozen file changes; no schema changes; no new threads or GUI
architecture — one new module, one shared widget factory, two pages
wired, tests committed. See the implementation plan for exact code.
