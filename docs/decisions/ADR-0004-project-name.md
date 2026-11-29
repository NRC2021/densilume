# ADR-0004 — Canonical Project Name

**Status:** APPROVED by Boss Pickle — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** Boss Pickle (authority), Big Pickle (preparer)  
**Related:** ADR-0003 (greenfield build parked)

## Context

ADR-0003 required a new name before any public repository is created. The
original codename `PickleScan` is occupied on GitHub and PyPI by an unrelated
Python malware scanner. A previous candidate, `Pickle Photoscan`, was rejected
as confusing because “PhotoScan” is heavily used by other products.

Availability checks performed by Big Pickle on 2026-11-29:

| Check | Result |
|---|---|
| GitHub user `PickleNegatives` | 404 — no user found |
| GitHub user `brine-and-silver` | 404 — no user found |
| PyPI project `pickle-negatives` | 404 — no project found |
| PyPI project `brine-and-silver` | 404 — no project found |
| GitHub `picklescan` | Occupied by unrelated Python malware scanner |
| PyPI `picklescan` | Occupied by unrelated Python malware scanner |

These checks are global lookups, not an authenticated account-level reservation.
An authenticated GitHub check is still required before publishing.

## Decision

The canonical project name is **Pickle Negatives**. `PickleScan` is retained as
the historical codename in research documents. `Brine & Silver` may be kept as
an informal alias but is not the canonical name.

The local repository directory has been renamed from `picklescan/` to
`pickle-negatives/`. No public repository has been created.

## Consequences

Positive: distinctive name, film-specific identity, clean for repository and
package names, no ampersand. Negative: existing documents retain historical
`PickleScan` wording where they describe the original research; this is
intentional and must not be read as a renewed product plan.

## Next gate

Before publishing, Big Pickle must repeat the name check while authenticated to
GitHub and confirm the exact owner/repository URL with Boss Pickle.
