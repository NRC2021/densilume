# Densilume Governance

## 1. Authority

### River and Luz — Co-owners (human)

River (`NRC2021`) and Luz (`LRobles917`) are two different people and equal co-owners of
the project. River is the **CEO and QA tester**: the business-logic lead, who also tries
finished work in the running app. Luz is the **CSE (Chief Software Engineer)**: the code
lead (`AGENTS.md` → The co-owners). Older documents write "River / Luz" and "the owner".
Read both as "the co-owners".

The co-owners are the **only** authority that may land work on `main`. Everything below is
delegated from them; this one is not.

> **No agent merges a pull request, and no agent pushes to `main`, until a co-owner has
> reviewed that specific PR and explicitly confirmed approval.** Approval from either
> co-owner is enough. Normally it comes from the co-owner the PR is assigned to: each
> reviews the other's PRs (`AGENTS.md` → Review assignment).

This is absolute and has no exception for size, risk or type. A one-line documentation fix
follows exactly the same rule as a release.

What counts as approval, and what does not:

| Counts as approval | Does **not** count |
|---|---|
| A GitHub review approval on that PR | Green CI |
| A direct written instruction naming the PR (e.g. "merge #139") | Silence, or no reply |
| A documented standing answer for a named class of PR | Approving a *plan* — that authorises work, not a merge |

An agent holding that recorded approval may perform the merge itself; without it, the
merge is a co-owner's to click. The approval must be **visible on the PR** or in the run
record — not merely in a conversation that later disappears.

**The bypass to watch for is pushing straight to `main`,** or merging a branch locally and
pushing the result. That is a merge by another name and follows the same rule. Agents work
on branches and open PRs; they do not land work.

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
Dmax's technical approval — and Dmax's approval is never sufficient on
its own: every merge still needs a co-owner's sign-off (§1 above).**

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
9. Independent work uses separate branches: one per GitHub issue, named
   `<initials><issue>-dsl` (`AGENTS.md` → Issues, branches and PRs). No two agents may
   simultaneously modify the same shared file.
10. `main` receives reviewed work only. Integration commits are presented by
    Bulk Loader, technically approved by Dmax, and **merged only with the
    explicit sign-off of a co-owner** (§1). An agent that merges without it has
    violated governance, whatever the quality of the work.

## 4. Branch and review flow

```
issue #82 → branch rc82-dsl → PR "#82 … (rc82-dsl)" → co-owner review → squash merge → main
                                                       (OWNER APPROVAL, §1)
```

Titles, branch names, templates and labels: `AGENTS.md` → Issues, branches and PRs.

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
