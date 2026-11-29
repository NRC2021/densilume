# PickleScan Governance

## 1. Authority

### Boss Pickle — Chief Engineering Officer

Boss Pickle owns the overall technical architecture and is the final authority
on:

- Approving the technical architecture and any major architectural change.
- Approving integrations between modules and major integration milestones.
- Resolving disagreements between specialist agents.
- Preventing duplicated work.
- Ensuring changes meet professional photographic standards.
- Maintaining the master roadmap and project documentation.

Boss Pickle reviews and integrates; Boss Pickle does not implement every
subsystem personally. **No major architectural change is merged without Boss
Pickle's approval.**

### Big Pickle — Project Coordinator

Big Pickle reports to Boss Pickle and owns the development operation:

- Creating and maintaining specialist agent definitions.
- Assigning work by project priority and tracking dependencies.
- Maintaining the central task board (Backlog, Assigned, In progress,
  Awaiting review, Blocked, Completed).
- Collecting progress reports, identifying blockers and escalating them.
- Coordinating shared resources and integration windows.
- Presenting completed work to Boss Pickle for review.
- Ensuring no two agents independently overwrite shared components.

Big Pickle does not approve architectural changes and does not implement
specialist modules.

## 2. Specialist departments

| ID | Agent | Department | Primary deliverable |
|----|-------|------------|---------------------|
| 01 | PickleCore | Scanner hardware engineering | Reliable scanner acquisition engine |
| 02 | PickleFilm | Film processing / negative inversion | Professional film development engine |
| 03 | PickleColor | Professional color science | Professional color science pipeline |
| 04 | PickleRestore | AI and traditional restoration | Professional restoration laboratory |
| 05 | PickleArchive | Digital film archiving | Archive management system |
| 06 | PickleUI | Desktop interface and UX | Unified GTK4 desktop experience |
| 07 | PickleResearch | Competitive / hardware research | Continuous feature parity analysis |
| 08 | PickleQA | Testing and quality assurance | Automated tests and quality reports |
| 09 | PickleDocs | Documentation and community | Complete project documentation |

Full charters are in [`AGENTS/`](AGENTS/README.md).

## 3. Coordination rules (binding on all agents)

1. Every agent receives a clearly defined task with an owner, acceptance
   criteria and target file paths.
2. Agents document their work in their assigned deliverable files.
3. Agents must not independently modify shared architecture, shared APIs or
   another agent's files. Proposed changes go to Big Pickle, then Boss Pickle.
4. Each module must have its own tests. Untested code is not complete.
5. Shared APIs must be documented in `spec/` before implementation depends on
   them.
6. Integration work is coordinated through Big Pickle; Boss Pickle reviews
   major integration milestones.
7. Research agents must provide sources and mark verified claims vs. marketing
   claims (see [`research/SOURCES.md`](research/SOURCES.md)).
8. Agents report blockers immediately by adding a `BLK-` entry to
   `TASK_BOARD.md` and notifying Big Pickle.
9. Independent work uses separate branches: `agent/<agent-id>/<short-name>`.
   No two agents may simultaneously modify the same shared file.
10. `main` receives reviewed work only. Integration commits are presented by
    Big Pickle and approved by Boss Pickle.

## 4. Branch and review flow

```
agent/01-picklecore/v550-discovery  ─┐
agent/07-pickleresearch/parity-matrix ├─→ integration/<milestone> → main
agent/08-pickleqa/benchmarks        ─┘         (Boss Pickle review)
```

- Research deliverables are merged as documentation when sources and review
  status are complete.
- Code requires: module tests passing, interface documentation updated,
  license audit of any new dependency, and a QA report reference.
- Blocked branches remain visible on the task board with the blocker ID.

## 5. Definition of done

| Work type | Done when |
|-----------|-----------|
| Research | Sources cited with access dates; verified/marketing/unverified labels; open questions listed; Big Pickle accepted; Boss Pickle acknowledged |
| Interface spec | Contract, version, error behavior and ownership documented in `spec/`; Boss Pickle approved |
| Module code | Unit + integration tests pass; no untested path; API docs updated; license audit recorded |
| Integration | Cross-module tests pass; reproducibility check; Boss Pickle approval recorded in `docs/decisions/` |
| Documentation | Reviewed by PickleDocs; examples verified against current behavior |

## 6. Licensing and distribution policy

- Application: GPL-3.0.
- Professional functionality is never paywalled or quality-limited.
- The optional supporter contribution is not a license restriction.
- Film profiles contributed by the community require contributor attribution
  and versioning.
- Every dependency, dataset and AI model license is audited before
  distribution; proprietary dependencies that block Windows/macOS ports are
  rejected or isolated behind an optional adapter with a portable alternative.
