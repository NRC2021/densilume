# ADR-0008 — Preview UX Overhaul: Embedded, Backlit, Zoomable, Manually-Boxed Exposures

**Status:** APPROVED — owner-directed (River / Luz), recorded by Boss Pickle — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** River / Luz (owner), Boss Pickle (recorder)  
**Related:** ADR-0006 (scope limits), ADR-0007 (owner feature round)

## Context

The owner live-tested the 1.0.1 preview flow and reported: the preview image
isn't clear enough, individual negatives can't be selected, the preview opens
in a separate window (they want it inline on the Scan page), and they want to
zoom into each exposure and tweak settings per exposure — and to draw boxes
around exposures by hand. They also noted the preview doesn't honor
Transparency mode.

Live analysis found the root cause of the selection failures: `preview_scan`
v1 trusts the TIFF dpi tag, but epkowa's preview mode delivers ~200×320 dpi
(its hidden x/y defaults) while the tag claims 400×400 — every px→mm frame
box was mapped ~2× off horizontally, so drawn/detected boxes landed on the
wrong physical area. Reflective flatbed previews of film also look muddy
compared to backlit (Transparency Unit) previews.

## Decision

Four issues (#44–#47) are authorized, per
`~/.opencode/plan/preview-ux-overhaul.md`:

1. **Rename (#44):** the application name becomes something film-related
   (Big Pickle is no longer the maker). **Issue only** — the owner picks the
   name; no rename commits until then. Absorbs the parked NAME-02 check.
2. **Preview acquisition v2 (#45):** honor the Transparency Unit source
   (backlit film previews), explicit resolution control, **per-axis effective
   DPI computed from geometry — the TIFF tag is never trusted**, and
   per-exposure contrast alongside brightness.
3. **Embedded preview canvas (#46):** the separate preview window is
   removed; the preview appears inline on the Scan page. Manual exposure
   boxes are a first-class tool (drag-to-draw, move, corner-resize, delete);
   auto-detection is demoted to a helper. Zoom (wheel/buttons/double-click),
   pan, and a per-exposure settings panel (brightness, contrast, optional
   multi-pass) let the owner tune each exposure individually. Each selected
   exposure scans to its own file.
4. **Multi-scanner parallel support (#47):** owner's future idea — use
   multiple scanners simultaneously. **Parked**, sketch only, no
   implementation without a further authorization.

## Consequences

Positive: the owner's core pain (muddy preview, mis-mapped boxes, per-image
tweaking) is addressed at the root; manual boxes make the workflow usable
even when auto-detection can't resolve inter-frame gaps. Negative: the
separate-window flow disappears (anyone preferring it loses it); the canvas
widget is the most substantial UI work since the original shell and needs
live verification on real film.
