# PickleScan Task Board

**Maintainer:** Big Pickle  
**Review authority:** Boss Pickle  
**Columns:** Backlog · Assigned · In progress · Awaiting review · Blocked · Completed

## Status note (2026-11-29)

[ADR-0003](docs/decisions/ADR-0003-project-direction.md) is **approved**: option
A adopted, existing scanning software to be used for real work, greenfield build
parked. ADR-0002 and Phases 2–7 are parked indefinitely. No implementation work
is assigned and no application code is authorized.

## Blocked

| ID | Item | Owner | Blocker | Escalation |
|----|------|-------|---------|------------|
| BLK-002 | Connect Epson V550 and confirm SANE detection | Big Pickle / hardware owner | `scanimage -L` reports no scanners; `lsusb` shows no Epson scanner | Physical connection required; no hardware validation possible yet |
| BLK-003 | Choose a new project name before any public repository | Boss Pickle | GitHub `picklescan` is an unrelated Python malware scanner (431 stars) | Required before a public repo; local directory name is unchanged |
| BLK-004 | Run a real-strip trial of Negative Vibes / minilab / NegPy | Big Pickle | Flatpak has only Oversteer; no Negative Vibes/minilab/NegPy AppImage found; no pip; `sudo` needs a password | Needs a user-supplied AppImage/Flatpak or approval to install |

BLK-001 is resolved (see Completed).

## Assigned

_No assignments. All implementation work is parked by approved ADR-0003._

## In progress

| ID | Item | Owner | Status |
|----|------|-------|--------|
| ENV-01 | Verify ADR-0003 environment claims (git, OS, SANE, USB, tools) | Big Pickle | Done 2026-11-29; recorded in `research/feature_parity_matrix.md` |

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
| DEC-01 | Approve or reject ADR-0003 | Boss Pickle | Approved |
| BLK-001 | Git availability / repository scaffold | Big Pickle | Resolved: `git 2.53.0` at `~/.local/bin/git`; local repo initialized on `main` |
| GOV-01 | Governance and agent charters established | Big Pickle | `GOVERNANCE.md`, `AGENTS/` |
| PLAN-01 | Roadmap and task board established | Big Pickle | `ROADMAP.md`, this board |
| STD-01 | Development standards and source policy drafted | Big Pickle | `docs/standards.md`, `research/SOURCES.md` |
| BLG-01 | Detailed implementation backlog drafted | Big Pickle | `backlog/implementation_backlog.md` |
| RES-01–06 | Phase 1 research deliverables | Specialist agents | Six files in `research/`; retained as learning record |
| REP-01 | Initial documentation commit | Big Pickle | Documentation only; no application code |

## Update rules

- Blockers are added immediately by whichever agent discovers them.
- Big Pickle maintains this board and escalates blockers to Boss Pickle.
- Under approved ADR-0003, no new implementation task may be created without an
  explicit superseding decision by Boss Pickle.
