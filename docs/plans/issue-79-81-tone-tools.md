# Tone tools close-out: Auto tone, neutral points, densitometer (issues #79–#81)

- **Status:** plan, approved 2026-12-07. Execution status lives in
  `TASK_BOARD.md`, not here.
- **Date:** 2026-12-07
- **Baseline:** `origin/main` @ `816bfae` (after PRs #152, #157, #160,
  #167, #171).
- **Scope:** the three remaining M1 tone/colour issues —
  [#79](https://github.com/NRC2021/densilume/issues/79) (Auto tone),
  [#80](https://github.com/NRC2021/densilume/issues/80)
  (multiple neutral points) and
  [#81](https://github.com/NRC2021/densilume/issues/81) (densitometer).
  The PAR-xx codes for these items are kept only in the table in
  `docs/plans/silverfast-parity.md`; everything here names the issues.
- **Author:** MiMo Pro (`opencode-go/mimo-v2.6-pro`) for River.
- **Supersedes nothing.** It executes `docs/plans/silverfast-parity.md`
  §4 under ADR-0011, and builds on the open work of the round.

## 0. Why this is a close-out plan

All three features are already built; the work left is finishing,
fixing and integrating them. Building them again would collide with the
open pull requests and waste the review already done.

| Issue | State on 2026-12-07 | Left to do |
|---|---|---|
| #79 Auto tone | PR #160 merged, then reverted by PR #167 so the earlier tone/colour PRs could land first (River, 2026-12-06: "unmerge 160"). The implementation is intact on `feat/issue-79-auto-tone` (`b0379e2`). Luz's probe notes (five findings) are on the issue. | Re-apply it on the new `main` and fix the probe findings. Part A + Part D. |
| #80 Neutral points | PR #163 open, mergeable, probed (three fixes landed on the branch). Awaiting review (assigned to Luz). | One merge-order fix with #165/#170, and canvas-ownership glue with #164. Part B. |
| #81 Densitometer | PR #164 open, mergeable, probed ("no new bugs at `5248b27`"), reviewed by Luz — every review item fixed on the branch or moved to #165. | Shift handling once #163 lands, plus two scope decisions for River. Part C. |

An agent cannot merge #163 or #164: `GOVERNANCE.md` §1 reserves merges
for a co-owner. The plan therefore covers everything that can be done
around those reviews, and marks what waits for a merge or a decision.

## 1. Part A — fix Auto tone's probe findings (do now)

Branch `rc79-dsl` from `origin/main`, in its own worktree (the
`<initials><issue>-dsl` naming and one worktree per issue from
`AGENTS.md` → Issues, branches and PRs), starting with
`git revert 200d3c2` (the revert of PR #167's revert), so the branch
*is* Auto tone restored, plus the fixes below. Commit subjects use the
`<what it does> (rc79-dsl)` form; one commit per fix, each with its own
test. The branch is pushed but gets **no pull request until the earlier
M1 PRs have landed** (River on #79: "This branch comes back as a new
PR after the M1 PRs land").

### A1. A flat channel is left alone (probe finding 1)

`studio/auto.py`'s `clip_points` docstring promises that a flat or
two-level channel "is left alone: `(0, 255)`", but in practice only
flats at 0 or 255 are: a flat 90 returns `(89, 91)`, a two-level
window that would posterise the full-resolution scan. A 1 × 1 pixel
`(10, 200, 30)` even gets three overrides that render it as grey 128.

- `clip_points` returns `(0, 255)` for a channel holding fewer than
  two distinct levels.
- `auto_tone` gives a flat channel gamma 1.0 as well — the channel is
  left alone end to end. Such channels are excluded from the shared
  midtone solve and from grey-world's per-channel solves.
- When every channel is flat (a single-colour image) there is nothing
  to measure: `auto_tone` raises `ValueError`, and the panel reports
  `Auto tone could not measure this image: …` and changes nothing.
- The existing test `test_clip_points_flat_or_two_level_channel_is_left_alone`
  asserts `(127, 129)` for a flat 128, contradicting its own name; it
  is corrected to `(0, 255)`.

### A2. Measure at full resolution (probe finding 2)

Auto measures a 1200 px copy (`AUTO_MEASURE_EDGE`), so downscaling
averages grain away: on a grainy 2208 × 3504 image the full-resolution
render clipped 0.73–0.93 % per end per channel against the ~0.1 % the
tooltip promises. Measuring at full resolution gives ~0.1 % in both
the live preview and the saved file.

- The panel stops passing `max_edge` (`measurement_image`'s `max_edge`
  parameter stays; it is public API for later estimators).
- A regression test proves the panel's result equals the
  full-resolution measurement and differs from a 1200 px one on a
  grainy image, and that the rendered full-resolution clip stays
  within ±0.05 %.

### A3. Measure off the GTK thread (probe finding 5)

Auto ran on the GTK thread and paused it for 0.7–0.8 s when Smart Heal
preceded Levels; at full resolution that would be several seconds.

- New GTK-free `studio/ui/auto_runner.py`: `AutoToneRunner`, modelled
  on `studio/ui/live_preview.py`'s `LivePreviewController` — injectable
  `start_worker` / `post_to_main` seams, a generation counter, stale
  results dropped. No debounce: a click starts one run.
- `AdjustmentPanel.apply_auto_tone()` starts a run on a recipe
  snapshot; the button greys out and the row reads `Measuring this
  image…`; the result arrives on the main thread and is written into
  Levels and Curves as exactly one `changed` (one undo step).
- A run is dropped when the settings change while it measures (any
  tool edit, a new source image or a file switch bumps the token):
  the row says so and the user clicks `Auto` again. The style and cast
  dropdowns do not cancel a run — they promise "the next Auto click",
  and the click already happened.
- If the measured result is entirely identity (for example a pure
  black-and-white image), nothing is written and the row says `Auto
  tone found nothing to change in this image`; existing settings are
  left exactly as they are, so Auto never clears levels or a hand-made
  curve by accident.

### A4. Documentation corrections (probe findings 3–4)

- The manual says the mid gamma is "held between 0.5 and 2.0", but
  grey-world's per-channel gammas (0.1–10, where the cast removal
  happens) can exceed that — 2.01 on `Test.tiff`. The wording is
  corrected to state which estimate is clamped to which range.
- New UI strings from A3 are quoted into `docs/USER_MANUAL.md`
  (`ManualStringsTests` checks them).
- Probe finding 4 (nudging the exposure box drops per-channel
  overrides) is the #158 family and is not fixed here.

**Known residual, flagged for the co-owners:** a *noisy* flat crop
(values 88–92 from grain) is not "flat" by the one-level rule and
still gets a narrow window. A minimum-span guard (for example leaving
a channel alone when `white - black < 8`) would close it, but the
threshold is a product decision; nothing is invented here.

## 2. Part B — close out PR #163 (issue #80)

### B1. Merge-order fix with #165/#170

PR #170 adds `recipe_edit.transfer_ops`, which filters whole ops but
not the `neutral.points` parameter PR #163 adds. Without the fix,
Queue's `Settings File…` and presets still copy one photo's
neutral-point markers onto another — the same hole #165 describes for
strokes, one level down.

- In `transfer_ops`, pass incoming ops through the `_transferable`
  filter (`NON_TRANSFERABLE_PARAMS`), and on a whole replace keep the
  target's own `neutral.points`.
- Add tests next to `TransferOpsTests` in `tests/test_recipe_edit.py`.
- The two branches merge cleanly today, so nothing warns when this is
  missing: **whichever of #163 and #170 merges second must carry this
  commit.** It is written when that merge order is known.

### B2. Canvas ownership glue with #164 (after both merge)

With the densitometer's `Pick` on, an armed pipette never receives its
click. The pipette claims the canvas through `_common.claim_canvas` /
`release_canvas` (as the Retouch brush does), and a plain `Pick` click
falls through to the previous `on_pick` handler instead of consuming
it. Shift is taken from the click's event state
(`gesture.get_current_event_state()`), not from the keyboard, and
`densitometer_view._modifier_state` goes away.

### B3. Route, do not fix

- Pipette sampling runs on the GTK thread and took 7.0 s on a
  3600 × 5400 file with Smart Heal on. Off-thread sampling (A3's
  runner) or sampling on the preview-size grid is a code-lead
  decision (Luz).
- Whether neutral points should follow a moved or resized exposure
  box (they keep their fractions, so they land on different content
  and the gains are not re-sampled) is a product decision (River).

## 3. Part C — close out PR #164 (issue #81)

- **Preview window:** the issue names `studio/ui/preview_window.py`,
  but the PR wires only the Edit pane — pins have nowhere to live in
  an exposure dict until #158 gives the scan path the full recipe.
  Recommendation: give the Preview window's cursor readout the same
  units now (reusing `measure.format_reading`), and wire pins after
  #158. Decision: River.
- **Persistence:** `Units` and `Sample` live for the session only.
  Recommendation: persist them in `settings.DEFAULTS` (two keys, plus
  `tests/test_settings.py`). Decision: River.
- Everything Luz raised in review is fixed on the branch or tracked in
  #165; B2 covers what waits for #163.

## 4. Part D — integration and the re-apply PR (after the M1 PRs land)

When #153, #154, #155, #161, #162, #163, #164, #166 and #170 are on
`main`:

1. Rebase `feat/issue-79-auto-tone-reapply` onto the new `main` and
   resolve the expected conflicts — PR #167 names the four files the
   other M1 PRs also touch: `CHANGELOG.md`, `docs/USER_MANUAL.md`,
   `studio/ui/adjust_panel.py` and `studio/ui/tools/_common.py`.
2. Integration checks that only show once everything is together:
   - #166's `tests/test_expert_mode.py` walks `studio.ops.REGISTRY`
     and requires every op to have a panel tool or sit in the reviewed
     no-panel-tool list. The `densitometer` op (PR #164) is registered
     without a tool, so it must be listed there with its reason
     (measurement-only).
   - Beginner/Expert (#166) and the `Auto tone` rows: the `Auto`
     button is an essential control; `Auto style` and `Auto cast
     removal` are secondary rows. Which rows Beginner mode shows
     follows River's #87 decision; nothing is guessed.
   - Re-run every manual-strings test across the merged docs.
3. Open the pull request against `main` from the template
   (`gh pr create --body-file`, comments deleted): title `#79
   Automatic tone and colour-cast removal — Auto button with presets
   (rc79-dsl)`, `# Type: feature`, `Closes #79`, exactly one
   `type: feature` label. It is assigned to and requests review from
   Luz (the PR author is `NRC2021`, so the reviewer is the other
   co-owner per `AGENTS.md`), and it ends with a "Not verified" note
   for whatever only River's hands-on QA pass can confirm (Auto on a
   real scan in the running app, on real film). Commits are authored by
   the human co-owner with the `Model: opencode-go/mimo-v2.6-pro`
   trailer. Whoever merges sets the squash subject to the PR title
   without the leading `#79 `. **No agent merges it** — recorded
   co-owner approval is required (`GOVERNANCE.md` §1).

## 5. Verification

```bash
# unit tests (the three issues' suites first)
python3 -m unittest tests.test_auto tests.test_neutral_points \
    tests.test_measure tests.test_densitometer_view -v

# full suite, lint, smoke — the issue's "done when"
xvfb-run -a python3 -m unittest discover -s tests
scripts/lint.sh
timeout 5 python3 -m studio        # exit 124, no GLib-GIO-CRITICAL

# the venv run (the 3 old test_curves failures are gone since #157)
/home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
```

Acceptance criteria per issue stay as written on GitHub:

- **#79:** residual cast under 2 levels on a synthetic cast image; the
  clip % honoured within ±0.05 %; the result shows up in the Levels
  and Curves controls.
- **#80:** every picked point neutral within 1 level after render; the
  single-point result equals `adjust.white_balance_gains`; the v1
  golden unchanged.
- **#81:** values match hand-computed fixtures (LAB of known sRGB
  patches within 0.5 ΔE, D50 stated); pinned points survive a save and
  reload.

Originals are never modified (tests compare the bytes), labels stay
honest (no LaserSoft trademarks, no "AI"), app-process code stays
stdlib + PIL + PyGObject, pure modules raise `ValueError`, and tests
never touch the scanner.
