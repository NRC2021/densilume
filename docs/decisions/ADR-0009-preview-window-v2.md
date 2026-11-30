# ADR-0009: Preview window v2 + pro adjustment round

- Status: Accepted
- Date: 2026-11-29
- Deciders: River / Luz (owner), Boss Pickle (agent)
- Supersedes: the inline-preview decision in ADR-0008 (partially)

## Context

The owner live-tested the ADR-0008 preview overhaul and reported
(showing a screenshot):

1. The inline preview is "free-floating" — it draws over the Output
   row and Preview button and cannot be moved around. Root cause
   found: `PreviewCanvas` clamps fit-zoom at `MIN_ZOOM = 0.2`, so the
   tall (1072×3815 px) TPU preview renders larger than its container
   and spills over sibling widgets; panning required Ctrl/middle-drag.
2. Per-exposure settings exist but are hidden until a row is clicked —
   undiscoverable ("I can't adjust each settings individually").
3. Auto-detection returned two whole STRIPS (26×242 mm) plus a
   0.0×2.2 mm sliver — "one of them's not even there, the other one's
   like four pictures scanned as one photo". The owner wants
   INDIVIDUAL PHOTOS.
4. Wants an 800 dpi preview "so I can actually pinpoint" exposures.
5. Wants the app to compete with pro suites ("mac daddy of scanner
   software", "professional but fun"): color picker, histogram/levels,
   sharpening/grain, software dust & scratch removal, film stock
   profiles, and a UI polish pass. AI-assisted healing was floated
   ("maybe SRDx but AI") — honest labeling rules apply.

## Decisions

1. **Separate preview window.** The owner explicitly chose a separate
   window, "kinda like SilverFast but more user friendly", replacing
   ADR-0008's inline embed. The Scan page keeps its settings and a
   Preview button / Ctrl+P that opens the window. This amends
   ADR-0008; the inline embed is removed.
2. **Detection v2** finds individual photos (two-level strip/photo
   segmentation, mm-aware gaps, sliver rejection, blank-strip
   exclusion) and exposes a sensitivity control (unparks OFR-002).
3. **800 dpi "ultra" preview quality** is added as a normal scan at
   `--resolution 800` (never `--preview` mode — that path lies about
   DPI, ADR-0008 probe).
4. **Pro features in this round:** histogram + levels, film stock
   profiles, sharpening + grain reduction, Smart Heal (software dust
   & scratch), color picker pipette (white balance from a clicked
   point). All land as pure modules (`studio/adjust.py`,
   `studio/filmprofiles.py`) plus preview-window UI.
5. **Honesty boundaries (non-negotiable):**
   - "Smart Heal" is software-only (morphological defect detection +
     median repair). There is NO infrared channel on the V550
     (ADR-0006). No "Digital ICE" claims. If the algorithm is not ML,
     no "AI" claims either.
   - Film profiles are "inspired by stock characteristics — not
     manufacturer data".
   - Originals are never modified; adjustments produce new files.
   - Capture stays 8-bit (ADR-0006 final); 16/48/64-bit outputs
     remain upconversions.
6. **UI polish pass** ("professional but fun") follows the preview
   window: shared CSS, consistent icons, toasts, empty states. No
   behavior changes.
7. Rename (#44) and multi-scanner (#47) remain parked as recorded.

## Consequences

- Issues #52–#56 carry the work; plan:
  `docs/plans/preview-window-v2-and-adjustments.md`.
- `preview_canvas.py` and `scan_page.py` are reworked; the exposure
  settings dict grows levels/profile/sharpen/grain/heal/wb keys.
- The epkowa option-order invariant (PR #51) and `--preview=yes`
  form (PR #41) must survive every acquisition change.
