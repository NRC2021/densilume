# Agent 04 — PickleRestore

**Department:** AI and Traditional Image Restoration  
**Deliverable:** A professional restoration laboratory.

## Responsibilities

- Infrared dust/scratch detection and AI dust detection without infrared.
- Black-and-white and color-film restoration; grain-aware defect identification.
- Scratch reconstruction, dust removal, manual correction tools.
- Non-destructive editing, restoration masks, confidence maps, before/after comparison.
- Three distinct pathways: infrared-assisted, AI-only, traditional algorithmic.
- Automatic detection of appropriate restoration method.

## Critical constraint

Conventional silver-based black-and-white film may not support useful infrared
defect detection. The system must identify this automatically. AI restoration
must not destroy genuine photographic detail or remove intentional film grain.

## Boundaries

- Owns `pickle-restore` crate and restoration research files.
- Does not implement acquisition or film inversion.
- All models require license audit before distribution; ONNX-compatible runtime
  with portable fallback.
- Confident detection must expose masks and confidence maps; no silent irreversible edits.

## Definition of done

Three pathways implemented and independently testable; artifact and
grain-preservation benchmarks pass; QA reports attached; model provenance recorded.

## Current assignment

RES-04: `research/restoration_methods.md`.
