# Next release: the open issues and the order to work them

**Date:** 2026-12-08 (updated 2026-12-09: #173 and #165 closed; #183 added. Updated
2026-12-14: #176 and #191 closed; the 2026-12-10 bug hunt's 26 bugs and two task-board
issues added in Step 1b. Updated 2026-12-16: #246, #248 and #250 added; the 27
GUI-redesign issues added in Step 5; #183 closed; shared-file notes corrected after Luz's
review)
**Issue:** [#181](https://github.com/NRC2021/densilume/issues/181)
**Rule:** the release after 1.1.2 has no number yet. It is cut only when **every open
GitHub issue is closed** (`CLAUDE.md`).

On 2026-12-08, **40 issues are open**:

- **13 are in flight.** 11 have an open pull request, and 2 have a finished branch with no
  pull request yet.
- **26 are not started.** One of them, #172, is a decision rather than code.
- **#70** is the tracker for the editing-parity effort. It closes when all its child
  issues have closed.

Since then, two things changed:

- #173 and #165 closed on 2026-12-09, when #174 and #175 merged.
- A new bug was filed: #183, which stops two scans using the scanner at once. Its draft
  PR #184 is stacked on #178, so it joins Step 1.

That made **41 issues** in this release.

Since 2026-12-09:

- #176 closed on 2026-12-10, when #178 merged. #191 (filed by Luz on 2026-12-10) closed the
  same day.
- The 2026-12-10 bug hunt filed **26 bugs**: #193–#197, #199–#216 and #218–#220. Every one
  has a pull request, listed in the new **Step 1b**.
- Two task-board issues were filed: #185 (PR #186) and #189 (Luz's PR #190). They recorded
  the same merged fixes. On 2026-12-15, at River's direction, #189 and PR #190 were closed as
  duplicates of #185 and PR #186.

Since 2026-12-15:

- Three housekeeping issues were filed: #246 (the project guide's file tree, PR #247),
  #248 (CI's package install retries, PR #249) and #250 (the `Model:` trailer is lost on
  squash merge; Luz decides).
- On 2026-12-16 River approved a total GUI/UI redesign and put it in this release. It is
  filed as **27 issues**, #251 (the tracker) and #252–#277, in the new **Step 5**. The
  work starts once Gate G has merged.
- #183 closed on 2026-12-16, when #184 merged.

That makes **99 issues** in this release. **94 are still open.**

This page puts all 99 in the order to work them. A bug found along the way becomes one
more open issue the release needs. Add it to the right step when it is filed.

#181, this page's own issue, is not counted. It closes when this page merges.

The statuses below are a snapshot. The issues and pull requests are the source of truth.

## How to use this page

- Work the steps from top to bottom.
- Inside a step, numbered rows are an order. Lanes can run at the same time.
- Before starting an issue, check that everything on its `Blocked by` line is closed.
  Then assign yourself, so two people never take the same item (#70).
- If your issue will edit a file another open pull request also edits, say so on the
  issue first. These files cause most of the conflicts:
  - the recipe
  - the render engine
  - the Adjustments panel
  - the Preview window
  - `preview_canvas.py`
  - `export.py`
  - `library_page.py`

## How the order was chosen

1. **Blockers.** An issue never comes before an issue on its `Blocked by` line.
2. **#70's priority rule:** bugs first, then cheap features, then normal features, then
   chores. A blocker takes the priority of what it blocks. That rule is why #88 lands
   early: it blocks the #177 bug.
3. **Shared files.** Two issues that rewrite the same file go one after the other, even
   when neither blocks the other.
4. **Review is the bottleneck.** On 2026-12-08, none of the 11 open pull requests had an
   approval, and nothing merges without the other co-owner's approval. Clearing that queue comes
   before starting new work.
5. **Screens.** On 2026-12-19 River decided that the redesign shell comes first, and each
   remaining feature is then built straight into the workspace that will hold it (see
   Step 5). Only work with no screen starts before the redesign gate.

## At a glance

| Step | What happens | Issues |
|---|---|---|
| 0 | Decisions, no code | 2 (#172, #250), plus starting #110's licence audit |
| 1 | Land the work already in flight | 16 (4 done: #165, #173, #176 and #183) |
| 1b | Land the 2026-12-10 bug-hunt fixes | 26 bugs, plus 2 task-board issues (#189 is closed) |
| 2 | Follow-up bugs | 4 |
| 3 | In-house negative conversion | 6 |
| 4 | The remaining tools, in four parallel lanes | 15 |
| 5 | GUI redesign: four workspaces, a Jobs drawer and shareable themes. From 2026-12-19, 10 issues in Steps 3 and 4 wait for their workspace | 27 |
| 6 | Release wrap-up | 1 (#70), plus the release itself |
| | **Total** | **99** |

---

## Step 0: decisions (now; no code)

| Issue | What it decides | Why now | Next action |
|---|---|---|---|
| #172 | The project's name: keep Densilume, or change to Densilium or Lumenosity | A rename is follow-up work that must also close before the release. Deciding now lets it be filed and planned | River decides. Record the decision in an ADR that supersedes ADR-0010. If the name changes, file the rename issue and do it in Step 6 |
| #250 | How `Model:` traceability survives a squash merge | The trailer is lost when a PR is squash-merged, so `main` no longer says which model wrote the change | Luz decides; no PR yet |
| #110 (its licence part) | Whether ArgyllCMS can ship. This is decision D5, the last open point in ADR-0011 | It takes the longest, and the answer may take #110 out of the release | Start the licence audit in `docs/LEGAL_COMPLIANCE.md` now. If the co-owners decide not to ship IT8 profiling, close #110 as not planned. The code part of #110 is in Step 4, lane C |

The rename itself waits for Step 6. It touches every doc, the About dialog, the installer
and the config paths. Doing it while dozens of other branches are open would conflict
with nearly all of them.

## Step 1: land the work already in flight (16 issues)

Each pull request needs the other co-owner's approval before it merges. A GitHub review
approval counts, and so does a written instruction naming the pull request.

**River reviews** Luz's pull requests:

- #174 (merged 2026-12-09)
- #175 (merged 2026-12-09)
- #178 (merged 2026-12-10)

River also says whether the written approval of #154 still stands (row 5), and reviews
Luz's commit `94b617b` on #155 (the shared tooltip helper).

**Luz reviews** River's pull requests:

- #153
- #161
- #162
- #163
- #164
- #166
- #155 (approved 2026-12-10, see row 6)
- #184 (merged 2026-12-16)
- #247
- #249
- the two pull requests still to be opened, for #79 and #86

Merge in this order:

| Row | Pull request | Closes | What it does for the user | State on 2026-12-16 | Before it merges |
|---|---|---|---|---|---|
| 1 | #174 | #173 (bug) | Saving over an unreadable settings file no longer hangs on a broken link | **Merged 2026-12-09.** #173 is closed | — |
| 2 | #175 | #165 (bug) | Retouch strokes and densitometer points stay with the file they belong to | **Merged 2026-12-09.** #165 is closed | — (it merged before #163, so the `neutral.points` follow-up moves to row 9) |
| 3 | #178 | #176 | A loading overlay while the app starts, instead of a frozen window | **Merged 2026-12-10.** #176 is closed | — |
| 3b | #184 | #183 (bug) | Start Scan, Preview and Scan Jobs never use the scanner at the same time | **Merged 2026-12-16.** #183 is closed | — (`needs-scanner`: River's V550 check is in Step 6) |
| 4 | #153 | #82 | Global colour balance, saturation and vibrance | Targets `main`, CI green | Luz's approval |
| 5 | #154 | #85 | Adaptive contrast: shadow lift, highlight roll-off and local contrast | Stacked on #153's branch. CI green. River approved it in writing on 2026-12-08, at `a442ea0`. Luz then pushed `0f0979b`: an archive re-edit also names the fallback engine | River confirms that the approval covers `0f0979b`. After #153 merges, retarget it to `main` with `gh api -X PATCH repos/NRC2021/densilume/pulls/154 -f base=main` |
| 6 | #155 | #88 | In-house colour-negative conversion | Stacked on #154's branch. **Luz approved `542255b` on 2026-12-10.** It now conflicts with #154's branch | After #154 merges, refresh the branch and clear the conflict, retarget it to `main`, check CI, then merge. Landing it unblocks #177, #89, #91, #92 and #94 |
| 7 | #161 | #83 | Selective colour with an affected-area mask | Targets `main`, CI green | Luz's approval |
| 8 | #162 | #84 | Colour to grey: black-and-white mix | Stacked on #161's branch. CI green | Retarget it to `main` after #161 merges. Luz's approval |
| 9 | #163 | #80 | Multiple neutral points and black/white-point pipettes | Targets `main`, CI green | Luz's approval. The follow-up from #175 is done (`ad823d0`): another photo's neutral-point markers never come across. By River's decision, an incoming white balance replaces the target's own, markers included |
| 10 | #164 | #81 | Densitometer with pinned before → after readouts | Targets `main`, CI green | Luz's approval. After #163 merges, read Shift from the click's event state, as promised to Luz |
| 11 | new, from `rc79-dsl` | #79 | Auto tone. It is coming back after the #167 revert | Branch only | Open the pull request once rows 4–10 have merged, because they all edit the Adjustments panel. Bring the branch up to date with `main`. Luz's approval |
| 12 | new, from `rc86-dsl` | #86 | Restore faded colour | Branch only, built on #79 and #82 | Open it after #79 merges and bring it up to date with `main`. Luz's approval |
| 13 | #166 | #87 | Beginner/Expert mode, with numeric entry for every control | Targets `main`, CI green | Merge it last. First add the numeric-row metadata for every tool from rows 4–12 (deferred item 5 of its probe notes). Luz's approval |
| 14 | #247 | #246 | The project guide's file tree lists the startup checks and the loading overlay | Targets `main`, docs only | Luz's approval |
| 15 | #249 | #248 | CI's package install retries when a package source hiccups | Targets `main`, CI green | Luz's approval |

Only the stacks and blockers force an order between rows:

- #153 → #154 → #155
- #161 → #162
- #163 → #164
- #79 → #86
- #87 last

Rows 7–10 can merge alongside rows 4–6 as approvals arrive. When both are ready at once,
take #155 first. It unblocks five issues, one of them a bug.

## Step 1b: land the 2026-12-10 bug-hunt fixes (26 bugs)

The bug hunt on 2026-12-10 filed 26 bugs. River's side fixed each one on its own
`rc<issue>-dsl` branch, with a regression test that fails on the old code. Every pull
request is assigned to Luz with a review requested. No issue here has a `Blocked by`
line, so the only order comes from shared files.

**Luz reviews** all of them. None of these pull requests edits `CHANGELOG.md` or
`TASK_BOARD.md`. Each used to add an entry to both files at the same place, so almost every
merge left the next one conflicting. On 2026-12-15 River had those edits taken out of the
open pull requests and kept for later. After each batch merges, one housekeeping pull request
(with its own `type: docs` issue) adds the merged ones' changelog entries and moves their
task-board rows to Completed, as `CLAUDE.md` asks.

Merge in this order. Inside a group, go top to bottom. The groups can interleave.

**Group 1: independent fixes.** Smallest first. Each stands on its own, but eight of the
twelve share a file with another open pull request. Whichever lands second may need a small
conflict resolved there:

| File | Group 1 | Also edited by |
|---|---|---|
| `adjust.py` | #233, #239 | #163 (Step 1) |
| `raw_archive.py` | #232 | #154 (Step 1), #222 (Group 4) |
| `settings.py` | #217 | #166 (Step 1) |
| `guide_steps.py` | #230 | #153 (Step 1) |
| `ui/retouch_brush.py` | #233 | #164 (Step 1) |
| `ui/library_page.py` | #221 | #229 (Group 3) |
| `ui/calibration_page.py` | #235 | #229 (Group 3) |
| `depth.py` | #224 | #237 (Group 4) |

| Order | Pull request | Closes | What it does for the user |
|---|---|---|---|
| 1 | #230 | #201 | The Guide's grain step says what its tool does |
| 2 | #221 | #220 | Library thumbnails always show their own file's picture |
| 3 | #231 | #204 | Each Presets menu lists the presets that exist |
| 4 | #226 | #210 | darktable converts scans whose names contain spaces, brackets or quotes. **Also a security fix:** a file name could run shell commands |
| 5 | #224 | #208 | 16-, 48- and 64-bit outputs keep the scan's dpi |
| 6 | #217 | #207 | A wrong-typed value in settings.json no longer stops the window opening |
| 7 | #227 | #199 | Presets with similar names no longer overwrite each other |
| 8 | #233 | #200 | A damaged settings file or preset no longer crashes the Edit pane or freezes a render |
| 9 | #235 | #218 | Calibration saves a darktable preset that holds the measured Dmin. River checks it in real darktable |
| 10 | #223 | #205 | Export keeps a 16-bit positive's depth and never puts an RGB profile on a greyscale one |
| 11 | #232 | #195 | A raw archive of a Preview-window scan keeps the untouched capture. Luz confirms the refusal when the capture is missing |
| 12 | #239 | #209 | Multi-sampling, dust detection, grain reduction and film looks do what they promise. River chose to correct the `defect_repair`, `grain` and `film_look` v1 ops in place (2026-12-14) |

**Group 2: Scan Jobs (`jobs.py`).**

| Order | Pull request | Closes | What it does for the user |
|---|---|---|---|
| 1 | #198 | #193 | Scanning the next strip never overwrites the previous one |
| 2 | #225 | #215 | Noise reduction works when a folder or file name has a curly bracket |
| 3 | #234 | #216 | One bad batch folder no longer stops a Scan Jobs run, and the summary reports Stop honestly |

**Group 3: the Convert and Queue panes.**

| Order | Pull request | Closes | What it does for the user |
|---|---|---|---|
| 1 | #229 | #219 | File and folder names containing & show in full instead of a blank row. It touches rows in many panes, so it goes first |
| 2 | #228 | #212 | Converting a scan again keeps the earlier results and shows the new ones |
| 3 | #236 | #206 | Export archives the scan you converted, and the first result is ready to export |
| 4 | #244 | #214 | Convert Selected Frames names each frame by its own number and never overwrites one |
| 5 | #243 | #211 | Convert runs converters one at a time, says Done only when all finish, and Stop works |
| 6 | #242 | #213 | The Queue carries on past a read-only folder, counts only the current run, and marks failed files |

**Group 4: the Edit pane.**

| Order | Pull request | Closes | What it does for the user |
|---|---|---|---|
| 1 | #222 | #194 | A file opens in Edit looking exactly as it does on disk |
| 2 | #237 | #196 | 16-bit greyscale files open in Edit with their real tones |
| 3 | #240 | #203 | The Edit pane never shows the previous photo for a file that fails to load |
| 4 | #241 | #197 | Apply Preset to All Files keeps the unsaved changes the pane shows |
| 5 | #238 | #202 | A film look at partial strength keeps its strength when saved. River confirms that switching the look keeps the loaded strength |

In Group 4, #237, #240, #241 and #238 edit `edit_page.py`. So do Step 1's #153, #154, #163,
#164 and #166. Whichever lands second may get a small conflict there.

**The task board.** PR #186 closes #185. It is docs only and edits just `TASK_BOARD.md`, so it
can merge at any point. Two other open pull requests still edit that file, #155 and #162,
and would pick up its changes when their branches are refreshed.

## Step 2: follow-up bugs (4 issues)

These are the bugs the Step 1 work turned up. Two people can work them at once. The split
follows the one agreed on #154: Luz takes shared infrastructure, threading and the render
pipeline, and River's side takes the rest.

#177 and #158 both edit the Preview window. Say so on both issues before either pull
request opens.

**Luz's lane**

| Order | Issue | What it fixes | Blocked by | Notes |
|---|---|---|---|---|
| 1 | #177 (bug) | Tools after the negative conversion measure the raw negative, not the positive on screen | #88 (Step 1) | It builds one helper that renders the frame up to a given step, off the GTK thread. The same helper covers item 3 on #154 and #79's item 5 (Auto tone off the GTK thread). It also unblocks #179 |
| 2 | #180 (bug) | The local-contrast note promises OpenCV it hasn't checked for, and the check freezes the window | #85 (Step 1) | Run its check with #176's start-up checks |

**River's lane**

| Order | Issue | What it fixes | Blocked by | Notes |
|---|---|---|---|---|
| 1 | #158 (bug) | A scan from the Preview window applies only the six original tools, so the file doesn't match the preview. A colour negative comes out unconverted | Nothing, but it rewrites the Preview window's scan path. **PR #245** (opened 2026-12-15) shares files with Step 1's #154, #155, #163, #164 and #166, and with Step 1b's #198, #225, #229, #234, #237, #238 and #240. #155, #163, #166, #198, #229 and #238 edit the Preview window itself. River's side resolves those overlaps as they land | When it lands, re-check the three reports in Luz's triage comment on #158. Offer `Profile strength` in the Preview window again: #166 hid it as a workaround. River then confirms on the V550 that a scan matches its preview |
| 2 | #159 (cheap feature) | Settings saved by a newer version are called that, not "unreadable" | Nothing | It edits the same settings-file code as #173. #174 has merged, so it can start now |

#158 comes before the negative-conversion work for a practical reason. Until it lands,
nobody can check a negative conversion end to end on the scanner.

## Step 3: in-house negative conversion (6 issues)

The parity plan calls the in-house negative conversion the biggest gap a user sees.
#88 lands in Step 1, and this step finishes the work.

| Order | Issue | What it does for the user | Blocked by | Notes |
|---|---|---|---|---|
| 3a | #89 | Negative conversion v2: film-base pipette, per-roll base lock, the Dmin that Calibration measures, and exposure, contrast and balance in density | #88 | Edits `invert.py`, the Preview window and the Calibration pane |
| 3a | #91 | Film profile schema v1: inversion profiles and looks that users can create, import and export | #88 | Edits `filmprofiles.py` and `studio/profiles/`. Can run alongside #89 |
| 3a | #94 | The Compare pane shows the in-house conversion next to the converter outputs | #88 | Edits the Compare and Convert panes and the adapters. Can run alongside #89 |
| 3b | #92 | Black-and-white negative and slide modes | #88 | Start after #89, because both edit `invert.py` |
| 3c | #93 | Kodachrome slide preset | #91, #92 | |
| 3c | #179 | Pick a selective-colour hue from the picture | #83, #177 | Uses #177's helper. It can start any time after Step 2 |

**An optional earlier cut (River's call).** After Step 3 the app has everything on the
parity plan's "suggested first release" list:

- live preview
- curves
- Auto
- neutral points
- in-house negative conversion

It also has the other colour tools and every bug fix above. Shipping at this point would
mean changing the "every open issue is closed" rule in `CLAUDE.md`. This page doesn't
decide that. It only marks where the line would fall.

## Step 4: the remaining tools, in four parallel lanes (15 issues)

The parity plan runs restoration, colour management, geometry and the archive largely in
parallel. These lanes are drawn so that two lanes rarely edit the same file. Inside a
lane, go top to bottom.

If only one lane can run at a time, take them in the plan's order: A, C, B, then D.

Every new adjustment adds to the op registry (`studio/ops/`) and to the Adjustments
panel. Say so on the issue before starting.

**Lane A: restoration and detail**

| Order | Issue | What it does for the user | Blocked by | Notes |
|---|---|---|---|---|
| 1 | #98 | Sharpening v2: radius, threshold, luminance-only mode, presets | #71 (closed) | Cheap, so it goes first |
| 2 | #97 | Grain and noise reduction that keeps edges sharp | #71 (closed) | A new venv script, following the venv-subprocess pattern |
| 3 | #99 | Descreening for printed originals | #71 (closed) | |

**Lane B: canvas, geometry and output size**

| Order | Issue | What it does for the user | Blocked by | Notes |
|---|---|---|---|---|
| 1 | #95 | Dust and scratch repair v2: size and intensity controls, a mask overlay, include/exclude areas, line scratches | #71, #73 (closed) | Edits `preview_canvas.py` |
| 2 | #100 | Rotate, flip, straighten (with automatic skew detection) and crop | #71, #73 (closed) | Start after #95, because both edit `preview_canvas.py` |
| 3 | #101 | Output size and scaling: print size, output dpi, scale % | #72 (closed) | Size follows crop, so it comes after #100. It also edits the Preview window (wait for #158) and `render.py` (watch #108). `needs-scanner`: River checks it on the V550 |

**Lane C: colour management and output**

| Order | Issue | What it does for the user | Blocked by | Notes |
|---|---|---|---|---|
| 1 | #108 | ICC colour transforms in the pipeline: working space, output conversion, rendering intents | #72 (closed) | Blocks #109 and #110. Edits `render.py`, `export.py` and `icc.py` |
| 2 | #111 | Export formats: rendered 16-bit TIFF, PNG, LAB TIFF, PDF and multi-page TIFF, a web preset | #72, #76 (closed) | Start after #108, because both edit `export.py` |
| 3 | #109 | Soft-proofing against a printer profile, with a gamut warning | #108 | |
| 4 | #113 | Printing: contact sheets and n-up layouts | Nothing | Edits `export_page.py` (after #111) and `library_page.py`, so coordinate with lane D |
| 5 | #110 | IT8 scanner profiling through ArgyllCMS | #108, and the licence decision from Step 0 | Close it as not planned if the decision is not to ship it |

**Lane D: archive and light table**

| Order | Issue | What it does for the user | Blocked by | Notes |
|---|---|---|---|---|
| 1 | #114 | A project, roll and frame store (sqlite3) with migrations | Nothing | Blocks #115 |
| 2 | #115 | A light-table Library: ratings, labels, filters, compare, open in Edit | #114 | Rewrites `library_page.py` |
| 3 | #117 | Duplicate detection | Nothing | Start after #115, because both edit `library_page.py` |
| 4 | #116 | Metadata editing and embedding (EXIF / XMP) | Nothing | Can run alongside the rest of the lane. Coordinate its `export.py` edits with lane C (#108, #111) |

## Step 5: GUI redesign (27 issues)

On 2026-12-16 River approved a total GUI/UI redesign: everything, including the workflow,
is in scope. The app opens straight onto the scanner preview in one main window (never a
pop-up window); the screens become four workspaces (Capture, Library, Develop and Export),
a Jobs drawer and Preferences, with shareable themes and live layout options. River put
the redesign in this release on 2026-12-16, so the release waits for it.

The 27 issues were filed on 2026-12-16 with the label `gui-redesign`, one `type:` label
each and milestones R0–R5. **#251** is the tracker; the 26 children are #252–#277.

**It starts only once Gate G has merged:** the 26 open issues whose PRs touch
`studio/ui/` — #80, #81, #82, #83, #84, #85, #87, #88, #158, #183, #193, #196, #197, #200,
#202, #203, #204, #206, #211, #212, #213, #214, #216, #218, #219, #220. They are the work
in Steps 1 and 1b, plus #158 in Step 2. #183 has already merged. The two decision issues
(#252, #253) can start right away. The two root issues (#254, #256) carry the gate as 26
individual blocked-by links; every later issue inherits it through its own
blockers. #256 has a draft pull request, #280, opened before the gate. It only adds new files
(the theme model and its tests), and the rest waits for the gate.

#79 and #86 also edit the Adjustments panel, but they have no pull request yet, so the gate
doesn't list them. Step 1 merges #87 after both, and #87 is in the gate. Keep to that order,
or the redesign could start before they land.

**Decided 2026-12-19 (River): how this step fits with Steps 3 and 4.** The redesign shell
comes first, and each remaining feature is then built straight into the workspace that will
hold it, so it is built once. Only work with no screen starts before the redesign gate. The
gate doesn't cover Steps 3 and 4, so River's decision is recorded as blocked-by links, on each
issue's `Blocked by` line and as a GitHub blocked-by link, with one comment on each issue.
The tracker (#251) points here.

| Issue | Now also blocked by | Built in |
|---|---|---|
| #89 (film-base pipette) | #261, #265 | Capture and Develop |
| #94 (in-house conversion in Compare) | #264 | Library |
| #115 (light-table Library), #117 (duplicate detection) | #264 | Library |
| #111 (export formats), #113 (printing) | #268 | Export |
| #95 (dust and scratch repair v2), #100 (rotate, flip, straighten and crop) | #261, #265 | Capture and Develop |
| #101 (output size and scaling) | #261 | Capture |
| #109 (soft-proofing) | #265 | Develop |

#263 was already blocked by #89, and still is.

**R0: Redesign decisions**

| Issue | What it does | Blocked by |
|---|---|---|
| #252 | Redesign decision record: workspaces, theme files and layout options | none |
| #253 | Wireframes of the four workspaces and the signature look | none |

**R1: Redesign foundation**

| Issue | What it does | Blocked by |
|---|---|---|
| #254 | Tests find controls by name and role, not internal widget names | #252, plus Gate G |
| #255 | One way to show progress, errors and confirmations, from shared controls | #254 |
| #256 | Theme engine: switch the whole look live, with a safe fallback | #252, plus Gate G |

**R2: Shell and signature look**

| Issue | What it does | Blocked by |
|---|---|---|
| #257 | Four workspaces, a Jobs button and a status bar in the main window | #255, #256 |
| #258 | One workspace layout you can rearrange without losing a control | #257, #256 |
| #259 | Preferences window with Appearance and a theme gallery | #258 |
| #260 | The signature retro-scanner look becomes the default | #253, #258 |

**R3: Workspaces**

| Issue | What it does | Blocked by |
|---|---|---|
| #261 | Capture: preview, exposures and scanning in the main window | #258 |
| #262 | Save to… beside Add to Scan Jobs, and no more scans in a temporary folder | #261 |
| #263 | Measure the film base by dragging a box on the picture | #261, #265, #89 |
| #264 | Library: browse and compare in one workspace, by mouse or keyboard | #258 |
| #265 | Develop: filmstrip, picture and tool panel in one workspace | #258 |
| #266 | Convert with the outside converters from a Develop panel | #265, #267 |
| #267 | Jobs drawer: batches, preset runs and scan jobs from any workspace | #257 |
| #268 | Export workspace with real file sizes and one clear Export button | #258 |

**R4: Theme library and sharing**

| Issue | What it does | Blocked by |
|---|---|---|
| #269 | A neutral dark studio look | #259, #260 |
| #270 | A glossy glass-and-sky look | #259, #260 |
| #271 | A glossy 2000s web look | #259, #260 |
| #272 | A 90s web-page look | #259, #260 |
| #273 | Import, export and remove theme files safely | #259 |
| #274 | Theme editor: duplicate a look and make it your own | #273 |

**R5: Identity, accessibility and docs**

| Issue | What it does | Blocked by |
|---|---|---|
| #275 | The app's own icon in the dock and the real version in About | #260, #172 |
| #276 | Every workspace works by keyboard and screen reader in every built-in look | #261–#268, #269–#272 |
| #277 | User manual rewritten for the four workspaces and themes | every other child (#252–#276 except #277) |

**Tracker:** #251 (milestone: none; blocked by: none; closes when all 26 children close).

## Step 6: release wrap-up

1. **The rename**, if #172 chose a new name. It is filed as its own issue, and it must also
   close before the release.
2. **River's QA pass on the real V550:**
   - the `needs-scanner` items (#176, #183, #101, #261);
   - a Preview-window scan that matches its preview (#158);
   - the start-up, "Open With" and converter-recovery smoke checks in `AGENTS.md`.
   - The pending LIVE-V550-01 and LIVE-V550-02 checks on `TASK_BOARD.md` can go in the
     same session.
3. **Close #70** once every child issue is closed. That is its own acceptance test.
4. **Cut the release:**
   - choose the version number;
   - move `CHANGELOG.md` [Unreleased] into a version entry;
   - bump the version in `AGENTS.md`, `CLAUDE.md`, `install.sh` and the About dialog
     (`studio/main.py`);
   - tag it.

---

## Dependency graph

Only open issues are shown. A solid arrow is a `Blocked by` line. A dashed arrow is a pull
request stacked on another pull request's branch, which fixes the merge order without
being a blocker. The 27 GUI-redesign issues in Step 5 are not drawn here; their blockers
are in that step's tables.

```mermaid
flowchart LR
  i82["#82"] --> i86["#86"]
  i79["#79"] --> i86
  i82 -.-> i85["#85"]
  i85 -.-> i88["#88"]
  i83["#83"] --> i84["#84"]
  i83 --> i179["#179"]
  i85 --> i180["#180"]
  i88 --> i177["#177"]
  i177 --> i179
  i88 --> i89["#89"]
  i88 --> i91["#91"]
  i88 --> i92["#92"]
  i88 --> i94["#94"]
  i91 --> i93["#93"]
  i92 --> i93
  i108["#108"] --> i109["#109"]
  i108 --> i110["#110"]
  i114["#114"] --> i115["#115"]
```

These aren't drawn, because no open issue blocks them and they block nothing in the graph:
#80, #81, #87, #95, #97, #98, #99, #100, #101, #111, #113, #116, #117, #158, #159, #172, #185,
#246, #248, #250 and the 26 bug-hunt bugs in Step 1b. #70 isn't drawn either: it closes once
its child issues have closed.

## Index: all 99 issues (40 open on 2026-12-08, plus #183, the 28 filed by 2026-12-14, #246, #248, #250 and the 27 GUI-redesign issues filed 2026-12-16)

| Issue | Title | Milestone | Type | Status | Step |
|---|---|---|---|---|---|
| #70 | SilverFast editing parity: tracking issue | — | feature | Tracker | 6 |
| #79 | Automatic tone and colour-cast removal | Tone and colour | feature | Branch `rc79-dsl` | 1, row 11 |
| #80 | Multiple neutral points and black/white-point pipettes | Tone and colour | feature | PR #163 | 1, row 9 |
| #81 | Densitometer: pinned measurement points | Tone and colour | feature | PR #164 | 1, row 10 |
| #82 | Global colour: colour balance, saturation and vibrance | Tone and colour | feature | PR #153 | 1, row 4 |
| #83 | Selective colour correction | Tone and colour | feature | PR #161 | 1, row 7 |
| #84 | Colour to grey: selective black-and-white mix | Tone and colour | feature | PR #162 | 1, row 8 |
| #85 | Adaptive contrast | Tone and colour | feature | PR #154 | 1, row 5 |
| #86 | Faded-colour restoration preset | Tone and colour | feature | Branch `rc86-dsl` | 1, row 12 |
| #87 | Expert mode and the beginner/expert toggle | Tone and colour | feature | PR #166 | 1, row 13 |
| #88 | In-house colour-negative inversion | Negative conversion | feature | PR #155 | 1, row 6 |
| #89 | Negative conversion v2 | Negative conversion | feature | Not started | 3a |
| #91 | Film profile schema v1 | Negative conversion | feature | Not started | 3a |
| #92 | Black-and-white negative and slide modes | Negative conversion | feature | Not started | 3b |
| #93 | Kodachrome slide preset | Negative conversion | feature | Not started | 3c |
| #94 | Compare pane: the in-house conversion | Negative conversion | feature | Not started | 3a |
| #95 | Dust and scratch repair v2 | Restoration and detail | feature | Not started | 4, lane B 1 |
| #97 | Edge-preserving grain and noise reduction | Restoration and detail | feature | Not started | 4, lane A 2 |
| #98 | Sharpening v2 | Restoration and detail | feature | Not started | 4, lane A 1 |
| #99 | Descreening for printed originals | Restoration and detail | feature | Not started | 4, lane A 3 |
| #100 | Rotate, flip, straighten and crop | Geometry and capture workflow | feature | Not started | 4, lane B 2 |
| #101 | Output size and scaling | Geometry and capture workflow | feature | Not started | 4, lane B 3 |
| #108 | ICC colour transforms in the pipeline | Colour management and output | feature | Not started | 4, lane C 1 |
| #109 | Soft-proofing with a printer profile | Colour management and output | feature | Not started | 4, lane C 3 |
| #110 | IT8 scanner profiling via ArgyllCMS | Colour management and output | feature | Not started (licence audit in Step 0) | 4, lane C 5 |
| #111 | Export formats | Colour management and output | feature | Not started | 4, lane C 2 |
| #113 | Printing: contact sheets and n-up layouts | Colour management and output | feature | Not started | 4, lane C 4 |
| #114 | Project / roll / frame store | Archive and light table | feature | Not started | 4, lane D 1 |
| #115 | Light-table Library | Archive and light table | feature | Not started | 4, lane D 2 |
| #116 | Metadata editing and embedding | Archive and light table | feature | Not started | 4, lane D 4 |
| #117 | Duplicate detection | Archive and light table | feature | Not started | 4, lane D 3 |
| #158 | Preview window scans apply only the six legacy tools | Negative conversion | bug | PR #245 | 2, River's lane 1 |
| #159 | Tell "saved by a newer version" apart from "corrupt" | — | feature | Not started | 2, River's lane 2 |
| #165 | Queue's Settings File… copies one file's strokes onto every file | — | bug | Closed 2026-12-09 (PR #175) | 1, row 2 |
| #172 | Choose the project's name | — | chore | Decision pending | 0 |
| #173 | Saving over an unreadable settings file hangs on a broken link | — | bug | Closed 2026-12-09 (PR #174) | 1, row 1 |
| #176 | Loading overlay while the app starts | — | feature | Closed 2026-12-10 (PR #178) | 1, row 3 |
| #177 | Tools after the negative conversion measure the raw negative | Negative conversion | bug | Not started | 2, Luz's lane 1 |
| #179 | Pick a selective-colour hue from the picture | Tone and colour | feature | Not started | 3c |
| #180 | Local contrast's venv check | Tone and colour | bug | Not started | 2, Luz's lane 2 |
| #183 | Start Scan can run at the same time as a Scan Jobs run | — | bug | Closed 2026-12-16 (PR #184) | 1, row 3b |
| #185 | Task board: record #144, #156, #165 and #173 as completed | — | docs | PR #186 | 1b |
| #189 | Task board: move the merged #144 and #173 fixes to Completed | — | docs | Closed 2026-12-15 as a duplicate of #185; PR #190 closed | 1b |
| #193 | Scanning another strip overwrites the previous strip's files | — | bug | PR #198 | 1b, group 2 |
| #194 | Edit applies saved settings again to a file that already has them | — | bug | PR #222 | 1b, group 4 |
| #195 | Raw archive of a Preview-window scan keeps the adjusted copy | — | bug | PR #232 | 1b, group 1 |
| #196 | 16-bit greyscale files open white in Edit | — | bug | PR #237 | 1b, group 4 |
| #197 | Apply Preset to All Files leaves out unsaved changes | — | bug | PR #241 | 1b, group 4 |
| #199 | Two presets with similar names overwrite each other | — | bug | PR #227 | 1b, group 1 |
| #200 | A damaged settings file or preset can crash the Edit pane | — | bug | PR #233 | 1b, group 1 |
| #201 | The Guide's grain step says to add grain | — | bug | PR #230 | 1b, group 1 |
| #202 | A film look at partial strength is saved at full strength | — | bug | PR #238 | 1b, group 4 |
| #203 | The Edit pane keeps showing the previous photo after a failed load | — | bug | PR #240 | 1b, group 4 |
| #204 | The Edit pane's Presets menu misses presets saved elsewhere | — | bug | PR #231 | 1b, group 1 |
| #205 | Export cuts a 16-bit positive to 8-bit | — | bug | PR #223 | 1b, group 1 |
| #206 | Export archives the wrong original scan | — | bug | PR #236 | 1b, group 3 |
| #207 | One wrong-typed value in settings.json stops the window opening | — | bug | PR #217 | 1b, group 1 |
| #208 | 16-, 48- and 64-bit output files lose the scan's dpi | — | bug | PR #224 | 1b, group 1 |
| #209 | Multi-sampling, dust detection and grain reduction at 0 | — | bug | PR #239 | 1b, group 1 |
| #210 | darktable fails on scans whose names contain spaces or brackets | — | bug | PR #226 | 1b, group 1 |
| #211 | Convert says Done before every converter finishes | — | bug | PR #243 | 1b, group 3 |
| #212 | Converting a scan again overwrites its earlier results | — | bug | PR #228 | 1b, group 3 |
| #213 | Queue: a read-only folder hangs the run | — | bug | PR #242 | 1b, group 3 |
| #214 | Convert Selected Frames names frames by tick order | — | bug | PR #244 | 1b, group 3 |
| #215 | Noise reduction fails with a curly bracket in a name | — | bug | PR #225 | 1b, group 2 |
| #216 | Scan Jobs: one unwritable batch folder stops the run | — | bug | PR #234 | 1b, group 2 |
| #218 | Calibration's Save darktable XMP preset always fails | — | bug | PR #235 | 1b, group 1 |
| #219 | A name containing & shows as a blank row | — | bug | PR #229 | 1b, group 3 |
| #220 | Library thumbnails can show another file's picture | — | bug | PR #221 | 1b, group 1 |
| #246 | AGENTS.md file tree lists the startup checks and the loading overlay | — | docs | PR #247 | 1, row 14 |
| #248 | CI apt install step retries on failure | — | chore | PR #249 | 1, row 15 |
| #250 | The Model trailer on branch commits is lost when a PR is squash-merged | — | chore | Decision pending (Luz decides) | 0 |
| #251 | GUI redesign tracker: four workspaces, a Jobs drawer and shareable themes | — | feature | Tracker | 5 |
| #252 | Redesign decision record: workspaces, theme files and layout options | Redesign decisions | docs | PR #278 | 5 |
| #253 | Wireframes of the four workspaces and the signature look | Redesign decisions | docs | PR #279 | 5 |
| #254 | Tests find controls by name and role, not internal widget names | Redesign foundation | chore | Not started | 5 |
| #255 | One way to show progress, errors and confirmations, from shared controls | Redesign foundation | feature | Not started | 5 |
| #256 | Theme engine: switch the whole look live, with a safe fallback | Redesign foundation | feature | Draft PR #280 (part of it) | 5 |
| #257 | Four workspaces, a Jobs button and a status bar in the main window | Shell and signature look | feature | Not started | 5 |
| #258 | One workspace layout you can rearrange without losing a control | Shell and signature look | feature | Not started | 5 |
| #259 | Preferences window with Appearance and a theme gallery | Shell and signature look | feature | Not started | 5 |
| #260 | The signature retro-scanner look becomes the default | Shell and signature look | feature | Not started | 5 |
| #261 | Capture: preview, exposures and scanning in the main window | Workspaces | feature | Not started | 5 |
| #262 | Save to… beside Add to Scan Jobs, and no more scans in a temporary folder | Workspaces | feature | Not started | 5 |
| #263 | Measure the film base by dragging a box on the picture | Workspaces | feature | Not started | 5 |
| #264 | Library: browse and compare in one workspace, by mouse or keyboard | Workspaces | feature | Not started | 5 |
| #265 | Develop: filmstrip, picture and tool panel in one workspace | Workspaces | feature | Not started | 5 |
| #266 | Convert with the outside converters from a Develop panel | Workspaces | feature | Not started | 5 |
| #267 | Jobs drawer: batches, preset runs and scan jobs from any workspace | Workspaces | feature | Not started | 5 |
| #268 | Export workspace with real file sizes and one clear Export button | Workspaces | feature | Not started | 5 |
| #269 | A neutral dark studio look | Theme library and sharing | feature | Not started | 5 |
| #270 | A glossy glass-and-sky look | Theme library and sharing | feature | Not started | 5 |
| #271 | A glossy 2000s web look | Theme library and sharing | feature | Not started | 5 |
| #272 | A 90s web-page look | Theme library and sharing | feature | Not started | 5 |
| #273 | Import, export and remove theme files safely | Theme library and sharing | feature | Not started | 5 |
| #274 | Theme editor: duplicate a look and make it your own | Theme library and sharing | feature | Not started | 5 |
| #275 | The app's own icon in the dock and the real version in About | Identity, accessibility and docs | feature | Not started | 5 |
| #276 | Every workspace works by keyboard and screen reader in every built-in look | Identity, accessibility and docs | feature | Not started | 5 |
| #277 | User manual rewritten for the four workspaces and themes | Identity, accessibility and docs | docs | Not started | 5 |
