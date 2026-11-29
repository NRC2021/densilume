# PickleScan Task Board

**Maintainer:** Big Pickle  
**Review authority:** Boss Pickle  
**Columns:** Backlog · Assigned · In progress · Awaiting review · Blocked · Completed

## Status note (2026-11-29)

[ADR-0003](docs/decisions/ADR-0003-project-direction.md) is **approved**: option
A adopted, existing scanning software to be used for real work, greenfield build
parked. ADR-0002 and Phases 2–7 are parked indefinitely. No implementation work
is assigned and no application code is authorized.

The canonical name is **Pickle Negatives** ([ADR-0004](docs/decisions/ADR-0004-project-name.md));
`PickleScan` is the historical codename. The local repository is private.

## Blocked

| ID | Item | Owner | Blocker | Escalation |
|----|------|-------|---------|------------|
| BLK-002 | Acquire a 16-bit scan from the Epson V550 | Big Pickle / hardware owner | 8-bit acquisition verified (exit 0, 543 KiB TIFF). 16-bit consistently starts at 48 bits/pixel, then exits 1 with a 240-byte TIFF header and reverts the device to `Epson (unknown model)` | Test 16-bit in Epson `iscan` GUI; if that also fails, record as a verified device/backend limitation and use 8-bit for the first real scan. Power-cycle before each 16-bit attempt; no repeated attempts while unresponsive |
| BLK-004 | Run a real-strip trial of Negative Vibes / minilab / NegPy | Big Pickle | Flatpak has only Oversteer; no Negative Vibes/minilab/NegPy AppImage found; no pip; `sudo` needs a password | Needs a user-supplied AppImage/Flatpak or approval to install; also depends on BLK-002 |

BLK-001 is resolved (see Completed).

## Assigned

_No assignments. All implementation work is parked by approved ADR-0003._

## In progress

| ID | Item | Owner | Status |
|----|------|-------|--------|
| ENV-02 | Verify V550 hardware and SANE capability options | Big Pickle | Detection verified; acquisition blocked by USB I/O timeout (BLK-002); details in `research/epson_v550_sane.md` |
| ENV-03 | Current ready-light / device state check | Big Pickle | Direct motherboard USB confirmed; ready light blinking; `epkowa` reports `Epson (unknown model)`; no scan attempted in this state |
| ENV-04 | Epson `iscan` GUI 16-bit test | User / Big Pickle | GUI launched 2026-11-29 (`iscan` PID 8843). First saved file `~/Downloads/Test.tiff` is 368x584, 400 dpi, `BitsPerSample (8,8,8)` — 24-bit, not 48-bit. Test inconclusive; user to confirm colour-depth setting and rescan explicitly as 48-bit if available |
| NAME-02 | Authenticated GitHub name/reservation check before publishing | Big Pickle | Deferred until a public repository is actually requested |

## Awaiting review

| ID | Item | Submitted by | Reviewer | Status |
|----|------|--------------|----------|--------|
| ARC-01 | Proposed architecture (`ARCHITECTURE.md`) | Big Pickle | Boss Pickle | Parked indefinitely by approved ADR-0003 |
| RES-01–06 | Phase 1 research deliverables | Specialist agents | Boss Pickle | Retained as learning record; no further review required under ADR-0003 |

## Backlog

See [`backlog/implementation_backlog.md`](backlog/implementation_backlog.md).
Retained as a research/learning record only. All Phase 2–7 items are parked;
no implementation is authorized.

## Completed

| ID | Item | Owner | Notes |
|----|------|-------|-------|
| ADR-0003 | Project direction decision | Boss Pickle | Approved option A on 2026-11-29: reuse existing software, park greenfield build |
| ADR-0004 | Canonical project name | Boss Pickle | Approved **Pickle Negatives** on 2026-11-29; local directory renamed; public repo still deferred |
| BLK-003 | Name collision with `picklescan` | Big Pickle | Resolved by ADR-0004; authenticated GitHub check remains as NAME-02 |
| ACQ-01 | 8-bit flatbed acquisition via `epkowa` | Big Pickle | Verified 2026-11-29: 392x472 at 400 dpi, 24 bits/pixel, 555072 bytes, valid TIFF |
| ACQ-02 | First full-platen real scan | Big Pickle | 2026-11-29: 3392x4679 at 400 dpi, 24 bits/pixel, 47,613,504 bytes, valid 46 MiB TIFF; device still healthy afterwards |
| DEC-01 | Approve or reject ADR-0003 | Boss Pickle | Approved |
| BLK-001 | Git availability / repository scaffold | Big Pickle | Resolved: `git 2.53.0` at `~/.local/bin/git`; local repo initialized on `main` |
| ENV-01 | Verify ADR-0003 environment claims | Big Pickle | Done 2026-11-29; recorded in `research/feature_parity_matrix.md` |
| GOV-01 | Governance and agent charters established | Big Pickle | `GOVERNANCE.md`, `AGENTS/` |
| PLAN-01 | Roadmap and task board established | Big Pickle | `ROADMAP.md`, this board |
| STD-01 | Development standards and source policy drafted | Big Pickle | `docs/standards.md`, `research/SOURCES.md` |
| BLG-01 | Detailed implementation backlog drafted | Big Pickle | `backlog/implementation_backlog.md` |
| RES-01–06 | Phase 1 research deliverables | Specialist agents | Six files in `research/`; retained as learning record |
| REP-01 | Initial documentation commit | Big Pickle | `9a1562c` — documentation only; no application code |

## Update rules

- Blockers are added immediately by whichever agent discovers them.
- Big Pickle maintains this board and escalates blockers to Boss Pickle.
- Under approved ADR-0003, no new implementation task may be created without an
  explicit superseding decision by Boss Pickle.
