# ADR-0001 — Governance and Authority Model

**Status:** Proposed (Big Pickle) — pending Boss Pickle acknowledgment  
**Date:** 2026-11-29  
**Deciders:** Boss Pickle (authority), Big Pickle (preparer)

## Context

Nine specialist agents will work across hardware, film processing, color,
restoration, archive, UI, research, QA and documentation. Uncoordinated edits
to shared architecture or duplicated work would threaten professional quality
and portability.

## Decision

- Boss Pickle is Chief Engineering Officer and final approver of architecture,
  interfaces and integration.
- Big Pickle is Project Coordinator, maintains the task board and routes work;
  Big Pickle has no architectural approval authority.
- Specialist agents own named modules and research files; shared files
  (`pickle-types`, `pickle-pipeline`, `spec/`, `docs/decisions/`) change only
  through Boss Pickle-approved proposals.
- Work uses agent branches; integration branches feed reviewed `main`.
- Definition of done includes tests, documentation and license audit.

## Consequences

Positive: clear ownership, no silent architecture changes, duplicate work
detectable on the task board. Negative: approval gate adds latency; delegated
agents wait on Boss Pickle for cross-module decisions.

## Alternatives considered

Single lead implementer (rejected: bottleneck and inconsistent specialist
quality); fully autonomous agents (rejected: incompatible shared interfaces).
