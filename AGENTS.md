# AGENTS.md — Densilume

**For all AI agents working on this project.** Read this file first.

## Project identity

- **Canonical name:** Densilume
- **Product:** Densilume Studio (GTK4/libadwaita film scanning application)
- **License:** GPL-3.0 (conservative; see `docs/LEGAL_COMPLIANCE.md`)
- **Repository:** `/home/river/Workspace/OrganizationStation/densilume/`
- **Current release:** 1.1.2 (2026-11-30)
- **Next release:** no fixed number yet — must not be cut until all
  open GitHub Issues are resolved

## Roles

| Role | Who | Authority |
|---|---|---|
| **River** (`NRC2021`) | Co-owner (human) | Ultimate authority, shared with Luz. The repository lives under River's GitHub account. Business-logic lead |
| **Luz** (`LRobles917`) | Co-owner (human) | Ultimate authority, shared with River. Code lead |
| **Dmax** | Project agent (AI coordinator) | Day-to-day implementation, task board, review, merges. Writes commits, but **every commit is authored by a human co-owner** — see Git conventions |
| **Specialist agents** | Subagents | Research, testing, specific deliverables |

### The co-owners

River and Luz are **two different people** and **equal co-owners**. Older documents write
"River / Luz" as though it were one person. Read that as "the co-owners". Either co-owner
can authorize work, answer a question or approve a merge (see Merge policy). Their
strengths differ, so send a question to the person best placed to answer it:

- **River is the business-logic lead.** Ask River about product behaviour and scope: what a
  feature should do, who it is for, how a workflow should feel, priorities and trade-offs,
  and whether a result is right for a photographer.
- **Luz is the code lead.** Ask Luz about how things are built: architecture, module
  boundaries, the op registry and recipe schema, test strategy, tooling, CI, and code-level
  trade-offs.

When a question spans both (a feature whose behaviour and design are both open), say so
and address both. Nobody is limited to their area: this guidance only tells you where to
ask first. It does not limit what either co-owner may decide.

Role charters live in `AGENTS/`: `AGENTS/dmax.md` (Dmax),
`AGENTS/bulk-loader.md` (Bulk Loader — retired coordinator persona), and
the specialist charters `AGENTS/01-emulsion.md`, `AGENTS/02-sprocket.md`,
`AGENTS/03-chroma.md`, `AGENTS/04-fixer.md`, `AGENTS/05-sleeve.md`,
`AGENTS/06-platen.md`, `AGENTS/07-lab.md`, `AGENTS/08-loupe.md`,
`AGENTS/09-rebate.md`.

## Hard constraints (violating these voids your work)

1. **No VueScan.** Never install, use, download, or analyse it.
2. **No reverse engineering** of any proprietary binary.
3. **No sudo.** All code runs user-local. No system package installs.
4. **No pip.** Use system Python + PIL, or the pre-existing venv at
   `/home/river/.venvs/filmscan/`.
5. **Original scans are never modified.** Copy, never overwrite.
6. **Scanner must be power-cycled and show solid green** before any scan
   attempt after a failure. Do not hammer an unresponsive device.
7. **Only one app uses the scanner at a time.** Close `iscan` before
   running `scanimage`.

## Codebase structure

```
densilume/
├── studio/               # The application (Python + GTK4)
│   ├── main.py           # GTK app entry point
│   ├── acquire.py        # Scanner acquisition (SANE epkowa): preview, frames, passes
│   ├── framedetect.py    # Strip -> individual photo detection (v3, issue #63)
│   ├── hdr.py            # Multi-pass align + merge (issue #34)
│   ├── depth.py          # 16/48/64-bit output upconversion (issue #32)
│   ├── adjust.py         # Adjustment primitives incl. Smart Heal (issues #52/#66/#68)
│   ├── filmprofiles.py   # 8 creative film looks — not manufacturer data
│   ├── inpaint.py        # Content-aware repair via the filmscan venv (issue #68)
│   ├── recipe.py         # Edit recipe schema densilume.recipe/1 (issue #71)
│   ├── ops/              # Edit op registry + canonical order; one module per op (issue #71)
│   │   └── retouch.py    # Clone/heal brush strokes op, normalised geometry (issue #96)
│   ├── recipe_edit.py    # Recipe history/clipboard + op merge for the Edit pane (issue #75)
│   ├── presets.py        # Named setting presets (~/.config/densilume/presets; issue #75)
│   ├── edit_io.py        # Edit-pane open/save/batch; never overwrites (issue #75)
│   ├── jobs.py           # Scan-job core: ScanJob, JobQueue, run_jobs + SCANNER_LOCK (issue #103)
│   ├── guide_steps.py    # Guided-edit step model: STEPS + GuideState (issue #104)
│   ├── *_venv_script.py  # Run BY the filmscan venv as subprocesses; never imported
│   ├── export.py         # Export/archive module
│   ├── raw_archive.py    # Raw archive: untouched capture + settings, never written to (issue #112)
│   ├── icc.py            # ICC profile resolution + embedding (issue #4)
│   ├── settings.py       # User settings (~/.config/densilume/settings.json)
│   ├── adapters/         # Converter adapter wrappers
│   │   ├── base.py       # Abstract contract (do not modify without review)
│   │   ├── _common.py    # Shared helpers
│   │   ├── negpy.py      # NegPy AppImage adapter
│   │   ├── darktable.py  # darktable snap adapter
│   │   ├── negative_vibes.py
│   │   ├── minilab.py
│   │   ├── filmscankit.py
│   │   └── recovery.py   # Retry/backoff + failure suggestions (issue #2)
│   └── ui/              # GTK4 widgets
│       ├── window.py     # Main window with 8-page navigation
│       ├── scan_page.py
│       ├── library_page.py
│       ├── convert_page.py
│       ├── compare_page.py
│       ├── export_page.py
│       ├── queue_page.py
│       ├── scan_jobs_view.py    # Scan Jobs pane body: run/stop queued scan jobs (issue #103)
│       ├── calibration_page.py
│       ├── edit_page.py          # Edit pane: existing TIFFs, undo/redo (issue #75)
│       ├── recipe_toolbar.py    # Copy/paste/presets toolbar (issue #75)
│       ├── retouch_brush.py     # Clone/heal brush for the Edit canvas toolbar (issue #96)
│       ├── guide.py             # Guide toggle + stepper bar in the Edit pane (issue #104)
│       ├── preview_window.py    # SilverFast-style preview window (issue #55)
│       ├── preview_canvas.py    # mm-space canvas: Draw/Pan/Pick tools
│       ├── histogram_widget.py  # Histogram + levels markers
│       ├── tools/               # Adjustments panel tools, one op each (issue #73)
│       │   └── _common.py       # Tool base class: ALL behaviour shared by 2+ tools (rule below)
│       ├── style.css            # Shared stylesheet (issue #56)
│       └── recovery_options.py  # Shared "Recovery" settings group (issue #2)
├── docs/
│   ├── decisions/       # ADRs (numbered, approved)
│   ├── plans/           # Implementation plans (silverfast-parity.md = active round)
│   ├── USER_MANUAL.md   # Quotes UI strings verbatim — keep in sync
│   ├── LEGAL_COMPLIANCE.md
│   └── icon.png
├── research/            # Phase 1 research deliverables (read-only)
├── backlog/             # Parked implementation backlog
├── tests/               # unittest + integration checks (issue #2 onward)
├── GOVERNANCE.md
├── CHANGELOG.md
├── TASK_BOARD.md
└── ROADMAP.md
```

**Rule: shared tool behaviour lives in `studio/ui/tools/_common.py`.** When two or more
Adjustments panel tools need the same behaviour, put it on the `Tool` base class (or a
helper) in `_common.py` and have each tool call it. Do not copy it from one tool into
another. Reviews reject the copy. (Set by Luz in the PR #153 review; the first case is
`Tool._lock_rows`, which greys out a colour tool on a one-channel grey file.)

## Tool locations (persisted)

All converter tools live at `~/.local/opt/densilume/`:

```
bin/NegPy-0.71.1-x86_64.AppImage
bin/nv-cli                  # Negative Vibes CLI (built from source)
bin/minilab                 # minilab 0.10.2
share/xmp/negadoctor_color.xmp
share/xmp/negadoctor_color_base.xmp   # measured-Dmin preset
share/xmp/negadoctor_bw.xmp
share/icc/                   # optional: user ICC profiles overriding the
                             # system ones (issue #4); named files win, e.g.
                             # ProPhoto-RGB.icc, compatibleWithAdobeRGB1998.icc
lib/libsane.so              # symlink shim for nv-cli rebuilds
pkgconfig/sane-backends.pc  # pkg-config shim
tools_manifest.json          # versions + SHA-256
```

FilmScanKit is at `/home/river/Applications/FilmScanKit/` with venv at
`/home/river/.venvs/filmscan/bin/python`.

darktable is installed as a snap (`snap:darktable 5.4.0`).

## Verified hardware limitations

These are **not bugs** — they are documented in ADR-0006:

- **16-bit acquisition fails** on the V550 via `epkowa` (bulk-write timeout,
  `Epson (unknown model)`). Use 8-bit only. The owner declined the
  2026-11-29 re-test; ADR-0006's verdict is final. 16/48/64-bit OUTPUT
  files are upconversions (`studio/depth.py`).
- **No ICE/IR channel** is exposed by SANE (probed 2026-11-29; no IR
  option in the epkowa list). Software dust only. Hardware ICE is
  parked as a future feature (see `backlog/implementation_backlog.md`).
- **Multi-exposure/HDR** has no hardware mode. Release 1.0.1 ships
  software-emulated multi-pass: brightness-shifted passes, ECC-aligned
  and merged (`studio/hdr.py`, ADR-0007 supersedes ADR-0006's
  "not available" row).

## Testing

Run the adapter test:
```bash
cd /home/river/Workspace/OrganizationStation/densilume
python3 -c "
import sys; sys.path.insert(0, '.')
from studio.adapters import get_all_adapters
for a in get_all_adapters():
    print(f'{a.name}: available={a.is_available()}')
"
```

Test the GUI:
```bash
timeout 5 python3 -m studio
```

Test file-manager "Open With" (right-click regression, must stay up
until the timeout kills it — exit 124 — with no GLib-GIO-CRITICAL):
```bash
timeout 8 ~/.local/bin/densilume ~/Downloads/Test.tiff
```

Test the non-TIFF "Open With" path (issue #14 — window must stay up,
exit 124; the live app shows a skip toast):
```bash
echo note > /tmp/opencode/not-a-scan.txt
timeout 8 python3 -m studio /tmp/opencode/not-a-scan.txt
```

Test adapter error recovery (issue #2 regression — no scanner
needed; uses the shared `~/Downloads/Test.tiff`):
```bash
python3 -m unittest tests.test_recovery -v
python3 tests/integration_recovery.py
```

Test scanner detection:
```bash
python3 -c "
import sys; sys.path.insert(0, '.')
from studio.acquire import is_scanner_healthy
print(is_scanner_healthy())
"
```

Run the unit test suite — adapter contract tests (GitHub #1) plus the
FilmScanKit license regression (GitHub #7). No scanner and no real
converter tool is needed: the adapter tests run against small stub
executables, never the installed tools:
```bash
python3 -m unittest discover -s tests -v
# or, with the pre-existing venv's pytest:
/home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
```

Lint exactly as CI does before pushing (GitHub #146). Ruff is not
pip-installed: `scripts/install_ruff.sh` fetches the pinned standalone
release, checks its SHA-256 and installs it to `~/.local/bin/ruff`
(user-local, idempotent); CI pins the same version.
```bash
scripts/install_ruff.sh   # once per machine
scripts/lint.sh           # ruff check --select E9,F401,F821,F823 studio/ tests/
```

Note: the venv lacks PyGObject, so GUI-wiring tests (GitHub #3,
`tests/test_settings.py`) skip under venv pytest and run under system
`python3`. User settings persist at
`~/.config/densilume/settings.json` — delete that file to reset
the GUI to defaults.

## Git conventions

- Git is at `~/.local/bin/git`
- **Commit as the actual GitHub user — never as a persona.** The author
  is the co-owner you are working for, which is the account your `gh`
  session runs as (`gh api user --jq .login`). Use that co-owner's
  verified noreply address, so GitHub links the commit to their account:

  | Co-owner | Commit author |
  |---|---|
  | Luz | `Luz <47083086+LRobles917@users.noreply.github.com>` |
  | River | `River <142902581+NRC2021@users.noreply.github.com>` |

  Never author a commit as the other co-owner. Agent names (`Dmax`, `Boss Pickle`, `Big Pickle`) were an early
  mistake: they carry no provenance and cannot be traced to a model or
  a session. They appear in older history and must not be added to.
  Older plans under `docs/plans/` still name a persona in their Git
  section — **this section supersedes them**; follow this one.
- **Record which model produced the work** as a commit trailer, so every
  commit is traceable to the agent that wrote it:

  ```
  Model: <provider>/<model>       e.g. Model: opencode-go/mimo-v2.6-pro
  ```

  Commit with `git commit --trailer "Model: <provider>/<model>"`. Add
  `Effort: <level>` the same way when a level is actually known and
  meaningful, and omit it when it cannot be determined — do not invent
  one. The trailers are informational; the author is always a human
  co-owner.
- Message format: `type: description` (feat, docs, fix, refactor, test)
- Always commit with `PATH="$HOME/.local/bin:$PATH" git ...`
- GitHub auth (since #13): the default `gh` token — the fine-grained PAT
  in the keyring — covers all issue/PR operations (Issues, Pull
  requests, Contents: read & write). The `origin` remote contains no
  embedded PAT; git authentication goes through the `gh` credential
  helper (`gh auth setup-git`). If an operation 403s, do not work around
  it with another token — report it; the token's repository permissions
  need adjusting (see `docs/plans/issue-13-pat-scope-widening.md`).

## Merge policy (binding — read before opening or merging a PR)

**No agent merges a pull request, and no agent pushes to `main`, until a co-owner (River
or Luz) has reviewed that PR and explicitly confirmed approval.** Approval from either
co-owner is enough. In practice it normally comes from the co-owner the PR is assigned to
(see Review assignment). The authority for this is
`GOVERNANCE.md` §1; it is not negotiable and has no exception for size or risk. A
documentation typo follows it exactly as a release does.

- **You may:** work on branches, push branches, open PRs, request review, answer review
  comments, and run every check.
- **You may not:** click merge, run `gh pr merge`, merge a branch into `main` locally and
  push, or push directly to `main`. Those are the same act under different names.
- **Approval is explicit and recorded.** What counts: a GitHub review approval on that PR,
  a direct written instruction naming it (e.g. `merge #139`), or a documented standing
  answer covering a named class of PR. What does **not** count: green CI, silence, no
  reply, or approval of a *plan* — a plan authorises the work, not the merge.
- **Squash merges only.** The repository allows only squash merging (merge commits and
  rebase merging are switched off, 2026-12-05), and a squash commit takes the PR's title
  and description. So write the PR title in the commit-message form
  (`type: description (issue #N)`) and keep the description accurate: it becomes the
  commit message on `main`.
- **With recorded approval** you may perform the merge yourself. The approval must be
  **visible on the PR** or in the run record, not merely in a conversation that later
  disappears.

## Review assignment (binding — do this when a PR is ready for review)

The two co-owners review each other's PRs:

| Co-owner | GitHub login |
|---|---|
| River | `NRC2021` |
| Luz | `LRobles917` |

**Once a PR is ready for review, assign it to the co-owner who did not open it** and
request their review. A PR opened by `LRobles917` goes to `NRC2021`; a PR opened by
`NRC2021` goes to `LRobles917`. The PR's GitHub author decides this, not the commit author
(older commits are all authored as Luz). Check it with
`gh pr view <N> --json author --jq .author.login`.

- **"Ready for review"** means the work is complete, the checks have been run, and the PR
  is not a draft. A draft is not assigned. Assign it at the moment it leaves draft.
- **Opening a finished PR:** pass the reviewer at creation:
  `gh pr create ... --assignee <other> --reviewer <other>`.
- **Finishing a draft:** `gh pr ready <N>`, then assign and request the review through the
  REST API:

  ```bash
  gh api -X POST repos/NRC2021/densilume/issues/<N>/assignees -f 'assignees[]=<other>'
  gh api -X POST repos/NRC2021/densilume/pulls/<N>/requested_reviewers -f 'reviewers[]=<other>'
  ```

  Don't use `gh pr edit` for this. On the project host's `gh` (2.46) every `gh pr edit` fails
  with `GraphQL: Projects (classic) is being deprecated …`, because it queries the retired
  Projects (classic) API. The REST calls above do the same job without that query. The same
  applies to any other `gh pr edit` change, such as retargeting a PR's base:
  `gh api -X PATCH repos/NRC2021/densilume/pulls/<N> -f base=main`.
- **Confirm it took:** `gh pr view <N> --json assignees,reviewRequests`. If the assignment
  fails (for example on a 403), report it and don't work around it with another token.
- If the PR author is neither co-owner, don't guess. Ask a co-owner who should review it.

Assignment only requests the review. The merge still waits for recorded approval under
the merge policy above.

## Release policy

- **1.1.2** is the current release (2026-11-30)
- The next release has no fixed number yet — it must not be cut until
  ALL open GitHub Issues are resolved
- Every release gets a CHANGELOG.md entry and a git tag

## GitHub Issues (for future agents)

Issues are created on GitHub and should be turned into PRs by future
agents. Each Issue is a self-contained task with clear acceptance
criteria. Do not close an Issue without a passing test.

## What to do first as a new agent

1. Read this file completely.
2. Read `TASK_BOARD.md` for current state.
3. Read `docs/decisions/ADR-0005-implementation-authorization.md` and
   `docs/decisions/ADR-0006-scope-and-parity.md`.
4. For editing-feature work, read `docs/plans/silverfast-parity.md`
   (ADR-0011, accepted). Its work items are GitHub Issues labelled
   `silverfast-parity`.
5. Check GitHub Issues for your assigned task.
6. Run the adapter availability test (above) to confirm the environment.
7. Never break the hard constraints.
