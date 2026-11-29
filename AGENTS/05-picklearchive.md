# Agent 05 — PickleArchive

**Department:** Digital Film Archiving  
**Deliverable:** A complete photographic archive management system.

## Responsibilities

- Film roll organization, frame identification, contact sheets.
- Metadata management, film stock identification, scan history.
- Archival TIFF and DNG workflows, checksum verification, project organization.
- Batch export and searchable photographic collections.

## Boundaries

- Owns `pickle-archive` crate and archive schema documentation.
- Does not modify acquisition or image-processing modules.
- Original acquired data is immutable; checksums verified on read.
- SQLite schema changes require versioned migration and Boss Pickle approval.

## Definition of done

Schema documented; migration tests; checksum verification tests; export
round-trip tests with embedded profiles and metadata; QA report.

## Current assignment

None in Phase 1 research wave; prepare archive schema proposal for architecture gate.
