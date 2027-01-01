# ADR-0010 — Name Change: Canonical Name Densilume Studio

**Status:** SUPERSEDED by [ADR-0013](ADR-0013-name-change-lumenosity.md) on 2026-12-27 (the name Lumenosity, #172). Was: APPROVED — owner-directed (River / Luz), recorded by Dmax — 2026-11-30  
**Date:** 2026-11-30  
**Deciders:** River / Luz (owner), Dmax (recorder)  
**Supersedes:** ADR-0004 (project name) and all prior naming decisions

## Context

On 2026-11-30 the owner re-decided the project naming (issue #44) and directed
a full purge: the superseded naming must appear nowhere in the project — not in
code, strings, identifiers, packaging, documentation, governance, or
history-record documents. Historical documents are rewritten accordingly; git
history (commit messages, old issue/PR text on GitHub) is not rewritten unless
the owner later requests it. Name availability for the new naming was
collision-checked on GitHub, PyPI, Flathub and the web — all clean. The coinage
is density + illumination.

## Decision

The canonical project name is **Densilume Studio**.

- Display name: **Densilume Studio**
- Slugs: `densilume`
- Application ID: `org.densilume.Studio`
- Repository: `github.com/NRC2021/densilume`

All prior naming is superseded and must not be reintroduced anywhere — not even
for "historical clarity". Documents, code identifiers, packaging artifacts and
governance records are scrubbed to the naming above; issue references point at
https://github.com/NRC2021/densilume/issues/N.

## Consequences

Positive: one consistent naming across code, packaging, documentation and the
GitHub repository; no name collisions. Historical records (research
deliverables, implementation plans, ADRs) keep their structure and content and
now use the canonical naming throughout. The repository rename and live-system
migration outside the repository are tracked under issue #44.

## Next gate

Before publishing, the authenticated GitHub name check from ADR-0004 must be
repeated and the exact owner/repository URL confirmed with Dmax.
