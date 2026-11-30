# ADR-0004 — Canonical Project Name

**Status:** APPROVED by Dmax — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** Dmax (authority), Bulk Loader (preparer)  
**Related:** ADR-0003 (greenfield build parked)

## Context

ADR-0003 required a new name before any public repository is created. The
original codename is occupied on GitHub and PyPI by an unrelated Python malware
scanner (a name collision with an existing package — BLK-003). A previous
candidate was rejected as confusing because “PhotoScan” is heavily used by
other products.

Availability checks performed by Bulk Loader on 2026-11-29:

| Check | Result |
|---|---|
| GitHub user `densilume` | 404 — no user found |
| GitHub user `brine-and-silver` | 404 — no user found |
| PyPI project `densilume` | 404 — no project found |
| PyPI project `brine-and-silver` | 404 — no project found |
| GitHub (earlier codename) | Occupied by an unrelated Python malware scanner (a name collision with an existing package, BLK-003) |
| PyPI (earlier codename) | Occupied by an unrelated Python malware scanner (a name collision with an existing package, BLK-003) |

These checks are global lookups, not an authenticated account-level reservation.
An authenticated GitHub check is still required before publishing.

## Decision

The canonical project name is **Densilume Studio**. `Brine & Silver` may be kept
as an informal alias but is not the canonical name.

The local repository directory has been renamed to `densilume/`. No public
repository has been created.

## Consequences

Positive: distinctive name, film-specific identity, clean for repository and
package names, no ampersand. Negative: research documents from the original
research phase remain as records; they must not be read as a renewed product
plan.

## Next gate

Before publishing, Bulk Loader must repeat the name check while authenticated to
GitHub and confirm the exact owner/repository URL with Dmax.
