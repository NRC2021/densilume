# Pickle Negatives

**Canonical project name:** Pickle Negatives (chosen by Boss Pickle, 2026-11-29)  
**Former project codename:** PickleScan  
**Chief project authority / Chief Engineering Officer:** Boss Pickle  
**Project coordinator:** Big Pickle  
**Current phase:** Research and learning record; Phase 1 research complete  
**Direction:** [ADR-0003](docs/decisions/ADR-0003-project-direction.md) is
**approved**: reuse existing scanning software and park the greenfield build.  
**Status:** No application code has been written or merged. ADR-0002 and Phases
2–7 are parked. The local repository is private; publishing is deferred.

> Preserve the original image. Respect the film. Respect the photographer.
> Built by Pickles. For photographers.

## Original project principles (retained as research context)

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
pickle-negatives/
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
  repository exists on `main` with documentation-only commits. No remote or
  public repository exists.
- BLK-002 resolved as a limitation: the V550 works reliably at 8-bit/24-bit
  through `epkowa` (full-platen TIFF verified), but 16-bit/48-bit capture is
  unavailable here — `epkowa` 16-bit transfer fails, `epsonscan2` has no depth
  control, and `iscan` offers no 48-bit option. Use 8-bit TIFFs for real work.
- BLK-003 resolved: Boss Pickle approved **Pickle Negatives** in ADR-0004.
  An authenticated GitHub check is deferred until publishing (NAME-02).
- BLK-004 resolved: Negative Vibes, minilab, NegPy and darktable `negadoctor`
  were all trialled successfully against the verified 8-bit TIFF. Details in
  [`research/converter_trials.md`](research/converter_trials.md).

See [TASK_BOARD.md](TASK_BOARD.md).

## Quick links

- [Governance and authority](GOVERNANCE.md)
- [ADR-0003 — project direction decision](docs/decisions/ADR-0003-project-direction.md)
- [ADR-0004 — canonical project name](docs/decisions/ADR-0004-project-name.md)
- [Existing converter trials](research/converter_trials.md)
- [Proposed architecture](ARCHITECTURE.md)
- [Roadmap](ROADMAP.md)
- [Task board](TASK_BOARD.md)
- [Implementation backlog](backlog/implementation_backlog.md)
- [Research source policy](research/SOURCES.md)
- [Agent directory](AGENTS/README.md)
