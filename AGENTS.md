# AGENTS.md — Lumenosity

**For all AI agents working on this project.** Read this file first.

## Project identity

- **Canonical name:** Lumenosity (River, 2026-12-24, #172; decision record ADR-0013, #418).
  It was called Densilume before (ADR-0004)
- **Product:** Lumenosity (GTK4/libadwaita film scanning application); the command is
  `lumenosity`
- **Internal names keep `densilume` until #420:** the app id `org.densilume.Studio`, the
  `~/.config/densilume/`, `~/.cache/densilume/` and `~/.local/share/densilume/` folders,
  the `.densilume.json` settings files and the `densilume.…/1` format ids. Don't rename
  them in other work. The repository is still `NRC2021/densilume`, and the Python package
  stays `studio`
- **License:** GPL-3.0 (conservative; see `docs/LEGAL_COMPLIANCE.md`)
- **Repository:** `/home/river/Workspace/OrganizationStation/densilume/`
- **Current release:** 1.1.2 (2026-11-30)
- **Next release:** no fixed number yet — must not be cut until all
  open GitHub Issues are resolved

## Roles

| Role | Who | Authority |
|---|---|---|
| **River** (`NRC2021`) | Co-owner (human): **CEO and QA tester** | Ultimate authority, shared with Luz. The repository lives under River's GitHub account. Business-logic lead; tries finished work in the running app |
| **Luz** (`LRobles917`) | Co-owner (human): **CSE (Chief Software Engineer)** | Ultimate authority, shared with River. Code lead |
| **AI agents** | Claude or another model, working for the co-owner whose `gh` account they run as | Implementation, tests, task board, PRs. **Every commit is authored by that human co-owner** (see Git conventions); no agent merges without a co-owner's approval (see Merge policy) |

### The co-owners

River and Luz are **two different people** and **equal co-owners**. Older documents write
"River / Luz" as though it were one person. Read that as "the co-owners". Either co-owner
can authorize work, answer a question or approve a merge (see Merge policy). Their
strengths differ, so send a question to the person best placed to answer it:

- **River is the CEO and QA tester.** As CEO, River leads the business logic. Ask River
  about product behaviour and scope: what a feature should do, who it is for, how a
  workflow should feel, priorities and trade-offs, and whether a result is right for a
  photographer. As QA tester, River tries finished work in the running app, on the real
  scanner and real film. Whatever a PR could not verify by hand goes in its "Not verified"
  note, so River's QA pass knows what to check.
- **Luz is the CSE (Chief Software Engineer).** Luz leads the code. Ask Luz about how
  things are built: architecture, module boundaries, the op registry and recipe schema,
  test strategy, tooling, CI, and code-level trade-offs.

When a question spans both (a feature whose behaviour and design are both open), say so
and address both. Nobody is limited to their area: this guidance only tells you where to
ask first. It does not limit what either co-owner may decide.

**Giving River a choice.** When you ask River to choose between options, in a session, an
issue or a PR, describe each option well enough to decide without opening the code
(River, 2026-12-28):

- **What it does:** what happens if River picks it, in plain words: what changes for the
  user, what you will do next, and which issue, PR or file it touches.
- **Pros:** what it gains.
- **Cons:** what it costs or risks: extra work, a delay, something given up, or someone
  else it affects.

If you recommend one, list it first, mark it as recommended and say why.

There is no agent coordinator persona. Dmax and Bulk Loader, named in older documents,
were retired on 2026-12-06; where an older document asks for their approval, read it as
the co-owners'. The specialist charters, dormant under ADR-0003, are `AGENTS/01-emulsion.md`, `AGENTS/02-sprocket.md`,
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
│   ├── startup.py        # GTK-free startup checks (scanner, converters, 48/64-bit output, noise reduction, local contrast) behind the loading overlay (issue #176)
│   ├── acquire.py        # Scanner acquisition (SANE epkowa): preview, frames, passes
│   ├── framedetect.py    # Strip -> individual photo detection (v3, issue #63)
│   ├── hdr.py            # Multi-pass align + merge (issue #34)
│   ├── depth.py          # 16/48/64-bit output upconversion (issue #32)
│   ├── adjust.py         # Adjustment primitives incl. Smart Heal (issues #52/#66/#68)
│   ├── filmprofiles.py   # Creative film looks — not manufacturer data
│   ├── profiles/         # The 8 shipped looks, one JSON file each (issue #91)
│   ├── profile_schema.py # Film profile file format densilume.profile/1 (issue #91)
│   ├── profile_files.py  # Own film profiles: save, import, export (issue #91)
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
│       ├── loading_overlay.py   # Startup LoadingOverlay: scrim, spinner and status lines until every startup check has reported (issue #176)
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
│       ├── profiles_row.py      # Saved profiles row of the Adjustments panel (issue #91)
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
  files are upconversions (`studio/depth.py`), except one averaged from
  several 8-bit passes (`hdr.average_passes_deep`, #336). That one is
  labelled "Averaged from N aligned 8-bit passes" and still says that
  capture is 8-bit.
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
timeout 8 ~/.local/bin/lumenosity ~/Downloads/Test.tiff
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
- **The PR body ends with the same `Model:` line** (#250). A squash merge
  drops the branch commits' messages and uses the PR body instead, so
  without that line `main` no longer says which model wrote the change.
  - It is the very last line, after any "Generated with" line, because git
    only reads a message's last paragraph as trailers.
  - Write one `Model:` line per model that wrote part of the PR, and an
    `Effort:` line under it when you know it. Leave it out only when no
    model wrote any of it.
  - Whoever merges checks that the line is there. If you pass your own
    text with `--body` or `--body-file`, keep the line in it.
  - To find it on `main`: `git log --grep="^Model: "`. This also works when
    GitHub adds `Co-authored-by:` lines after it. Commits merged before
    this rule don't have the line.
- Message format: `<what it does> (<branch>)`, e.g.
  `Global colour balance, saturation and vibrance (rc82-dsl)`. No `feat:`-style prefix:
  the type lives in the `type:` label. See Issues, branches and PRs below.
- Always commit with `PATH="$HOME/.local/bin:$PATH" git ...`
- GitHub auth (since #13): the default `gh` token — the fine-grained PAT
  in the keyring — covers all issue/PR operations (Issues, Pull
  requests, Contents: read & write). The `origin` remote contains no
  embedded PAT; git authentication goes through the `gh` credential
  helper (`gh auth setup-git`). If an operation 403s, do not work around
  it with another token — report it; the token's repository permissions
  need adjusting (see `docs/plans/issue-13-pat-scope-widening.md`).

## Issues, branches and PRs (binding)

Each piece of work has **one name: its GitHub issue number**. An issue and the PR that
closes it both start with that number, so either one leads you to the other.

- **No other IDs.** Don't put PAR-xx codes, the milestone codes (M0–M6) or the older board
  IDs (OFR-, BLK-, ADJ-, KBD-, …) in new issue titles, PR titles, branches or commits;
  write `#82`. The PAR-xx → issue table in `docs/plans/silverfast-parity.md` is the one place
  the old codes are kept, for reading older history. The GitHub milestones stay; they
  group issues and are not names for them.
- **Issue first.** Planning starts with the issues: check the open ones and create an
  issue for every work item that lacks one, before any branch or worktree exists. The
  issue number names the branch, the PR and the commit.
- **Issue title: `#<issue> <short title>`**, e.g.
  `#82 Global colour balance, saturation and vibrance`. GitHub assigns the number on
  creation, so create the issue, then rename it:

  ```bash
  gh api -X PATCH repos/NRC2021/densilume/issues/<n> -f title="#<n> <short title>"
  ```

  This REST call also renames a PR (a PR is an issue to this endpoint). It works on every
  `gh`; `gh pr edit` fails on the project host's `gh` 2.46 (see Review assignment).
- **Branch: `<initials><issue>-dsl`**, one per issue, each worked in its own worktree. The
  initials are those of the co-owner `gh` runs as (`gh api user --jq .login`):

  | Co-owner | Initials | Example branch |
  |---|---|---|
  | Luz (`LRobles917`) | `lr` | `lr82-dsl` |
  | River (`NRC2021`) | `rc` | `rc82-dsl` |

  Branches opened before 2026-12-06 (`feat/issue-N-slug`, `fix/issue-N-slug`,
  `docs/<slug>`) keep their names until they merge; don't rename them under an open PR.
  Their PR titles still use the new tag, from the PR author's initials: PR #153 on
  `feat/issue-82-global-colour` is titled `#82 … (rc82-dsl)`.
- **PR title: `#<issue> <what it does for the user> (<branch>)`**, e.g.
  `#82 Global colour balance, saturation and vibrance (rc82-dsl)`. The body starts with its
  `# Type:` line, then `Closes #<issue>`.
- **Squash commit subject: the PR title without the leading `#<issue> `**, e.g.
  `Global colour balance, saturation and vibrance (rc82-dsl)`. The repository allows only
  squash merging, and GitHub would otherwise copy the PR title as it stands. A subject
  that starts with `#` gets dropped by git as a comment whenever the message is edited in
  an editor. Whoever merges (with recorded approval, see Merge policy) sets it:

  ```bash
  gh pr merge <N> --squash --subject "Global colour balance, saturation and vibrance (rc82-dsl)"
  ```

  In the web UI, edit the commit-subject box before confirming. Commits on the branch use
  the same `<what it does> (<branch>)` form.
- **Bodies follow the templates.** Issues use the template for their type in
  `.github/ISSUE_TEMPLATE/` (`bug.md`, `feature.md`, `performance.md`, `docs.md`,
  `chore.md`). PRs use `.github/pull_request_template.md`. All share the same sections:

  1. `# Type: <type>`, then `Closes #<issue>` (PR), or `Part of #<n> · Blocked by #<n>, …`
     (issue, when it applies).
  2. `## What this does for the user`: plain language for someone who never reads the
     code. No file names, no op ids.
  3. `## Changes`: one line per change, starting with its kind (**Add/Added**,
     **Fix/Fixed**, **Change/Changed**, **Remove/Removed**, **Docs**).
  4. `### Assumptions Made`: numbered. Every decision someone could have made differently,
     or "None.".
  5. `## Tests`: in an issue, the acceptance criteria as checkboxes. In a PR, one line
     per test added, naming the test that proves each criterion.

  A PR ticks two assertions: the code was reviewed and is as airtight as it can be within
  the issue's scope (say how), and the full suite, `scripts/lint.sh` and CI passed (give
  the counts). It ends with a "Not verified" note for anything only a hands-on check could
  confirm. `gh issue create --body` and `gh pr create --body` skip the templates, so write
  the body from the template, pass it with `--body-file`, and delete the comments.
- **Exactly one `type:` label** on each issue and each PR, matching its `# Type:` line. The
  web "New issue" page applies it through the template; from the CLI, pass
  `--label "type: <type>"`.

  | Label | Use it for |
  |---|---|
  | `type: bug` | Something that should work doesn't |
  | `type: feature` | A new or changed capability for the photographer, including SilverFast parity items |
  | `type: performance` | Speed, memory or responsiveness: slider lag, render or save time, long batches |
  | `type: docs` | Manual, guides, plans, ADRs, README, `CLAUDE.md` or `AGENTS.md` only; no behaviour change |
  | `type: chore` | Tests, tooling, CI, repo process or refactoring; nothing changes in the app |

  Topic labels go on top of the type label, never instead of it: `silverfast-parity`,
  `color-management`, `UX`, `robustness`, `testing`, `infrastructure`, `packaging`,
  `legal`, `needs-scanner` (acceptance needs the real V550), `needs-decision` (an open
  co-owner decision is recorded in the issue), `no-dependencies` (blocked by nothing) and
  `status: active` (mirrors the `TASK_BOARD.md` In progress column).
- **Blocked by.** An issue that can't start until others close lists them on its
  `Blocked by` line *and* as GitHub "blocked by" links. Pick an issue up only when every
  issue it is blocked by is closed.
- **Done.** An issue's acceptance criteria are the checkboxes in its `## Tests` section.
  Don't close an issue without a passing test. After the merge, update `TASK_BOARD.md`
  and `CHANGELOG.md`.

## Manual tests (binding)

Unit tests check the code; a **manual test** checks the goal. River asked for it on 2027-01-01
and named it the "idiot test" (issue #447). The full rule is in `docs/manual-tests/README.md`.

- **Every feature and bug PR carries one:** `docs/manual-tests/<issue>.md`, committed on the
  PR's branch, in the form of `docs/manual-tests/TEMPLATE.md`. It gives numbered steps that
  anyone can follow in the running app, says what they should see at each step, and ends
  with the reply to send back. Write it with the `/idiot-test` skill
  (`.claude/skills/idiot-test/SKILL.md`). Agents without Claude Code follow the same file.
  Docs, chore and performance PRs need none.
- **The PR body's `## Manual test` section** names the file and holds the sign-off box.
  When nothing in the app can show the change, it says `Not applicable:` with a one-sentence
  reason, and a co-owner ticks "No manual test needed" instead.
- **Two checks enforce it** (`.github/workflows/manual-test.yml`). "Manual test written"
  fails until the section and the file are complete. "Manual test signed off" stays red
  until the person who ran the test ticks the box with their name and the date. River
  chose both on 2027-01-01.
- **Who ticks the box:** the person who ran the test. An agent may tick it only from that
  person's written reply with every step PASS, and quotes the reply in a PR comment. An
  agent never ticks it on its own run, never turns a FAIL into a PASS, and never drops a
  step to make a test pass.
- **Every time you hand River or Luz something to try in the app**, with or without a PR,
  use the same form: the steps, what they should see, and the reply box.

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
- **A feature or bug PR also needs its manual test signed off** (see Manual tests): both
  "Manual test" checks green. An approval doesn't replace the sign-off, and the sign-off
  doesn't replace the approval.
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
- Every release gets a CHANGELOG.md entry and a git tag, and is also published as a
  GitHub release for that tag (so GitHub's "latest release" is the real one)
- The version number is typed in one place, `studio/version.py`; the About dialog and
  `install.sh` read it. The docs that state the current version (`AGENTS.md`,
  `CLAUDE.md`) are still updated by hand

## GitHub Issues (for future agents)

Issues are created on GitHub and turned into PRs by agents. Each issue is a self-contained
task: what it does for the user, the changes, and its acceptance criteria in `## Tests`.
How to title, branch, label and write them: Issues, branches and PRs above.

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
