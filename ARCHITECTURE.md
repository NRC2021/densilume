# Densilume — Proposed Technical Architecture

> **Historical document (status note 2026-11-30).** This Rust-workspace
> design was parked by ADR-0003 and never built. Densilume Studio was
> implemented instead as a Python/GTK4 application under ADR-0005. Its
> as-built architecture is summarised in `CLAUDE.md` ("Architecture (as
> built)"). The proposed editing architecture for SilverFast parity is in
> `docs/plans/silverfast-parity.md` §3. The data-model ideas below
> (immutable acquisition, versioned processing nodes, project/roll/frame)
> live on in that plan.

**Owner:** Dmax (final authority)  
**Prepared by:** Bulk Loader  
**Status:** PROPOSED — pending research findings and Dmax approval  
**Phase:** 1 of 7

This document is a proposal, not an approved baseline. Research assignments in
Phase 1 will confirm or challenge the assumptions below. No implementation
starts until Dmax records an approval decision in
`docs/decisions/ADR-0002-architecture.md`.

## 1. Architecture goals and constraints

| Goal | Constraint / consequence |
|------|--------------------------|
| Professional scanning quality | 16-bit/48-bit paths end to end; no premature 8-bit conversion |
| Preserve original image | Acquired bytes stored immutably; all edits stored as pipeline operations |
| Cross-platform future | Portable Rust core; OS-specific hardware/UI adapters isolated |
| Extensible hardware | Device capability model, not scanner-model hardcoding in UI/processing |
| All core features free | No license-gated processing quality or features |
| Reproducible research/processing | Versioned profiles, pipelines, model IDs and dependency audit trail |
| Professional color | ICC/Little CMS integration from the start, not retrofitted |

## 2. Layered architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│ Presentation        GTK4 desktop app (Linux) — future Windows/macOS   │
│ (Platen)          Preview, frame selection, workspaces, presets     │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ documented UI/workflow interface
┌───────────────────────────────▼──────────────────────────────────────┐
│ Workflow / Pipeline  Job orchestration, non-destructive pipeline graph│
│ (core)               Batch jobs, reproducibility, progress/events     │
└───────┬───────────────────┬──────────────────┬───────────────────────┘
        │                   │                  │
┌───────▼────────┐ ┌────────▼───────┐ ┌────────▼─────────┐
│ Sprocket     │ │ Chroma    │ │ Fixer    │
│ inversion,     │ │ ICC/IT8,       │ │ IR / AI / classic│
│ profiles       │ │ tone, density  │ │ defect masks     │
└───────┬────────┘ └────────┬───────┘ └────────┬─────────┘
        └──────────┬────────┴──────────┬────────┘
                   │ shared image/types│
┌──────────────────▼───────────────────▼───────────────────────────────┐
│ Platform core        densilume-types: ImageBuffer, PixelFormat,         │
│                      Metadata, Profile, PipelineDocument             │
└───────────────────────────────┬──────────────────────────────────────┘
        ┌──────────────────────┴──────────────────────┐
┌───────▼──────────────┐              ┌───────────────▼────────┐
│ Emulsion           │              │ Sleeve          │
│ acquisition adapter  │              │ SQLite projects, TIFF/ │
│ SANE → capability    │              │ DNG, checksums, search │
│ model → raw capture  │              │ contact sheets         │
└───────┬──────────────┘              └────────────────────────┘
        │ SANE / USB
┌───────▼──────────────────────────────────────────────────────────────┐
│ Hardware: Epson Perfection V550 (initial target), then other scanners│
└──────────────────────────────────────────────────────────────────────┘
```

## 3. Proposed Rust workspace (crate boundaries)

| Crate | Owner | Responsibility |
|-------|-------|----------------|
| `densilume-types` | Dmax + module agents | Shared immutable data types, pixel formats, metadata, errors, versioned schemas |
| `densilume-acquire` | Emulsion | Scanner discovery, SANE transport, capability detection, calibration, multi-pass/batch acquisition |
| `densilume-film` | Sprocket | Negative inversion, B&W processing, positives, film profiles |
| `densilume-color` | Chroma | ICC transforms, IT8, white balance, curves, histograms, density |
| `densilume-restore` | Fixer | IR/AI/traditional defect detection, masks, non-destructive edits |
| `densilume-archive` | Sleeve | Projects, roll/frame model, checksums, export, search |
| `densilume-pipeline` | Dmax | Pipeline graph execution, job orchestration, reproducibility |
| `densilume-ui` | Platen | GTK4 application shell and workspaces |
| `densilume-qa` | Loupe | Test fixtures, image-quality metrics, regression harness |

Research and documentation are repositories of truth, not crates.
`densilume-types` and `densilume-pipeline` are shared files: only Dmax may
approve changes; changes are proposed by agents via ADR/spec update requests.

## 4. Core data model (proposed)

- **AcquiredFrame**: immutable original bytes, source device ID, capability
  snapshot, resolution, bit depth, timestamp, checksum. Never overwritten.
- **ProcessingNode**: versioned operation with typed parameters (e.g.
  `InvertNegative`, `ApplyFilmProfile`, `IccTransform`, `RestoreDefects`).
- **PipelineDocument**: ordered DAG of nodes; deterministic given pinned
  profile/model versions. Stored in the project database and exportable.
- **FilmProfile**: manufacturer, film name, format, emulsion generation, base
  characteristics, inversion curves, correction parameters, reference scans,
  version, contributor attribution.
- **Project / Roll / Frame**: archival hierarchy with scan history and
  metadata.

## 5. Internal interface rules

1. Modules communicate only through documented, versioned interfaces in
   `spec/`. No module imports another module's private types.
2. Image data crosses interfaces through `densilume-types` with explicit pixel
   format and color space; implicit conversions are forbidden.
3. Processing functions are pure where practical: input + parameters → output;
   side effects (cache, progress) are explicit.
4. Errors are typed and propagated; hardware errors are distinguishable from
   processing errors.
5. UI never performs image math; it edits pipeline parameters.
6. Each interface has a conformance test maintained by Loupe.

## 6. Technology foundation

| Concern | Proposed foundation | Notes |
|---------|--------------------|-------|
| Core language | Rust | Portable, memory-safe, strong typing for pixel pipelines |
| Desktop UI | GTK4 | Native Linux; abstraction keeps future port possible |
| Scanner I/O | SANE | Initial Linux integration; device backends behind adapter |
| Color | Little CMS (lcms2) | ICC, IT8-derived profiles, color-space conversion |
| Vision | OpenCV where appropriate | Traditional restoration and analysis |
| AI inference | ONNX-compatible runtime | Optional models, license-audited, graceful CPU fallback |
| Database | SQLite | Local projects, scan history, profile registry |
| Output | TIFF/DNG/PNG/JPEG libraries | Embedded profiles and metadata |
| Archival | TIFF + DNG where technically supported | Preserve originals, checksums |

## 7. Restoration strategy

Three distinct, selectable (and auto-recommended) pathways:

1. **Infrared-assisted** — only when the scanner/film combination actually
   provides a usable IR channel. Conventional silver-based B&W film may not;
   the system must detect this and avoid misleading results.
2. **AI-only** — model-based dust/scratch detection with confidence maps;
   must preserve genuine detail and intentional grain.
3. **Traditional algorithmic** — deterministic filters and manual correction
   tools.

All pathways produce non-destructive masks and before/after comparison.

## 8. Open questions for Dmax review / Phase 1 research

- Does the Epson V550 expose a usable infrared channel / Digital ICE for the
  target film types? (Emulsion, Lab)
- Can SANE deliver high-bit-depth and RAW scanner data on the V550, or is a
  device-specific path required? (Emulsion)
- Which inversion model is defensible for orange-mask color negatives and for
  unusual modern emulsions? (Sprocket)
- Which color pipeline order (inversion ↔ ICC ↔ density correction) preserves
  accuracy and reproducibility? (Chroma, Dmax)
- Which QA reference materials and metrics define "professional quality"
  without relying on proprietary test charts? (Loupe)
- Are ONNX runtime licensing and model licensing compatible with GPL-3.0 and
  cross-platform goals? (Dmax + Rebate audit)

## 9. Approval gate

**Required before Phase 2:** Dmax approval recorded in
`docs/decisions/ADR-0002-architecture.md`, confirming crate boundaries,
shared-type ownership, color pipeline order, acquisition strategy and the
interface specifications in `spec/`.
