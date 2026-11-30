# Densilume Governance

## 1. Authority

### Dmax — Chief Engineering Officer

Dmax owns the overall technical architecture and is the final authority
on:

- Approving the technical architecture and any major architectural change.
- Approving integrations between modules and major integration milestones.
- Resolving disagreements between specialist agents.
- Preventing duplicated work.
- Ensuring changes meet professional photographic standards.
- Maintaining the master roadmap and project documentation.

Dmax reviews and integrates; Dmax does not implement every
subsystem personally. **No major architectural change is merged without
Dmax's approval.**

### Bulk Loader — Project Coordinator

Bulk Loader reports to Dmax and owns the development operation:

- Creating and maintaining specialist agent definitions.
- Assigning work by project priority and tracking dependencies.
- Maintaining the central task board (Backlog, Assigned, In progress,
  Awaiting review, Blocked, Completed).
- Collecting progress reports, identifying blockers and escalating them.
- Coordinating shared resources and integration windows.
- Presenting completed work to Dmax for review.
- Ensuring no two agents independently overwrite shared components.

Bulk Loader does not approve architectural changes and does not implement
specialist modules.

## 2. Specialist departments

| ID | Agent | Department | Primary deliverable |
|----|-------|------------|---------------------|
| 01 | Emulsion | Scanner hardware engineering | Reliable scanner acquisition engine |
| 02 | Sprocket | Film processing / negative inversion | Professional film development engine |
| 03 | Chroma | Professional color science | Professional color science pipeline |
| 04 | Fixer | AI and traditional restoration | Professional restoration laboratory |
| 05 | Sleeve | Digital film archiving | Archive management system |
| 06 | Platen | Desktop interface and UX | Unified GTK4 desktop experience |
| 07 | Lab | Competitive / hardware research | Continuous feature parity analysis |
| 08 | Loupe | Testing and quality assurance | Automated tests and quality reports |
| 09 | Rebate | Documentation and community | Complete project documentation |

Full charters are in [`AGENTS/`](AGENTS/README.md).

## 3. Coordination rules (binding on all agents)

1. Every agent receives a clearly defined task with an owner, acceptance
   criteria and target file paths.
2. Agents document their work in their assigned deliverable files.
3. Agents must not independently modify shared architecture, shared APIs or
   another agent's files. Proposed changes go to Bulk Loader, then Dmax.
4. Each module must have its own tests. Untested code is not complete.
5. Shared APIs must be documented in `spec/` before implementation depends on
   them.
6. Integration work is coordinated through Bulk Loader; Dmax reviews
   major integration milestones.
7. Research agents must provide sources and mark verified claims vs. marketing
   claims (see [`research/SOURCES.md`](research/SOURCES.md)).
8. Agents report blockers immediately by adding a `BLK-` entry to
   `TASK_BOARD.md` and notifying Bulk Loader.
9. Independent work uses separate branches: `agent/<agent-id>/<short-name>`.
   No two agents may simultaneously modify the same shared file.
10. `main` receives reviewed work only. Integration commits are presented by
    Bulk Loader and approved by Dmax.

## 4. Branch and review flow

```
agent/01-emulsion/v550-discovery  ─┐
agent/07-lab/parity-matrix ├─→ integration/<milestone> → main
agent/08-loupe/benchmarks        ─┘         (Dmax review)
```

- Research deliverables are merged as documentation when sources and review
  status are complete.
- Code requires: module tests passing, interface documentation updated,
  license audit of any new dependency, and a QA report reference.
- Blocked branches remain visible on the task board with the blocker ID.

## 5. Definition of done

| Work type | Done when |
|-----------|-----------|
| Research | Sources cited with access dates; verified/marketing/unverified labels; open questions listed; Bulk Loader accepted; Dmax acknowledged |
| Interface spec | Contract, version, error behavior and ownership documented in `spec/`; Dmax approved |
| Module code | Unit + integration tests pass; no untested path; API docs updated; license audit recorded |
| Integration | Cross-module tests pass; reproducibility check; Dmax approval recorded in `docs/decisions/` |
| Documentation | Reviewed by Rebate; examples verified against current behavior |

## 6. Licensing and distribution policy

- Application: GPL-3.0.
- Professional functionality is never paywalled or quality-limited.
- The optional supporter contribution is not a license restriction.
- Film profiles contributed by the community require contributor attribution
  and versioning.
- Every dependency, dataset and AI model license is audited before
  distribution; proprietary dependencies that block Windows/macOS ports are
  rejected or isolated behind an optional adapter with a portable alternative.
