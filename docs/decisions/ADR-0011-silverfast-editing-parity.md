# ADR-0011: SilverFast editing parity: in-house editing engine

- Status: **ACCEPTED**. Approved by the owner on 2026-11-30;
  implementation is authorized.
- Date: 2026-11-30
- Deciders: River / Luz (owner), Dmax (agent)
- Amends: ADR-0003 and ADR-0005 (the "reuse, don't reimplement colour
  science" principle)
- Plan: [`docs/plans/silverfast-parity.md`](../plans/silverfast-parity.md)

## Context

The owner wants Densilume Studio to offer everything SilverFast's
editing tools offer. ADR-0006 settled which *hardware* capabilities can
be matched. ADR-0009 added the first in-house adjustments. The gap
analysis in the plan finds that most remaining SilverFast tools need
four foundations that do not exist yet:

1. a persisted, re-editable edit recipe;
2. a live preview of adjustments;
3. editing of already-scanned files;
4. higher-precision math, plus negative inversion under the app's own
   control.

The obstacle is a principle, not a technical limit. ADR-0003 and
ADR-0005 describe the app as "a workflow orchestrator, not an algorithm
reimplementation". SilverFast's central tool, negative conversion with
live control, and its whole tone and colour toolset are exactly the
algorithms that principle defers to external tools. None of those tools
offers interactive, per-frame, re-editable control.

## Decision

1. **Amend the reuse principle.** Densilume may implement its own
   editing engine: tone, colour, negative inversion, restoration and
   geometry. It uses published methods (cited in code docstrings) and
   no reverse engineering. The five converter adapters stay as
   selectable alternative engines in Convert and Compare.
2. **Non-destructive recipes.** Edits are stored as a versioned JSON
   recipe per source image, in a sidecar beside the capture (a new
   file; the original is untouched). Ops have a canonical order and a
   version number, so old recipes still render the same way.
3. **Numeric engine.**
   - Live proxies and 8-bit output run in-process with PIL.
   - 16/48-bit output and heavy filters run in a persistent
     filmscan-venv worker, which is a subprocess, never imported.
   - Per-channel 1-D ops are fused into float LUTs, so 8-bit capture
     data is not posterised by stacked integer steps.
   - The 8-bit capture limit (ADR-0006) is unchanged and stays
     labelled honestly.
4. **Naming.** Features get descriptive Densilume names. LaserSoft
   trademarks are never used in the UI or in code.
5. **Work proceeds by milestone** (M0 foundation first), one GitHub
   Issue per plan item (PAR-xx), each with the acceptance criteria
   listed in the plan.

## Open points at acceptance

The owner approved the decision as written. Later the same day
(2026-11-30) they **confirmed the plan's defaults** for the §6 open
points, listed below. The only thing still waiting on the owner is the
ArgyllCMS sign-off. It follows the licence audit in
[#110](https://github.com/NRC2021/densilume/issues/110), which keeps the
`needs-decision` label until then.

- **Store of record:** sidecar recipes (decision 2). The project
  database (PAR-70) indexes files and recipes; it does not replace the
  sidecars.
- **The filmscan venv stays optional.** Every venv path keeps an
  in-process PIL fallback, as today. Whether a distributed build bundles
  the venv is deferred to packaging (PAR-06).
- **Film-look position:** as proposed in plan §3.1 (after neutral/WB,
  before levels). PAR-01 pins it with golden tests.
- **ArgyllCMS:** the licence audit is the first task of PAR-62. IT8 work
  does not start until it passes.
- **Milestone order:** as suggested in plan §5. Items with no
  dependencies may run in parallel at any time.

## Consequences

**Positive:**
- live, re-editable editing;
- archives can be re-optimised later;
- one engine serves capture-time and post-capture editing;
- a clear, issue-sized path to parity.

**Negative:**
- Densilume owns colour-science code and its correctness (golden
  render tests are required);
- the code base grows substantially;
- the preview window must be refactored (its adjustment panel is
  extracted).

**Unchanged:**
- every hard constraint in `AGENTS.md`;
- the honesty rules of ADR-0006 and ADR-0009;
- the adapter manifest requirement of ADR-0005.
