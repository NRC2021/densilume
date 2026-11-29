# ADR-0005 — Implementation Authorization for Pickle Negatives Studio

**Status:** APPROVED by Boss Pickle — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** Boss Pickle (authority), Big Pickle (preparer)  
**Supersedes:** the "no application code" restriction in ADR-0003  
**Related:** ADR-0003 (project direction), ADR-0006 (scope)

## Context

ADR-0003 approved a pivot to reuse existing scanning software and parked the
greenfield build. Since then, all five candidate converters (NegPy, darktable
`negadoctor`, Negative Vibes, minilab, FilmScanKit) have been trialled
successfully against a verified 8-bit V550 scan with no sudo, pip, or
proprietary software. The environment supports GTK4/libadwaita via PyGObject.
Boss Pickle has reviewed the implementation plan
(`~/.opencode/plan/pickle-negatives-studio.md`) and directed work to begin.

## Decision

Boss Pickle authorizes implementation of **Pickle Negatives Studio**, a
GTK4/libadwaita desktop application that orchestrates the five existing
converter tools. This supersedes only the "no application code" restriction in
ADR-0003. The core principle of ADR-0003 — reuse existing software rather than
reimplementing colour science — remains in force. The application is a
workflow orchestrator, not an algorithm reimplementation.

## Constraints

- All code and tools remain user-local. No sudo, no system package installs,
  no writes outside `$HOME` and `/tmp`.
- No VueScan, no reverse engineering of proprietary binaries.
- Original scan files are never modified.
- Every conversion must record tool version, command, exit code, output hash,
  and image stats in a manifest.

## Consequences

Positive: real usable software built on proven tools, replaceable adapters,
honest about hardware limitations. Negative: the codebase grows; adapter
maintenance is required when upstream tools change; the GUI cannot provide
ICE/IR or true 16-bit acquisition on this V550 path (see ADR-0006).
