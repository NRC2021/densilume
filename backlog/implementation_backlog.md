# Densilume Detailed Implementation Backlog

**Maintainer:** Bulk Loader  
**Approval gate:** No implementation item below is unblocked until Dmax
approves `ARCHITECTURE.md` in `docs/decisions/ADR-0002-architecture.md`.

**Status (2026-11-29):** ADR-0003 is approved. All implementation items are
parked indefinitely; existing software is to be used for real scans. This
backlog is retained as a research/learning record, not an active work queue.

Status legend: `[R]` research (Phase 1, assignable now) · `[G]` gated on
architecture approval · `[L]` longer-term innovation.

---

## Phase 1 — Research and architecture (active)

| ID | Item | Owner | Accept | Status |
|----|------|-------|--------|--------|
| BLG-001 | Repository scaffold, governance, charters, standards, roadmap, task board | Bulk Loader | Files exist and cross-links resolve | Complete |
| BLG-002 | Feature parity matrix VueScan/SilverFast with sources | Lab | RES-01 deliverable accepted | Assigned |
| BLG-003 | Epson V550 + SANE capability investigation | Emulsion | RES-02 deliverable accepted | Assigned |
| BLG-004 | Negative inversion architecture research | Sprocket | RES-03 deliverable accepted | Assigned |
| BLG-005 | Restoration pathway investigation | Fixer | RES-04 deliverable accepted | Assigned |
| BLG-006 | Color-management requirements | Chroma | RES-05 deliverable accepted | Assigned |
| BLG-007 | Image-quality benchmark definitions | Loupe | RES-06 deliverable accepted | Assigned |
| BLG-008 | Dmax architecture review and ADR-0002 | Dmax | Approval recorded | Awaiting review |
| BLG-009 | Git repository initialization / branch protection | Bulk Loader | `git init`, protected main, agent branches | Blocked (BLK-001) |
| BLG-010 | Documentation skeleton + license register template | Rebate | `docs/` skeleton, `docs/licenses/REGISTER.md` | Backlog |

---

## Phase 2 — Scanner acquisition `[G]`

| ID | Item | Owner | Dependencies | Acceptance criteria |
|----|------|-------|--------------|---------------------|
| ACQ-001 | Define and approve `acquisition` interface spec | Dmax + Emulsion | ADR-0002 | Versioned contract in `spec/acquisition.md`; conformance test designed |
| ACQ-002 | Implement the shared types module (core image/metadata types) | Dmax + module agents | ADR-0002 | Unit tests; no implicit precision loss; QA conformance |
| ACQ-003 | SANE device discovery and enumeration | Emulsion | ACQ-001, ACQ-002 | V550 discovered on target Ubuntu system; tests with mocked backend |
| ACQ-004 | Device capability detection model (resolution, bit depth, area, modes) | Emulsion | ACQ-003 | Capability snapshot persisted with every scan |
| ACQ-005 | Preview acquisition path | Emulsion | ACQ-004 | Preview scan completes; timing logged |
| ACQ-006 | Full-resolution high-bit-depth acquisition | Emulsion | ACQ-005 | 16-bit/48-bit path verified; no silent 8-bit reduction |
| ACQ-007 | RAW scanner data preservation adapter | Emulsion | ACQ-006 | RAW stored immutably where device supports it; graceful fallback documented |
| ACQ-008 | Infrared channel acquisition detection | Emulsion | RES-02, ACQ-004 | Capability flag verified or explicitly unsupported with evidence |
| ACQ-009 | Calibration and calibration history | Emulsion + Sleeve | ACQ-006 | Calibration records stored; reproducible pipeline reference |
| ACQ-010 | Multi-pass and multi-exposure scanning | Emulsion | ACQ-006 | Registration/merge interface documented; tests with synthetic offsets |
| ACQ-011 | Batch acquisition and failure recovery | Emulsion + Loupe | ACQ-006 | Partial-batch resume; hardware failure tests pass |
| ACQ-012 | Additional vendor backend research (Epson, Canon, Nikon, Plustek, Microtek) | Emulsion + Lab | ADR-0002 | Compatibility table with verified/unverified labels |

**Exit:** Reliable physical scanning (preview + full resolution, original data preserved).

---

## Phase 3 — Film processing `[G]`

| ID | Item | Owner | Dependencies | Acceptance criteria |
|----|------|-------|--------------|---------------------|
| FILM-001 | Approve `film-processing` interface spec | Dmax | ADR-0002 | Contract, parameters and reproducibility rules documented |
| FILM-002 | Color-negative inversion engine (orange-mask compensation) | Sprocket | FILM-001, ACQ-006 | Reference negative tests; density/color accuracy report |
| FILM-003 | B&W negative inversion | Sprocket | FILM-002 | Multiple B&W stocks tested; grain preserved |
| FILM-004 | Positive transparency / slide processing | Sprocket | FILM-002 | Slide reference tests pass |
| FILM-005 | Film base analysis from rebate scans | Sprocket | FILM-002 | Base estimate documented with confidence/limits |
| FILM-006 | Versioned film profile schema + community contribution format | Sprocket + Sleeve | ADR-0002 | Schema, versioning, attribution, validation tests |
| FILM-007 | Initial profile database: HARMAN Phoenix 200 / Phoenix 125 | Sprocket + Lab | FILM-006 | Profiles marked experimental until reference scans verified |
| FILM-008 | Kodak profiles: Portra 160/400/800, Gold 200, Ektar 100, Ultramax 400, Kodak 200 | Sprocket + Lab | FILM-006 | Exact emulsion identity resolved before profile creation; sources cited |
| FILM-009 | Fujifilm 200 / 400 and other supported emulsions | Sprocket + Lab | FILM-006 | Profile version and reference scans recorded |
| FILM-010 | Ilford HP5 Plus, FP4 Plus, Delta 100, Delta 400, XP2 Super | Sprocket | FILM-006 | B&W/C-41 handled correctly per stock |
| FILM-011 | Tonal curves, exposure and contrast controls | Sprocket + Chroma | FILM-001 | Non-destructive; presets reproducible |
| FILM-012 | Grain preservation validation | Sprocket + Loupe | FILM-002..004 | Grain metrics pass; QA report |

**Exit:** Usable professional film workflow.

---

## Phase 4 — Color science `[G]`

| ID | Item | Owner | Dependencies | Acceptance criteria |
|----|------|-------|--------------|---------------------|
| COLOR-001 | Approve `color` interface spec and pipeline order | Dmax + Chroma | RES-05, ADR-0002 | Documented order with rationale; conformance test |
| COLOR-002 | lcms2 integration and ICC transforms | Chroma | COLOR-001 | Round-trip tests; embedded profiles on output |
| COLOR-003 | IT8 calibration and custom scanner profiling workflow | Chroma | COLOR-002 | Target/reference workflow documented and tested |
| COLOR-004 | White balance and channel-specific corrections | Chroma | COLOR-002 | Non-destructive, 16/48-bit safe |
| COLOR-005 | Density analysis, histograms, tone curves | Chroma | COLOR-002 | Reference charts measured; QA accuracy report |
| COLOR-006 | Cross-session color consistency tests | Chroma + Loupe | COLOR-003 | Consistency metrics pass across sessions/devices |

**Exit:** Validated color workflow.

---

## Phase 5 — Restoration `[G]`

| ID | Item | Owner | Dependencies | Acceptance criteria |
|----|------|-------|--------------|---------------------|
| REST-001 | Approve `restoration` interface spec (masks, confidence maps) | Dmax + Fixer | RES-04, ADR-0002 | Contract includes pathway metadata and confidence |
| REST-002 | Infrared dust/scratch detection pathway | Fixer | REST-001, ACQ-008 | Only enabled with verified IR capability; tests on supported film/scanner |
| REST-003 | Automatic IR-unsuitable detection (e.g. silver-based B&W) | Fixer | REST-002 | Correctly declines IR path; documented evidence |
| REST-004 | AI-only dust + scratch detection with confidence maps | Fixer | REST-001 | License-audited ONNX model; CPU fallback; detail preserved |
| REST-005 | Traditional algorithmic dust removal | Fixer | REST-001 | Deterministic tests; no GPU dependency |
| REST-006 | Scratch reconstruction | Fixer | REST-002..005 | Before/after comparison; artifact metrics |
| REST-007 | Grain-aware defect identification | Fixer + Loupe | REST-004 | Grain-preservation benchmark passes |
| REST-008 | Manual correction tools and non-destructive masks | Fixer + Platen | REST-001 | Edits stored as pipeline nodes; original untouched |
| REST-009 | Custom restoration model support | Fixer | REST-004 | Model provenance and validation workflow |

**Exit:** Validated restoration pipeline.

---

## Phase 6 — Desktop application `[G]`

| ID | Item | Owner | Dependencies | Acceptance criteria |
|----|------|-------|--------------|---------------------|
| APP-001 | GTK4 shell and workspace map | Platen | ADR-0002 | Launcher, scanner control panel, workspace navigation |
| APP-002 | Preview / frame selection / cropping UI | Platen | ACQ-005 | Usability test with professionals and beginners |
| APP-003 | Film, restoration and color workspaces | Platen | Phases 3–5 | UI edits pipeline parameters only |
| APP-004 | Batch processing and exports | Platen + Sleeve | FILM/COLOR/REST basics | Batch job tests; export metadata verified |
| APP-005 | Archive UI: rolls, frames, contact sheets, search | Platen + Sleeve | ARCH-001..004 | Search and checksum verification surfaced |
| APP-006 | Workflow presets | Platen | APP-003 | Presets versioned and reproducible |
| APP-007 | Accessibility and usability pass | Platen + Loupe | APP-001..006 | Accessibility checklist passed |
| ARCH-001 | Project/roll/frame SQLite schema + migrations | Sleeve | ADR-0002 | Migration tests; schema documented |
| ARCH-002 | Checksum verification on ingest and read | Sleeve | ARCH-001 | Corruption detection tests |
| ARCH-003 | TIFF/DNG/PNG/JPEG export with embedded profiles + metadata | Sleeve + Chroma | COLOR-002 | Round-trip tests; DNG where technically supported |
| ARCH-004 | Searchable collections, scan history, batch export | Sleeve | ARCH-001 | Search tests across sample archive |
| DOC-001 | Installation/user/developer docs, troubleshooting, contribution guide | Rebate | Phases 2–6 | Docs link check and behavior verification |

**Exit:** Integrated professional application.

---

## Phase 7 — Validation and beta `[G]`

| ID | Item | Owner | Acceptance criteria |
|----|------|-------|---------------------|
| VAL-001 | Compare against VueScan on reference negatives | Loupe + Lab | Report with reproduced conditions and limitations |
| VAL-002 | Compare against SilverFast on reference negatives | Loupe + Lab | Report with reproduced conditions and limitations |
| VAL-003 | Multi-film-stock validation | Loupe + Sprocket | All initial profile families exercised |
| VAL-004 | Multi-scanner validation | Loupe + Emulsion | V550 plus at least one additional verified scanner |
| VAL-005 | Performance, memory and regression testing | Loupe | Benchmarks meet defined thresholds |
| VAL-006 | License audit of all dependencies/models | Rebate + Dmax | `docs/licenses/REGISTER.md` complete; blockers resolved |
| VAL-007 | Resolve outstanding feature gaps | Dmax | Gap list closed or explicitly deferred with rationale |

**Exit:** Public professional beta.

---

## Longer-term innovations `[L]`

| ID | Item | Owner |
|----|------|-------|
| INN-001 | Automated film roll detection | Sprocket + Fixer |
| INN-002 | AI film stock recognition | Sprocket + Lab |
| INN-003 | Advanced grain analysis and film density measurement | Sprocket + Loupe |
| INN-004 | Frame-by-frame color matching | Chroma |
| INN-005 | Automatic exposure recommendations | Emulsion + Sprocket |
| INN-006 | Automated archive creation and camera-scanning workflow | Sleeve |
| INN-007 | Network scanner support | Emulsion |
| INN-008 | Plugin architecture | Dmax + module agents |
| INN-009 | Reproducible processing pipeline export/import | Dmax |
| INN-010 | Custom restoration models | Fixer |

## Modern Film Profile Laboratory `[G]`

| ID | Item | Owner | Acceptance criteria |
|----|------|-------|---------------------|
| LAB-001 | Rebate/base analysis tools | Sprocket | Base characteristics extracted with confidence |
| LAB-002 | Calibrated reference image import | Sprocket + Chroma | Reference provenance recorded |
| LAB-003 | Initial inversion profile generation | Sprocket | Reproducible from reference set |
| LAB-004 | Per-channel and tonal response adjustment + comparison view | Sprocket + Platen | Non-destructive; side-by-side comparison |
| LAB-005 | Local save and community sharing with versioning | Sprocket + Sleeve + Rebate | Contributor attribution; independently testable profiles |

## Parked — owner feature round follow-ups (2026-11-29)

Live verification of release 1.0.1 (ADR-0007 round, issues #32–#36,
PRs #37–#41) surfaced two follow-ups. Both are **parked and
unauthorized pending a Dmax decision** — no implementation
is started.

| ID | Item | Status | Notes |
|----|------|--------|-------|
| OFR-001 | Infrared / hardware Digital ICE | Parked — unauthorized, pending a Dmax decision | Future feature, blocked on a driver path that exposes the IR channel. Probe result (2026-11-29): the epkowa option list exposes NO infrared/ICE option, so hardware ICE is unreachable on this path. ADR-0006's ICE row stands; ADR-0007 parked it per the owner's instruction. Software dust (Negative Vibes, FilmScanKit) remains the available path. |
| OFR-002 | Frame-detection sensitivity controls for preview detection | Parked — unauthorized, pending a Dmax decision | Live finding (2026-11-29): with the owner's current strip placement, the loaded strip resolves as one large region at default thresholds (a small sliver at tighter thresholds — 2 regions); individual 35 mm-style frames did not resolve cleanly at the 400 dpi preview. Detection needs visible inter-frame gaps. Largely mitigated by the 2026-11-29 preview overhaul (PRs #48/#49): exposures can now be drawn by hand over the embedded preview (the reliable path), and backlit Transparency Unit previews give detection clearer inter-frame gaps. Sensitivity controls (expose `min_gap_ratio`/`min_frame_ratio`/`flat_threshold` tuning, or improve the detection algorithm) are still not built — this entry stays parked. |
| OFR-003 | Multi-scanner parallel support ([GitHub #47](https://github.com/NRC2021/densilume/issues/47)) | Parked — future feature per ADR-0008 | Owner's future idea (2026-11-29): use multiple scanners at the same time. Today the app enforces a single-scanner contract. Sketch (issue #47): device picker UI, per-device workers/queues with per-device locks, `scan_frames` already takes a `device` argument, queue orchestration across devices, SANE concurrency semantics. No work without an explicit authorization. |
| OFR-004 | Named batches with organized output folders (custom naming + sequential numbering) | Authorized 2026-11-30 under ADR-0011 as PAR-55 ([GitHub #105](https://github.com/NRC2021/densilume/issues/105)) | Owner request (2026-11-30): name a batch (e.g. band name + date taken) and have every output land in a matching folder with sequential numbers after the name — `<name>_001.tiff`, `_002`, `_003`, … — instead of the fixed `<stem>_exposureNN.tiff` scheme, so files stay organized. Maps to RES-07 items "Custom file naming" and "Automatic file numbering" (both PARTIAL: `studio/acquire.py output_pattern` already accepts an `{index}` template programmatically and is test-covered, but the GUI exposes only the output stem with fixed suffixes, there is no per-batch folder, and numbering restarts per run), and to ARCH-001/APP-005 roll/organization concepts. Sketch: a batch-name field in the scan flow (folder + filename prefix from a sanitized name like `Band-2026-11-30`), a `{index:03d}` counter that persists across scans in the batch, current behavior as the default when unset. |
