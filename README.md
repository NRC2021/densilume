# Lumenosity

**Canonical project name:** Lumenosity, chosen by River on 2026-12-24 (#172; decision
record ADR-0013, #418). It was called Densilume before (ADR-0004, 2026-11-29).
The internal names (the app id, the settings folders, the file formats) say
`lumenosity` too since #420; files saved under the old names still open. The
repository is still `NRC2021/densilume`.  
**Former project codename:** retired after a name collision with an
existing package (BLK-003)  
**Project co-owners (human):** River (CEO and QA tester) and Luz (CSE, Chief Software Engineer), two people  
**Current phase:** **Implementation** — Lumenosity (GTK4/libadwaita)  
**Direction:** [ADR-0005](docs/decisions/ADR-0005-implementation-authorization.md)
authorizes implementation; the "reuse existing software" principle from
[ADR-0003](docs/decisions/ADR-0003-project-direction.md) remains in force.  
**Status:** Application code is being written and merged. The local repository
is private; publishing is deferred.

> Preserve the original image. Respect the film. Respect the photographer.
> Built by the agent team. For photographers.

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
densilume/
├── AGENTS/            Specialist agent charters (who owns what)
├── docs/              Standards, decisions, developer documentation
│   └── decisions/     Architecture decision records (ADRs)
├── research/          Assigned research deliverables with sources
├── backlog/           Detailed implementation backlog
├── spec/              Documented internal interfaces (proposed)
├── ARCHITECTURE.md    Stale: a Rust design parked by ADR-0003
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
- BLK-003 resolved: **Densilume** approved in ADR-0004.
  An authenticated GitHub check is deferred until publishing (NAME-02).
- BLK-004 resolved: Negative Vibes, minilab, NegPy and darktable `negadoctor`
  were all trialled successfully against the verified 8-bit TIFF. Details in
  [`research/converter_trials.md`](research/converter_trials.md).

See [TASK_BOARD.md](TASK_BOARD.md).

## Quick links

- **User manual:** [docs/USER_MANUAL.md](docs/USER_MANUAL.md) — zero to your first archived positive
- [Governance and authority](GOVERNANCE.md)
- [ADR-0003 — project direction decision](docs/decisions/ADR-0003-project-direction.md)
- [ADR-0004 — canonical project name](docs/decisions/ADR-0004-project-name.md)
- [ADR-0005 — implementation authorization](docs/decisions/ADR-0005-implementation-authorization.md)
- [ADR-0006 — scope and SilverFast parity limits](docs/decisions/ADR-0006-scope-and-parity.md)
- [SilverFast editing parity — gap analysis and plan](docs/plans/silverfast-parity.md) (proposed; [ADR-0011](docs/decisions/ADR-0011-silverfast-editing-parity.md))
- [Implementation plan](docs/plans/densilume.md)
- [Existing converter trials](research/converter_trials.md)
- [Proposed architecture](ARCHITECTURE.md)
- [Roadmap](ROADMAP.md)
- [Task board](TASK_BOARD.md)
- [Implementation backlog](backlog/implementation_backlog.md)
- [Research source policy](research/SOURCES.md)
- [Agent directory](AGENTS/README.md)

## Running Lumenosity

```bash
# From the repo root:
python3 -m studio

# Or via the user-local launcher:
~/.local/bin/lumenosity
```

### The 8 panes

| Pane | Function |
|---|---|
| **Scan** | Detect and scan from the Epson V550 (8-bit via SANE `epkowa`); preview window for exposure-by-exposure scanning |
| **Library** | Browse scan files with thumbnails; click to send to Convert |
| **Convert** | Run selectable adapter(s) on a scan |
| **Compare** | Side-by-side output previews with stats; click to select for export |
| **Export** | Archive the original + selected positive with a JSON manifest |
| **Queue** | Batch-process multiple scan files |
| **Calibration** | Measure film base (Dmin) from unexposed film; generate a darktable preset |
| **Edit** | Edit existing TIFFs non-destructively (no scanner needed): live preview, copy/paste settings, presets, undo/redo; `Save Edited Copy` writes `<name>_edited.tiff` plus a settings sidecar and never touches the original |

### Converter adapters

All five are selectable and swap freely:

| Adapter | Speed | Output |
|---|---|---|
| NegPy (0.71.1) | ~3s | Full-frame 16-bit TIFF |
| darktable `negadoctor` (5.4) | ~2s | Full-frame JPEG (measured-Dmin preset) |
| Negative Vibes (`nv-cli`) | ~4s | Scan-aware cropped PPM |
| minilab (0.10.2) | ~3s | Full-frame TIFF with film looks |
| FilmScanKit (local) | ~8min | TIFF + defect mask |

### Hardware limitations (ADR-0006)

- 16-bit acquisition is a **verified limitation**: `epkowa` 16-bit transfer
  fails repeatably; `iscan` offers no 48-bit option. Use 8-bit scans.
- No ICE/infrared channel is exposed by SANE on this V550 path.
  Software dust handling only: the preview window's `Smart Heal`
  (software defect detection + repair — not Digital ICE), Negative
  Vibes and FilmScanKit.
