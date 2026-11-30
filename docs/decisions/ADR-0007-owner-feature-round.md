# ADR-0007 — Owner Feature Round: Output Depth, Preview/Frame Scanning, Multi-Pass Merge

**Status:** APPROVED — owner-directed (River / Luz), recorded by Boss Pickle — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** River / Luz (owner), Boss Pickle (recorder)  
**Related:** ADR-0005 (implementation authorization), ADR-0006 (scope and parity limits)

## Context

The owner reviewed the studio on 2026-11-29 and asked for: 16/48/64-bit
output, a preview window to select each exposure, multi-exposure scanning
into separate files, and Digital ICE / scratch removal. Two requests touch
ADR-0006's verified limits; live option probing on the same day refined
what is actually buildable:

- `epkowa` exposes `--brightness -100..100`, `--preview yes|no`, and
  `--depth 8|16`. The 16-bit option is listed but its transfer failed
  repeatably earlier today (BLK-002).
- No infrared/ICE option exists anywhere in the epkowa option list —
  hardware Digital ICE remains unreachable on this path.
- The owner clarified the SilverFast pain: its multi-exposure output is a
  2-layer TIFF that "doesn't line up most the time"; the wanted feature is
  automatic alignment and a proper merged result.

## Decision

Five issues (#32–#36) are authorized, per
`docs/plans/owner-feature-round-2026-11.md`:

1. **Output depth (#32):** capture stays 8-bit (verified limit); output
   files may be 8-bit copy, 16-bit grayscale, 48-bit RGB, or 64-bit RGBA
   via upconversion. The UI states the capture limit plainly. ADR-0006's
   honesty rule continues to govern.
2. **Acquisition core (#33):** native preview scan, per-frame area scans
   with brightness control, sequential multi-frame/multi-pass orchestration.
3. **Align & merge (#34):** multi-pass scans are auto-registered
   (cv2 ECC via the filmscan venv; pure-PIL translation fallback) and
   merged into ONE aligned TIFF per frame — the fix for the misaligned
   SilverFast 2-layer output.
4. **Preview dialog (#35):** preview window with auto-detected,
   individually selectable frames; each selected frame scans to its own
   file, optionally multi-pass with merge and depth conversion.
5. **Live verification + release 1.0.1 (#36):** one careful 16-bit re-test
   (owner power-cycles first; one attempt, outcome recorded either way),
   live verification of every feature, a bug-fix round, then release
   1.0.1.

**Digital ICE:** the probe found no IR option; per the owner's
instruction ("if it does not work skip it and we can work on a future
feature for later"), it is skipped this round and parked in the backlog
with the probe result recorded. ADR-0006's ICE row stands.

**ADR-0006 amendment (single row):** "Multi-exposure/HDR — Not available"
is superseded by "available in software-emulated form": multi-pass capture
with brightness-shifted passes, auto-aligned and merged in software.
True analog exposure control is not claimed — brightness shifts the
captured data, and the merge report records whether passes differ.

## Consequences

Positive: the three highest-value owner asks (depth, per-frame files,
aligned merges) are deliverable on the existing hardware path; the
SilverFast misalignment pain is directly addressed. Negative: users
expecting true 16-bit capture or hardware ICE must still be told the
honest limits, which the UI and manifests keep doing.
