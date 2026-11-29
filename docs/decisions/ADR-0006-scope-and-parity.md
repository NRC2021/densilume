# ADR-0006 — Product Scope and SilverFast Parity Limits

**Status:** APPROVED by Boss Pickle — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** Boss Pickle (authority), Big Pickle (preparer)  
**Related:** ADR-0005 (implementation authorization)

## Context

Boss Pickle wants Pickle Negatives Studio to cover "everything I can do in
SilverFast." Hardware and software verification on this host has established
firm limits that the GUI must respect and communicate honestly.

## Decision

The product targets **workflow parity** with SilverFast, using five existing
converter tools as selectable adapters. The following gaps are verified
limitations, not feature omissions:

| SilverFast capability | Pickle Negatives Studio | Reason |
|---|---|---|
| Scan acquisition, resolution, area, TPU, film type | Yes, via `epkowa`/`scanimage` | Verified working at 8-bit |
| 16-bit / 48-bit capture | **Not available** | `epkowa` 16-bit transfer fails repeatably; `epsonscan2` has no depth control; `iscan` offers no 48-bit option. Verified limitation, closed as BLK-002. |
| ICE / infrared dust & scratch | **Software dust only** | No IR channel is exposed by SANE or `iscan` on this device path. Negative Vibes and FilmScanKit provide software-based dust handling. |
| Multi-exposure / HDR | **Not available** | Not exposed by this scanner path. |

The GUI must warn the user when 16-bit or IR features are requested and must
record the limitation in export manifests. The application must not claim
capabilities the hardware path cannot deliver.

## Adapter set

All five tools are selectable adapters with a uniform contract:

| Adapter | Role |
|---|---|
| NegPy (0.71.1 AppImage) | Primary full-frame 16-bit output |
| darktable `negadoctor` (5.4 snap) | Neutral-tone reference; measured-Dmin XMP |
| Negative Vibes (`nv-cli`) | Scan-aware cropping; software dust |
| minilab (v0.10.2) | Roll handling; film looks |
| FilmScanKit (local venv) | Clean-room comparison; defect mask |

## Consequences

Positive: honest user-facing expectations; focus on what works. Negative:
users expecting ICE or true 16-bit capture will be disappointed; the GUI must
make this clear up-front rather than after a failed scan.
