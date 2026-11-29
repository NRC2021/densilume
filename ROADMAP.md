# PickleScan Master Roadmap

**Owner:** River / Luz  
**Maintained by:** Boss Pickle (agent)  
**Current state:** Phase 1 research complete. ADR-0003 is approved: existing
software is to be reused and the greenfield build is parked. Phases 2–7 and
ADR-0002 are parked indefinitely; no implementation is authorized.

## Phase 1 — Research and Architecture

Activities: establish repository, architecture documentation, VueScan/SilverFast
feature research, parity matrix, SANE investigation, Epson V550 investigation,
development standards, inversion/restoration/color/QA requirement research,
Boss Pickle review.

**Exit requirement:** Approved technical architecture (ADR-0002) plus completed
Phase 1 research deliverables and detailed implementation backlog.

## Phase 2 — Scanner Acquisition

Scanner discovery, Epson V550 connection, preview scans, full-resolution scans,
high-bit-depth preservation, RAW acquisition where supported, multi-pass and
batch acquisition.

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

**Exit requirement:** Validated restoration pipeline.

## Phase 6 — Professional Desktop Application

Complete GTK4 interface, batch processing, archival tools, export management,
workflow presets.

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
