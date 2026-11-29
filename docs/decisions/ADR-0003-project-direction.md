# ADR-0003 — Project Direction After Competitive Discovery

**Status:** APPROVED by Boss Pickle — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** Boss Pickle (authority), Big Pickle (preparer)  
**Supersedes:** Phases 2–7 of `ROADMAP.md` if accepted (parks ADR-0002)

## Context

Phase 1 research was intended to confirm the architecture. Instead it found
that most of the proposed product already exists, is mature, and is actively
maintained:

| Project | Covers | Scale (2026-11-29) |
|---|---|---|
| `cschalle/negative-vibes` | Rust/GTK, SANE capability detection, 16-bit linear originals, non-destructive settings, IR dust removal, ICC/IT8, film profiles | Active, created Oct 2026 |
| `marcinz606/NegPy` | Density inversion, rolls, SANE + camera capture, IR cleanup, ICC, SQLite edit history, 16-bit masters | 1,246 stars, active |
| `vdmkenny/minilab` | Frame detection, raw 16-bit rolls, SANE/TWAIN, dust removal, ICC export, CLI | Active, pushed 2026-11-29 |
| `MohaElder/openenlarge`, `toonoumi/FreeCCR` | Physics-based inversion, CLI/app | 49 / 192 stars |
| `openICE`, `digital-fauxice` | Open Digital ICE from RGBI scans | Active |

There is also a name collision: GitHub `picklescan` belongs to an unrelated
Python malware scanner (431 stars).

Additional facts from the current environment:

- No application code has been merged. Only documentation exists.
- The project lead has never written code before. This is the binding
  constraint: a nine-crate Rust/GTK/SANE/ICC application is not a beginner
  project, regardless of how good the architecture is.
- `git` 2.53 is available at `~/.local/bin/git` (BLK-001 appears stale).
- Ubuntu 26.04 with `scanimage` and SANE installed; `sudo` requires a password;
  no Python `pip`; **no Epson V550 is currently connected** (checked with
  `lsusb`).

Cost of changing direction now is essentially zero. Cost after Phase 2 is not.

## Options

**A. Reuse existing software; cancel the greenfield build. (Recommended)**
PickleScan stays a research and learning record. Use Negative Vibes or minilab
for actual scanning. No application code to maintain.

**B. Contribute one narrow improvement upstream.**
After learning the basics, tackle a real gap: V550 high-bit-depth/IR behaviour,
or a device-independent IR convention for SANE. Benefits from existing users
and code review instead of building a scanner stack alone.

**C. Build a small personal learning project instead of PickleScan.**
A few hundred lines, one task, e.g. a script that reads a scan and reports
basic statistics. Teaches coding without pretending to be a professional
scanner app.

**D. Continue the full seven-phase plan.**
Rejected: duplicates mature projects, requires skills not yet present, and the
differentiators are thin.

## Decision (proposed)

1. Adopt option A now. Park ADR-0002 and Phases 2–7; do not assign further
   implementation work.
2. Treat options B and C as the learning path, to be revisited after the first
   successful real scan.
3. Choose a new project name before any public repository is created.
4. Update BLK-001 to reflect that git is installed; leave hardware blockers
   recorded until the V550 is actually connected.

## Consequences

Positive: no wasted implementation, real scans sooner, learning goal separated
from product goal, research already completed remains useful. Negative: the
"professional scanning ecosystem" vision is shelved; identity/name change
needed; agent charters for implementation modules become dormant.

## Immediate next steps

1. Connect the Epson V550 and run `scanimage -L` to confirm SANE sees it.
2. Try Negative Vibes (Flatpak) or minilab/NegPy (AppImage) on one real strip;
   no coding required, no `sudo` install needed.
3. Record the result in `research/feature_parity_matrix.md` (RES-01).
4. Boss Pickle records an approve/reject decision here before any code is
   written.

## Alternatives considered

Head-on competition (option D) rejected for the reasons above. Immediate
upstream contribution (option B) deferred rather than rejected: it needs basic
coding and hardware evidence first.

## Boss Pickle decision (to be recorded)

- [x] **Approved** — adopt option A; park ADR-0002 and Phases 2–7; no further
      implementation work assigned.
- [ ] **Rejected** — continue under the existing architecture (state which
      option applies and why).

**Decision: APPROVED (option A).**

Decision date: 2026-11-29

Boss Pickle notes / modifications: PickleScan becomes a research and learning
record. Existing scanning software is to be used for real work. No application
code is authorized. A new project name must be chosen before any public
repository is created (BLK-003). Options B and C remain the learning path after
the first successful real scan.

_No code is to be written under the PickleScan greenfield plan._

## Big Pickle action log (pre-decision, 2026-11-29)

- Verified environment claims: `git version 2.53.0` at `~/.local/bin/git`;
  Ubuntu 26.04.1 LTS; `/usr/bin/scanimage` present; `scanimage -L` reports no
  scanners; `lsusb` shows no Epson scanner; `flatpak list --app` shows only
  Oversteer; no Negative Vibes/minilab/NegPy AppImage found; `python3 -m pip`
  unavailable.
- BLK-001 resolved: local git repository initialized on `main` in
  `picklescan/`, later renamed locally to `pickle-negatives/` after Boss Pickle
  chose the canonical name. No remote and no public repository; one
  documentation-only commit was made (`9a1562c`).
- BLK-002, BLK-003 and BLK-004 added to `TASK_BOARD.md`.
- `README.md`, `ROADMAP.md`, `AGENTS/README.md` and the implementation backlog
  annotated as parked/pending. No agent implementation assignments issued.
- No application code written or merged.
