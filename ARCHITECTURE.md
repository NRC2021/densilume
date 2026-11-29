# PickleScan — Proposed Technical Architecture

**Owner:** Boss Pickle (final authority)  
**Prepared by:** Big Pickle  
**Status:** PROPOSED — pending research findings and Boss Pickle approval  
**Phase:** 1 of 7

This document is a proposal, not an approved baseline. Research assignments in
Phase 1 will confirm or challenge the assumptions below. No implementation
starts until Boss Pickle records an approval decision in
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
│ (PickleUI)          Preview, frame selection, workspaces, presets     │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ documented UI/workflow interface
┌───────────────────────────────▼──────────────────────────────────────┐
│ Workflow / Pipeline  Job orchestration, non-destructive pipeline graph│
│ (core)               Batch jobs, reproducibility, progress/events     │
└───────┬───────────────────┬──────────────────┬───────────────────────┘
        │                   │                  │
┌───────▼────────┐ ┌────────▼───────┐ ┌────────▼─────────┐
│ PickleFilm     │ │ PickleColor    │ │ PickleRestore    │
│ inversion,     │ │ ICC/IT8,       │ │ IR / AI / classic│
│ profiles       │ │ tone, density  │ │ defect masks     │
└───────┬────────┘ └────────┬───────┘ └────────┬─────────┘
        └──────────┬────────┴──────────┬────────┘
                   │ shared image/types│
┌──────────────────▼───────────────────▼───────────────────────────────┐
│ Platform core        pickle-types: ImageBuffer, PixelFormat,         │
│                      Metadata, Profile, PipelineDocument             │
└───────────────────────────────┬──────────────────────────────────────┘
        ┌──────────────────────┴──────────────────────┐
┌───────▼──────────────┐              ┌───────────────▼────────┐
│ PickleCore           │              │ PickleArchive          │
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
| `pickle-types` | Boss Pickle + module agents | Shared immutable data types, pixel formats, metadata, errors, versioned schemas |
| `pickle-acquire` | PickleCore | Scanner discovery, SANE transport, capability detection, calibration, multi-pass/batch acquisition |
| `pickle-film` | PickleFilm | Negative inversion, B&W processing, positives, film profiles |
| `pickle-color` | PickleColor | ICC transforms, IT8, white balance, curves, histograms, density |
| `pickle-restore` | PickleRestore | IR/AI/traditional defect detection, masks, non-destructive edits |
| `pickle-archive` | PickleArchive | Projects, roll/frame model, checksums, export, search |
| `pickle-pipeline` | Boss Pickle | Pipeline graph execution, job orchestration, reproducibility |
| `pickle-ui` | PickleUI | GTK4 application shell and workspaces |
| `pickle-qa` | PickleQA | Test fixtures, image-quality metrics, regression harness |

Research and documentation are repositories of truth, not crates.
`pickle-types` and `pickle-pipeline` are shared files: only Boss Pickle may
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
2. Image data crosses interfaces through `pickle-types` with explicit pixel
   format and color space; implicit conversions are forbidden.
3. Processing functions are pure where practical: input + parameters → output;
   side effects (cache, progress) are explicit.
4. Errors are typed and propagated; hardware errors are distinguishable from
   processing errors.
5. UI never performs image math; it edits pipeline parameters.
6. Each interface has a conformance test maintained by PickleQA.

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

## 8. Open questions for Boss Pickle review / Phase 1 research

- Does the Epson V550 expose a usable infrared channel / Digital ICE for the
  target film types? (PickleCore, PickleResearch)
- Can SANE deliver high-bit-depth and RAW scanner data on the V550, or is a
  device-specific path required? (PickleCore)
- Which inversion model is defensible for orange-mask color negatives and for
  unusual modern emulsions? (PickleFilm)
- Which color pipeline order (inversion ↔ ICC ↔ density correction) preserves
  accuracy and reproducibility? (PickleColor, Boss Pickle)
- Which QA reference materials and metrics define "professional quality"
  without relying on proprietary test charts? (PickleQA)
- Are ONNX runtime licensing and model licensing compatible with GPL-3.0 and
  cross-platform goals? (Boss Pickle + PickleDocs audit)

## 9. Approval gate

**Required before Phase 2:** Boss Pickle approval recorded in
`docs/decisions/ADR-0002-architecture.md`, confirming crate boundaries,
shared-type ownership, color pipeline order, acquisition strategy and the
interface specifications in `spec/`.
