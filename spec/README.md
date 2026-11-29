# Internal Interface Specifications

**Status:** Placeholder — no interface is approved until Boss Pickle signs off.

This directory will hold versioned interface contracts for:

- `acquisition` — device discovery, capability snapshots, capture sessions.
- `image-types` — pixel formats, bit depth, color space, metadata, error types.
- `film-processing` — inversion operations and profile application.
- `color` — ICC transforms, tone curves, density and histogram queries.
- `restoration` — defect masks, confidence maps, pathway selection.
- `archive` — project/roll/frame schema, checksums, export jobs.
- `pipeline` — node DAG, ordering rules, reproducibility and events.
- `ui-workflow` — UI ↔ pipeline parameter editing contract.

Each approved spec must define: version, owner, input/output types, units,
color-space expectations, error behavior, side effects, and a conformance test
owned by PickleQA. No agent may implement against an undocumented interface.
