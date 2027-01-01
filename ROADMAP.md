# Lumenosity Master Roadmap

**Co-owners:** River and Luz (two people)  
**Maintained by:** the co-owners  
**Current state (2026-11-29):** Implementation is authorized (ADR-0005)
and shipped as **Lumenosity** (called Densilume Studio until 2026-12) —
GTK4/libadwaita, five converter adapters, SANE `epkowa` acquisition: the
"reuse existing software" principle of ADR-0003 in practice. Release
1.0.1 (2026-11-29) is live-verified on the real V550 and covers parts of
Phases 2 and 6
(status notes below). Phase 5 remains future work; parked follow-ups
live in `backlog/implementation_backlog.md`.

## Phase 1 — Research and Architecture

Activities: establish repository, architecture documentation, VueScan/SilverFast
feature research, parity matrix, SANE investigation, Epson V550 investigation,
development standards, inversion/restoration/color/QA requirement research,
co-owner review.

**Exit requirement:** Approved technical architecture (ADR-0002) plus completed
Phase 1 research deliverables and detailed implementation backlog.

## Phase 2 — Scanner Acquisition

Scanner discovery, Epson V550 connection, preview scans, full-resolution scans,
high-bit-depth preservation, RAW acquisition where supported, multi-pass and
batch acquisition.

**Status (release 1.0.1, 2026-11-29):** progressed and live-verified on the
real V550 — scanner discovery/connection, preview scans (native
`--preview=yes` with real-DPI readback), full-resolution scans, and
multi-pass + batch acquisition (sequential per-frame scanning with
auto-align and merge). High-bit-depth preservation is a **verified
limitation, not a completed item**: capture is 8-bit (ADR-0006; the owner
declined the 16-bit re-test) and 16/48/64-bit outputs are upconversions.
RAW acquisition is not covered.

**Exit requirement:** Reliable physical scanning.

## Phase 3 — Film Processing

Color-negative inversion, B&W inversion, positive-film processing, film profile
system with versioned community profiles, color and density adjustments, grain
preservation.

**Exit requirement:** Usable professional film workflow.

## Phase 4 — Color Science

ICC integration, IT8 calibration, color management, density analysis, color
consistency testing.

**Exit requirement:** Validated color workflow.

## Phase 5 — Restoration

Infrared restoration, traditional dust removal, AI-only dust detection, scratch
restoration, grain preservation, manual correction tools.

**Status (2026-11-29):** not started — nothing in Phase 5 is covered.
Infrared restoration is unreachable on this driver path (the epkowa
option list exposes no IR channel, probed 2026-11-29 — ADR-0006).
Traditional dust removal, AI-only detection, scratch restoration,
grain preservation and manual correction tools all remain future work.
(Software dust handling via the Negative Vibes / FilmScanKit converter
adapters exists, but it is adapter capability, not this phase's
restoration pipeline.)

**Exit requirement:** Validated restoration pipeline.

## Phase 6 — Professional Desktop Application

Complete GTK4 interface, batch processing, archival tools, export management,
workflow presets.

**Status (release 1.0.1, 2026-11-29):** progressed. The complete GTK4
interface, batch processing (Queue pane), archival tools and export
management are in place and live-verified; release 1.0.1 adds the
preview window with selectable auto-detected frames and batch
per-frame files (one file per selected frame, optional multi-pass
merge and depth conversion). Workflow presets are not yet covered.

**Exit requirement:** Integrated professional application.

## Phase 7 — Professional Validation

Comparison against VueScan and SilverFast, reference negatives, multiple film
stocks, multiple scanners, performance testing, gap resolution.

**Exit requirement:** Public professional beta.

## Dependency chain

```
Phase 1 (research + approved architecture)
    ├── Phase 2 (acquisition) ──┐
    ├── Phase 3 (film) ─────────┤
    ├── Phase 4 (color) ────────┼──→ Phase 6 (integrated app) → Phase 7
    └── Phase 5 (restoration) ──┘
```

Phases 2–5 may be prepared in parallel only after interface specs are approved;
physical integration testing requires Phase 2 hardware readiness.

## Longer-term innovations (post-Phase 7 backlog)

Automated roll detection, AI film stock recognition, advanced grain analysis,
film density measurement, frame-by-frame color matching, exposure
recommendations, scanner calibration history, automated archive creation,
custom restoration models, camera-scanning workflow, network scanner support,
plugin architecture, reproducible pipelines.

## Platform plan

1. Ubuntu Linux (initial).
2. Other Linux distributions.
3. Windows and macOS — portable core and isolated OS-specific adapters.
