# PickleScan

Professional film and photographic scanning ecosystem for Linux, with a portable
core designed for future Windows and macOS ports.

**Project codename:** PickleScan  
**Chief project authority / Chief Engineering Officer:** Boss Pickle  
**Project coordinator:** Big Pickle  
**Current phase:** Phase 1 — Research and Architecture  
**Direction:** [ADR-0003](docs/decisions/ADR-0003-project-direction.md) is
**approved**: reuse existing scanning software and park the greenfield build.  
**Status:** Research and learning record only. No application code has been
written or merged. ADR-0002 and Phases 2–7 are parked. New name required before
any public repository.

> Preserve the original image. Respect the film. Respect the photographer.
> Built by Pickles. For photographers.

## Principles

- All core professional capabilities remain freely available.
- Original acquired data is preserved; processing is non-destructive.
- Hardware acquisition, processing, color science, restoration, archival storage
  and UI are separated behind documented interfaces.
- Research claims must distinguish verified behavior from marketing claims and
  must cite sources.
- Every dependency and AI model license is audited before distribution.
- GPL-3.0 application license; community-contributed film profiles.

## Repository layout

```
picklescan/
├── AGENTS/            Specialist agent charters (who owns what)
├── docs/              Standards, decisions, developer documentation
│   └── decisions/     Architecture decision records (ADRs)
├── research/          Assigned research deliverables with sources
├── backlog/           Detailed implementation backlog
├── spec/              Documented internal interfaces (proposed)
├── ARCHITECTURE.md    Proposed architecture — awaiting Boss Pickle review
├── GOVERNANCE.md      Authority, coordination rules, definition of done
├── ROADMAP.md         Phase plan and exit requirements
└── TASK_BOARD.md      Central task board
```

The pre-existing `overlays/` directory in the parent workspace belongs to
separate work and is outside this repository.

## Current blockers

- BLK-001 resolved: `git 2.53.0` is available at `~/.local/bin/git`; a local
  repository was initialized on `main`. No remote/public repository and no
  commit exist yet — a new project name is required before publishing.
- BLK-002: no Epson V550 connected (`scanimage -L` finds no scanner; `lsusb`
  shows no Epson scanner).
- BLK-003: GitHub `picklescan` is an unrelated Python malware scanner; Boss
  Pickle must choose a new name before any public repository is created.
- BLK-004: no Negative Vibes/minilab/NegPy installation available for a real
  scan trial.

See [TASK_BOARD.md](TASK_BOARD.md).

## Quick links

- [Governance and authority](GOVERNANCE.md)
- [ADR-0003 — project direction decision](docs/decisions/ADR-0003-project-direction.md)
- [Proposed architecture](ARCHITECTURE.md)
- [Roadmap](ROADMAP.md)
- [Task board](TASK_BOARD.md)
- [Implementation backlog](backlog/implementation_backlog.md)
- [Research source policy](research/SOURCES.md)
- [Agent directory](AGENTS/README.md)
