# Next release: the open issues and the order to work them

**Date:** 2026-12-08 (updated 2026-12-09: #173 and #165 closed; #183 added. Updated
2026-12-14: #176 and #191 closed; the 2026-12-10 bug hunt's 26 bugs and two task-board
issues added in Step 1b. Updated 2026-12-16: #246, #248 and #250 added; the 27
GUI-redesign issues added in Step 5; #183 closed; shared-file notes corrected after Luz's
review. Updated 2026-12-19: River's order decision for the redesign. Updated 2026-12-21:
22 merges, the three review runs, 22 new issues, screen work moved after the workspaces,
Gate G grown to 35, after Luz's second review. Updated 2026-12-27: the eight issues filed
from River's layout decisions of 2026-12-21, #405–#412)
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

That made **99 issues**.

Since 2026-12-16:

- **22 pull requests merged on 2026-12-19:** 19 bug-hunt fixes from Step 1b (all of
  Group 3, nine of Group 1, three of Group 4 and one of Group 2), plus #186, #247 and
  #249. That closed #185, #196, #197, #199–#201, #203–#208, #211–#215, #218–#220, #246
  and #248.
- On 2026-12-19 River decided how the redesign fits with the remaining features (Step 5).
  The features that need a screen now wait for their workspace, in the new **Step 5b**.
- **22 issues were filed:**
  - three housekeeping issues, one per review run: #281, #282 and #303 (Step 1);
  - 19 follow-ups from the reviews: #283–#290, #295–#300, #304, #305 and #313–#315
    (Step 2, except #314, which follows the archive work in Step 4).
- Luz now lands the approved pull requests in **runs**, each rehearsed together on its own
  branch first (Step 1).
- On 2026-12-21 River grew Gate G from 26 to 35 issues, and decided that a new tool that
  only adds a section to the Adjustments panel counts as work with no screen (Step 5).

That made **121 issues**. **94 were still open** on 2026-12-21.

Since 2026-12-21:

- On 2026-12-21 River made four decisions about how the app should work, and six layout
  decisions that follow from them (ADR-0012, decisions 16–21). On 2026-12-27 they were
  filed as **8 issues**:
  - #405 writes them into the redesign's decision record and wireframes (Step 5, R0);
  - #408–#412 are the workspace work they add (Step 5, R3);
  - #406 and #407 are the two real bugs in today's layout. By River's decision 3 they are
    fixed now, not in the redesign (Step 2).
- **The looks come last** (River's decision 2). The workspaces are built with the Native
  and Film Gate looks only; the other looks and theme sharing follow once Capture,
  Develop, Jobs and Export work (Step 5).

That makes **129 issues** in this release. The eight new issues are all open; the open
count of 94 above is from the 2026-12-21 snapshot and is not recounted here.

This page puts all 129 in the order to work them. A bug found along the way becomes one
more open issue the release needs. Add it to the right step when it is filed.

#181, this page's own issue, is not counted. It closes when this page merges.

The statuses below are a snapshot of 2026-12-21; the eight issues filed on 2026-12-27 are
shown as filed. The issues and pull requests are the source of truth.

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
- **Don't merge into `main` while Luz is landing a run.** Luz lands one pull request at a
  time and checks `main` against the run's rehearsal branch after each. A merge in between
  breaks that check. Tell Luz first if something has to merge.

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
   remaining feature is then built straight into the workspace that will hold it (Step 5b).
   Only work with no screen starts before the redesign gate.
6. **Tools count as no screen.** On 2026-12-21 River decided that a new tool that only adds
   a section to the Adjustments panel counts as work with no screen. The redesign moves that
   panel into Develop with the tool code unchanged, so a tool is built once either way.

## At a glance

| Step | What happens | Issues |
|---|---|---|
| 0 | Decisions, no code | 2 (#172, #250), plus #110's licence audit (PR #301, approved) |
| 1 | Land the work already in flight, in three runs | 16 (6 done: #165, #173, #176, #183, #246 and #248), plus the 3 housekeeping issues, one per run |
| 1b | Land the 2026-12-10 bug-hunt fixes | 26 bugs (19 done), plus 2 task-board issues (both closed) |
| 2 | Follow-up bugs | 24 (4 from before, 18 from the reviews, 2 in today's layout) |
| 3 | In-house negative conversion: the parts with no screen | 4 |
| 4 | The remaining tools and engine work with no screen | 7 (6 features and the #314 follow-up) |
| 5 | GUI redesign: four workspaces, a Jobs drawer and shareable themes | 33 (27 filed 2026-12-16, 6 filed 2026-12-27) |
| 5b | Features built straight into their workspace | 11 |
| 6 | Release wrap-up | 1 (#70), plus the release itself |
| | **Total** | **129** |

---

## Step 0: decisions (now; no code)

| Issue | What it decides | Why now | Next action |
|---|---|---|---|
| #172 | The project's name: keep Densilume, or change to Densilium or Lumenosity | A rename is follow-up work that must also close before the release. Deciding now lets it be filed and planned | River decides. Record the decision in an ADR that supersedes ADR-0010. If the name changes, file the rename issue and do it in Step 6 |
| #250 | How `Model:` traceability survives a squash merge | The trailer is lost when a PR is squash-merged, so `main` no longer says which model wrote the change | Luz decides; no PR yet |
| #110 (its licence part) | Whether IT8 profiling through ArgyllCMS can be offered. This is decision D5, the last open point in ADR-0011 | It takes the longest, and the answer may take #110 out of the release | The audit is PR #301. **Luz approved it on 2026-12-21**, with two small corrections to make before it merges, and it lands in Run 3. It went ahead of #108 by decision. Then either co-owner chooses: adopt it under the audit's conditions (the code part of #110 goes to Step 5b), or close #110 as not planned |

The rename itself waits for Step 6. It touches every doc, the About dialog, the installer
and the config paths. Doing it while dozens of other branches are open would conflict
with nearly all of them.

## Step 1: land the work already in flight (16 issues, plus 3 housekeeping issues)

Each pull request needs the other co-owner's approval before it merges. A GitHub review
approval counts, and so does a written instruction naming the pull request.

### The merge order: three runs

Luz lands the approved pull requests in runs. Each run is rehearsed first: its pull requests
are merged together on a rehearsal branch, and the suite, lint and CI run there. Luz then
lands them on `main` one at a time, in order. A run starts only when everything in it is
approved and River has confirmed every commit Luz pushed to River's branches. The open
questions for each run are collected on its housekeeping issue.

| Run | Pull requests, in order | Rehearsal | Then |
|---|---|---|---|
| 1: bug fixes | #198, #222, #226, #238, #239, #245 | `lr281-dsl-run1`, CI green | #281 records the 22 merges of 2026-12-19 and Run 1 in `CHANGELOG.md` and `TASK_BOARD.md` |
| 2: editing tools | #153, then #154 if it is ready; #161 → #162; #163 → #164 | `lr282-dsl-run2` | #282 records Run 2 |
| 3: the rest that is approved | #232, #234, #291, #294, #293, #292, #154 (if it missed Run 2), #278, #301, #182, and #155 if it is ready | not yet | #303 records Run 3 |

Run 1 goes first because #245 changes the Preview window's scan path that every Run 2 tool
plugs into. Run 3's #294, #293, #292, #278 and #182 still have changes requested; any that
isn't approved in time moves to a later run.

After the three runs, in this order: #155 (if it missed Run 3), then #79 and #86, then #166
last. The tool drafts #302 and #307 and the follow-up pull requests #308–#312 (Step 2) land
in a later run once approved.

### Who reviews

**River reviews** Luz's pull requests and confirms the commits Luz pushes to River's
branches. On 2026-12-21 that is:

- the five Run 1 commits listed on #281 (#198, #222, #226, #238, #239);
- the Run 2 commits on #153, #161, #163 and #164;
- `5301c5d` on #154 (adaptive contrast returns RGB at 0 for an RGBA image, which #239
  requires).

**Luz reviews** River's pull requests: every row below that is still open, and every pull
request in Steps 1b, 2, 3 and 4.

Merge in this order:

| Row | Pull request | Closes | What it does for the user | State on 2026-12-21 | Before it merges |
|---|---|---|---|---|---|
| 1 | #174 | #173 (bug) | Saving over an unreadable settings file no longer hangs on a broken link | **Merged 2026-12-09.** #173 is closed | — |
| 2 | #175 | #165 (bug) | Retouch strokes and densitometer points stay with the file they belong to | **Merged 2026-12-09.** #165 is closed | — |
| 3 | #178 | #176 | A loading overlay while the app starts, instead of a frozen window | **Merged 2026-12-10.** #176 is closed | — |
| 3b | #184 | #183 (bug) | Start Scan, Preview and Scan Jobs never use the scanner at the same time | **Merged 2026-12-16.** #183 is closed | — (`needs-scanner`: River's V550 check is in Step 6) |
| 4 | #153 | #82 | Global colour balance, saturation and vibrance | **Approved by Luz.** Run 2, first | River confirms Luz's `780ba61` and `c704fb2` |
| 5 | #154 | #85 | Adaptive contrast: shadow lift, highlight roll-off and local contrast | Stacked on #153's branch. River approved it to join Run 2 after #153. Luz pushed `5301c5d` on 2026-12-21 | River confirms `5301c5d`. After #153 merges, retarget it to `main` with `gh api -X PATCH repos/NRC2021/densilume/pulls/154 -f base=main`. Run 2 if ready, otherwise Run 3 |
| 6 | #155 | #88 | In-house colour-negative conversion | Stacked on #154's branch. **Luz approved `542255b` on 2026-12-10.** It conflicts with #154's branch | After #154 merges, refresh the branch and clear the conflict, retarget it to `main`, check CI, then merge. Landing it unblocks #177, #89, #91, #92 and #94 |
| 7 | #161 | #83 | Selective colour with an affected-area mask | **Approved by Luz.** Run 2 | River confirms Luz's `cdd864a` |
| 8 | #162 | #84 | Colour to grey: black-and-white mix | Stacked on #161's branch. Run 2 | River chose Luz's sky fix (2026-12-21): darken toward each pixel's darkest channel. It goes on the branch first. Retarget it to `main` after #161 merges. Luz's approval |
| 9 | #163 | #80 | Multiple neutral points and black/white-point pipettes | **Approved by Luz.** Run 2 | River confirms Luz's `ef049e0`. River decided (2026-12-21) that after a box move the markers stay on the same spot of the film; that change goes on the branch first |
| 10 | #164 | #81 | Densitometer with pinned before → after readouts | Run 2 | River confirms Luz's `abfd7c2`. The note says a 16-bit file is read at its 8-bit preview values (River, 2026-12-21). After #163 merges: the pipette claims the canvas, and Shift is read from the click |
| 11 | #306 (draft) | #79 | Auto tone. It is coming back after the #167 revert | Draft, opened 2026-12-21 | Ready for review after Run 2, because Run 2 edits the Adjustments panel too. Bring the branch up to date with `main`. Luz's approval |
| 12 | new, from `rc86-dsl` | #86 | Restore faded colour | Branch only, built on #79 and #82 | Open it after #79 merges and bring it up to date with `main`. Luz's approval |
| 13 | #166 | #87 | Beginner/Expert mode, with numeric entry for every control | **Changes requested** by Luz on 2026-12-20 (three points) | Merge it last, after #154, #155, #79 and #86. First fix the three points and add the numeric-row metadata for every tool from rows 4–12. Luz's approval |
| 14 | #247 | #246 | The project guide's file tree lists the startup checks and the loading overlay | **Merged 2026-12-19.** #246 is closed | — |
| 15 | #249 | #248 | CI's package install retries when a package source hiccups | **Merged 2026-12-19.** #248 is closed | — |

Only the stacks and blockers force an order between rows:

- #153 → #154 → #155
- #161 → #162
- #163 → #164
- #79 → #86
- #87 last

**The housekeeping issues.** No open pull request edits `CHANGELOG.md` or `TASK_BOARD.md`
(River's decision of 2026-12-15). After each run lands, its housekeeping pull request adds the
changelog entries and moves the task-board rows to Completed: #281 after Run 1, #282 after
Run 2 and #303 after Run 3. Luz has all three.

## Step 1b: land the 2026-12-10 bug-hunt fixes (26 bugs)

The bug hunt on 2026-12-10 filed 26 bugs. River's side fixed each one on its own
`rc<issue>-dsl` branch, with a regression test that fails on the old code. Every pull
request was assigned to Luz with a review requested. **19 merged on 2026-12-19.** The other
seven are approved and land in Runs 1 and 3 (Step 1).

None of these pull requests edits `CHANGELOG.md` or `TASK_BOARD.md`. Each used to add an
entry to both files at the same place, so almost every merge left the next one conflicting.
On 2026-12-15 River had those edits taken out of the open pull requests and kept for later.
The housekeeping issues in Step 1 add them back, one batch at a time.

**Group 1: independent fixes.**

| Order | Pull request | Closes | What it does for the user | State on 2026-12-21 |
|---|---|---|---|---|
| 1 | #230 | #201 | The Guide's grain step says what its tool does | Merged 2026-12-19 |
| 2 | #221 | #220 | Library thumbnails always show their own file's picture | Merged 2026-12-19 |
| 3 | #231 | #204 | Each Presets menu lists the presets that exist | Merged 2026-12-19 |
| 4 | #226 | #210 | darktable converts scans whose names contain spaces, brackets or quotes. **Also a security fix:** a file name could run shell commands | Approved; Run 1. River converted `Roll $(YEAR).tif` on the real darktable snap on 2026-12-21 and got `Roll $(YEAR).jpg` |
| 5 | #224 | #208 | 16-, 48- and 64-bit outputs keep the scan's dpi | Merged 2026-12-19 |
| 6 | #217 | #207 | A wrong-typed value in settings.json no longer stops the window opening | Merged 2026-12-19 |
| 7 | #227 | #199 | Presets with similar names no longer overwrite each other | Merged 2026-12-19 |
| 8 | #233 | #200 | A damaged settings file or preset no longer crashes the Edit pane or freezes a render | Merged 2026-12-19 |
| 9 | #235 | #218 | Calibration saves a darktable preset that holds the measured Dmin | Merged 2026-12-19 |
| 10 | #223 | #205 | Export keeps a 16-bit positive's depth and never puts an RGB profile on a greyscale one | Merged 2026-12-19 |
| 11 | #232 | #195 | A raw archive of a Preview-window scan keeps the untouched capture | Approved; Run 3 |
| 12 | #239 | #209 | Multi-sampling, dust detection, grain reduction and film looks do what they promise. River chose to correct the `defect_repair`, `grain` and `film_look` v1 ops in place (2026-12-14) | Approved; Run 1 |

**Group 2: Scan Jobs (`jobs.py`).**

| Order | Pull request | Closes | What it does for the user | State on 2026-12-21 |
|---|---|---|---|---|
| 1 | #198 | #193 | Scanning the next strip never overwrites the previous one | Approved; Run 1 |
| 2 | #225 | #215 | Noise reduction works when a folder or file name has a curly bracket | Merged 2026-12-19 |
| 3 | #234 | #216 | One bad batch folder no longer stops a Scan Jobs run, and the summary reports Stop honestly | Approved; Run 3 |

**Group 3: the Convert and Queue panes.** All six merged on 2026-12-19: #229 (#219), #228
(#212), #236 (#206), #244 (#214), #243 (#211) and #242 (#213).

**Group 4: the Edit pane.**

| Order | Pull request | Closes | What it does for the user | State on 2026-12-21 |
|---|---|---|---|---|
| 1 | #222 | #194 | A file opens in Edit looking exactly as it does on disk | Approved; Run 1 |
| 2 | #237 | #196 | 16-bit greyscale files open in Edit with their real tones | Merged 2026-12-19 |
| 3 | #240 | #203 | The Edit pane never shows the previous photo for a file that fails to load | Merged 2026-12-19 |
| 4 | #241 | #197 | Apply Preset to All Files keeps the unsaved changes the pane shows | Merged 2026-12-19 |
| 5 | #238 | #202 | A film look at partial strength keeps its strength when saved. River chose option B (2026-12-21): every look picked from the menu starts at full strength | Approved; Run 1 |

**The task board.** PR #186 merged on 2026-12-19 and closed #185. #189 was closed on
2026-12-15 as its duplicate.

## Step 2: follow-up bugs (24 issues)

These are the bugs the Step 1 work and the reviews turned up. Two people can work them at
once. The split follows the one agreed on #154: Luz takes shared infrastructure, threading
and the render pipeline, and River's side takes the rest. Each follow-up is linked on GitHub
to what blocks it, so it can't start too early.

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
| 1 | #158 (bug) | A scan from the Preview window applies only the six original tools, so the file doesn't match the preview. A colour negative comes out unconverted | Nothing | **PR #245, approved; Run 1.** By River's decision (2026-12-21), saving settings to a capture keeps any tool the window never showed. When it lands, re-check the three reports in Luz's triage comment on #158. River then confirms on the V550 that a scan matches its preview |
| 2 | #159 (cheap feature) | Settings saved by a newer version are called that, not "unreadable" | Nothing | **PR #291, approved; Run 3** |

**The review follow-ups (18 issues).** The 19th, #314, follows the archive work in Step 4, lane D.
Each starts once the issues on its `Blocked by` line
have closed, which for most means once the run holding its blocker has landed. None has an
owner yet except the five with a pull request; the lane rule above decides who takes which.

| Issue | Type | What it fixes | Blocked by | Can start | State on 2026-12-21 |
|---|---|---|---|---|---|
| #283 | bug | Adjusted and multi-pass exposures keep the scan's dpi in their 16-, 48- and 64-bit outputs | #208 (closed) | Now | PR #312 |
| #284 | bug | Export says when it leaves the ICC profile out of a positive | #205 (closed) | Now | PR #310 |
| #286 | bug | Start Scan never overwrites the previous scan when there is no batch name | Nothing | Now | PR #311 |
| #287 | bug | Scan & Archive keeps each scan's minilab and Negative Vibes positive | #212 (closed) | Now | PR #309 |
| #288 | bug | Export stops offering the previous scan after a conversion that produced nothing | #206 (closed) | Now | PR #308 |
| #285 | bug | A scan never overwrites an earlier one whose name differs only in letter case | #193 | After Run 1 | Not started |
| #300 | bug | Loading settings with a partial-strength film look no longer drops the whole file | #158 | After Run 1 | Not started. Related to #166's point 2 |
| #299 | bug | Measuring points never change how a scan is rendered | #158, #81 | After Runs 1 and 2 | Not started |
| #290 | bug | A colour op on a grey file no longer forces a 16-bit save down to 8-bit | #82 | After Run 2 | Not started |
| #295 | performance | Show affected area no longer freezes the window while you adjust | #83 | After Run 2 | Not started |
| #296 | bug | Number fields no longer change a loaded value when they lose focus | #83, #84 | After Run 2 | Not started. The same fault as #166's point 1 |
| #297 | performance | Selective colour at full size uses far less memory | #83 | After Run 2 | Not started |
| #298 | performance | A pipette pick in the Edit pane no longer freezes the window | #80 | After Run 2 | Not started |
| #315 | performance | Adaptive contrast at full size uses far less memory | #85 | After #154 | Not started |
| #289 | bug | A raw archive of a 16-bit greyscale scan records its real picture's fingerprint | #194, #195 | After Runs 1 and 3 | Not started |
| #304 | bug | Presets and archives saved by a newer version are kept and named, never hidden or overwritten | #159 | After Run 3 | Not started |
| #305 | docs | The op-version rule says how to add a parameter to an existing op | #159 | After Run 3 | Not started |
| #313 | bug | Stop lets a multi-pass exposure finish all its passes | #216 | After Run 3 | Not started |

#284, #286, #287 and #288 touch `studio/ui/`, so they are in Gate G (Step 5).

**Today's layout (2 issues, filed 2026-12-27).** River's decision 3 (2026-12-21): only the
real bugs in today's layout are fixed now, and everything else waits for the redesign.
These are the two. Neither has an owner yet; the lane rule above decides who takes which.

| Issue | Type | What it fixes | Blocked by | Can start | State on 2026-12-27 |
|---|---|---|---|---|---|
| #406 | bug | The window fits a laptop screen, and a hidden pane no longer sets its size | Nothing | Now | Not started |
| #407 | bug | Scan, Convert, Export and Calibration scroll, so their bottom controls stay reachable on a laptop screen | Nothing | Now | Not started |

Both will touch `studio/ui/`. Neither has a pull request yet, so Gate G doesn't list them;
Step 5 says how a pull request that starts touching `studio/ui/` joins the gate.

## Step 3: in-house negative conversion, the parts with no screen (4 issues)

The parity plan calls the in-house negative conversion the biggest gap a user sees.
#88 lands in Step 1, and this step finishes the parts that need no new screen. The parts
that do (#89's film-base pipette and #94's Compare view) wait for their workspace, in
Step 5b.

| Order | Issue | What it does for the user | Blocked by | Notes |
|---|---|---|---|---|
| 3a | #91 | Film profile schema v1: inversion profiles and looks that users can create, import and export | #88 | Luz's. Edits `filmprofiles.py` and `studio/profiles/` |
| 3a | #92 | Black-and-white negative and slide modes | #88 | Edits `invert.py` and the conversion tool; it reads the Scan page's Film Type as a suggestion |
| 3b | #93 | Kodachrome slide preset | #91, #92 | |
| 3b | #179 | Pick a selective-colour hue from the picture | #83, #177 | A pick button on the selective-colour tool. Uses #177's helper |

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

## Step 4: the remaining tools and engine work with no screen (7 issues)

These have no screen of their own, so they can run now, before the redesign. The lanes are
drawn so that two lanes rarely edit the same file. Inside a lane, go top to bottom. The
features from the old lanes that need a screen moved to Step 5b on 2026-12-19.

Every new adjustment adds to the op registry (`studio/ops/`) and to the Adjustments
panel. Say so on the issue before starting.

**Lane A: restoration and detail (Adjustments-panel tools).** By River's decision of
2026-12-21 these count as work with no screen.

| Order | Issue | What it does for the user | Blocked by | State on 2026-12-21 |
|---|---|---|---|---|
| 1 | #98 | Sharpening v2: radius, threshold, luminance-only mode, presets | #71 (closed) | Draft PR #307. Its real-pixel 100% view also edits the Edit pane and the Preview window, so it is in Gate G and lands before the redesign |
| 2 | #97 | Grain and noise reduction that keeps edges sharp | #71 (closed) | Draft PR #302. Its engine report waits on #154. In Gate G |
| 3 | #99 | Descreening for printed originals | #71 (closed) | PR #294, changes requested on 2026-12-21: make the step independent of resolution, and run it before Smart Heal |

**Lane C: colour management**

| Order | Issue | What it does for the user | Blocked by | State on 2026-12-21 |
|---|---|---|---|---|
| 1 | #108 | ICC colour transforms in the pipeline: working space, output conversion, rendering intents | #72 (closed) | Luz's. The plan is posted on #108; no code until Luz signs it off. Blocks #109 and #110. Edits `render.py`, `export.py` and `icc.py` |

**Lane D: the archive**

| Order | Issue | What it does for the user | Blocked by | State on 2026-12-21 |
|---|---|---|---|---|
| 1 | #114 | A project, roll and frame store (sqlite3) with migrations | Nothing | PR #292, changes requested on 2026-12-21: `install.sh` must not delete the archive, and an ingest must not lock out readers. Blocks #115 and #314 |
| 2 | #116 | Metadata embedding (EXIF / XMP) in exports | Nothing | PR #293, changes requested on 2026-12-21: a replacing scan records its own time, and multi-pass and split exposures get one. Coordinate its `export.py` edits with #108. Blocks #314 |
| 3 | #314 (bug, a review follow-up) | The archive index shows the scan time of real scans | #114, #116 | Not started. After #292 and #293 |

Lane B (canvas, geometry and output size) has no work without a screen: #95, #100 and #101
are all in Step 5b.

## Step 5: GUI redesign (33 issues)

On 2026-12-16 River approved a total GUI/UI redesign: everything, including the workflow,
is in scope. The app opens straight onto the scanner preview in one main window (never a
pop-up window; on 2026-12-21 River decided that Preferences opens inside it too); the
screens become four workspaces (Capture, Library, Develop and Export), a Jobs drawer and
Preferences, with shareable themes and live layout options. River put the redesign in this release on 2026-12-16, so the release waits
for it.

The 27 issues were filed on 2026-12-16 with the label `gui-redesign`, one `type:` label
each and milestones R0–R5. **#251** is the tracker; the 26 children are #252–#277. On
2026-12-27 six more children were filed from River's layout decisions of 2026-12-21: #405
(R0) and #408–#412 (R3). That makes 33 issues and 32 children.

**It starts only once Gate G has merged.** Gate G is the open issues whose pull requests
touch `studio/ui/`. On 2026-12-16 it was 26 issues: #80, #81, #82, #83, #84, #85, #87, #88,
#158, #183, #193, #196, #197, #200, #202, #203, #204, #206, #211, #212, #213, #214, #216,
#218, #219 and #220. **On 2026-12-21 River added the nine whose pull requests had since
started touching `studio/ui/`:** #79 (PR #306), #97 (PR #302), #98 (PR #307), #159
(PR #291), #195 (PR #232), #284 (PR #310), #286 (PR #311), #287 (PR #309) and #288
(PR #308). Each is already built, and landing it first is cheaper than rebuilding it in a
workspace. That makes **35**; 14 have already closed, so 21 are still open.

The two root issues (#254, #256) carry the gate as 35 individual blocked-by links, and
every later issue inherits it through its own blockers. The two decision issues (#252,
#253) can start right away. #256 has a draft pull request, #280, opened before the gate. It
only adds new files (the theme model and its tests), and the rest waits for the gate. Since
2026-12-27 the theme engine and the new main window (#256–#260) also wait for River's and
then Luz's signatures on the amended ADR-0012 (River, on Luz's review of #413).

#86 also edits the Adjustments panel, but it has no pull request yet, so the gate doesn't
list it. Step 1 merges #87 after it, and #87 is in the gate. Keep to that order, or the
redesign could start before it lands. Add any other pull request that starts touching
`studio/ui/` before the redesign begins to the gate the same way.

**Decided 2026-12-21 (River): the looks come last** (River's decision 2; ADR-0012,
decision 21). The workspaces are built with the Native and Film Gate looks only. The other
looks (#269–#272), the theme gallery (#259), and theme import and editing (#273, #274) are
built after Capture, Develop, Jobs and Export work. Their rows stay where they are below:
#259 keeps its R2 row, but it is built after the R3 workspaces.

**Decided 2026-12-19 (River): how this step fits with Steps 3 and 4.** The redesign shell
comes first, and each remaining feature is then built straight into the workspace that will
hold it, so it is built once. Only work with no screen starts before the redesign gate.
Those features are in Step 5b, and each carries its workspace as a blocked-by link, on its
`Blocked by` line and on GitHub, with one comment on each issue. The tracker (#251) points
here.

**R0: Redesign decisions**

| Issue | What it does | Blocked by | State on 2026-12-21 |
|---|---|---|---|
| #252 | Redesign decision record: workspaces, theme files and layout options | none | PR #278, changes requested on 2026-12-21 (the label map) |
| #253 | Wireframes of the four workspaces and the signature look | none | PR #279. It lands after #278, and only with River's approval of the look recorded on #253 |
| #405 | The redesign record and wireframes carry River's six layout decisions | none | Filed 2026-12-27. Building the redesign, #256–#260 included, waits until River and then Luz sign the amended record and River releases the work |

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
| #263 | Measure the film base by dragging a box on the picture | #261, #265, #89 (so it comes after #89 in Step 5b) |
| #264 | Library: browse and compare in one workspace, by mouse or keyboard | #258 |
| #265 | Develop: filmstrip, picture and tool panel in one workspace | #258 |
| #266 | Convert with the outside converters from a Develop panel | #265, #267 |
| #267 | Jobs drawer: batches, preset runs and scan jobs from any workspace | #257 |
| #268 | Export workspace with real file sizes and one clear Export button | #258 |
| #408 | A scanned frame opens in Develop with its scan settings, and saving a tweak updates its one finished picture | #261, #265 |
| #409 | Undo and redo work in Capture | #261 |
| #410 | Export takes a picture finished in Develop, with its scan as the original | #265, #268 |
| #411 | Export a whole roll's finished pictures in one go | #268, #410 |
| #412 | Scan a whole roll to finished pictures in one run, with optional Auto on every frame | #261, #267, #89, #411 (so it comes after #89 in Step 5b) |

#408–#412 were filed on 2026-12-27 from River's layout decisions of 2026-12-21 (ADR-0012,
decisions 17–20).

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

**Tracker:** #251 (milestone: none; blocked by: none; closes when all 32 children close).

## Step 5b: features built straight into their workspace (11 issues)

By River's decision of 2026-12-19, these wait for the workspace that will hold them (R3 in
Step 5), so each is built once. They come after R3, not before it. Inside a group, go top to
bottom; the groups can run at the same time once their workspace has landed.

| Group | Order | Issue | What it does for the user | Blocked by | Built in |
|---|---|---|---|---|---|
| Capture and Develop | 1 | #89 | Negative conversion v2: film-base pipette, per-roll base lock, the Dmin that Calibration measures, and exposure, contrast and balance in density | #88, #261, #265 | Capture and Develop. Edits `invert.py`; #263 then follows it |
| Capture and Develop | 2 | #95 | Dust and scratch repair v2: size and intensity controls, a mask overlay, include/exclude areas, line scratches | #261, #265 | Capture and Develop's canvas |
| Capture and Develop | 3 | #100 | Rotate, flip, straighten (with automatic skew detection) and crop | #261, #265 | Capture and Develop's canvas. After #95, because both edit the canvas |
| Capture and Develop | 4 | #101 | Output size and scaling: print size, output dpi, scale % | #261 | Capture. Size follows crop, so after #100. `needs-scanner`: River checks it on the V550 |
| Develop | 1 | #109 | Soft-proofing against a printer profile, with a gamut warning | #108, #265 | Develop |
| Capture | 1 | #110 (code) | IT8 scanner profiling through ArgyllCMS | #108, and the co-owners' choice in the audit (Step 0) | Capture's Film base panel, which replaces the Calibration page (ADR-0012). Build it after #261. Close #110 as not planned if the choice is not to offer it |
| Library | 1 | #94 | The Compare view shows the in-house conversion next to the converter outputs | #88, #264 | Library |
| Library | 2 | #115 | A light-table Library: ratings, labels, filters, compare, open in Edit | #114, #264 | Library |
| Library | 3 | #117 | Duplicate detection | #264 | Library. After #115 |
| Export | 1 | #111 | Export formats: rendered 16-bit TIFF, PNG, LAB TIFF, PDF and multi-page TIFF, a web preset | #268 | Export. Coordinate with #108's `export.py` edits |
| Export | 2 | #113 | Printing: contact sheets and n-up layouts | #268 | Export. After #111 |

#110's code step is not yet linked to #261 on GitHub; its own `Blocked by` line names #108.

## Step 6: release wrap-up

1. **The rename**, if #172 chose a new name. It is filed as its own issue, and it must also
   close before the release.
2. **River's QA pass on the real V550:**
   - the `needs-scanner` items (#176, #183, #101, #261, #408, #412);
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
being a blocker. The 33 GUI-redesign issues are not drawn here, and neither are the
workspace links of the Step 5b features or the follow-up bugs' blockers; those are in the
tables of Steps 2, 5 and 5b.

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

These aren't drawn, because no open issue outside Step 5 blocks them and they block nothing
in the graph: #80, #81, #87, #97, #98, #99, #116, #158, #159, #172, #250, #406, #407 and
the bug-hunt bugs still open in Step 1b. #95, #100, #101, #111, #113 and #117 are blocked only by Step 5
workspaces (Step 5b). #70 isn't drawn either: it closes once its child issues have closed.

## Index: all 129 issues (40 open on 2026-12-08, plus #183, the 28 filed by 2026-12-14, #246, #248, #250, the 27 GUI-redesign issues filed 2026-12-16, the 22 filed 2026-12-17 to 2026-12-21 and the 8 filed 2026-12-27)

| Issue | Title | Milestone | Type | Status | Step |
|---|---|---|---|---|---|
| #70 | SilverFast editing parity: tracking issue | — | feature | Tracker | 6 |
| #79 | Automatic tone and colour-cast removal | Tone and colour | feature | Draft PR #306 | 1, row 11 |
| #80 | Multiple neutral points and black/white-point pipettes | Tone and colour | feature | PR #163, approved | 1, row 9 (Run 2) |
| #81 | Densitometer: pinned measurement points | Tone and colour | feature | PR #164 | 1, row 10 (Run 2) |
| #82 | Global colour: colour balance, saturation and vibrance | Tone and colour | feature | PR #153, approved | 1, row 4 (Run 2) |
| #83 | Selective colour correction | Tone and colour | feature | PR #161, approved | 1, row 7 (Run 2) |
| #84 | Colour to grey: selective black-and-white mix | Tone and colour | feature | PR #162 | 1, row 8 (Run 2) |
| #85 | Adaptive contrast | Tone and colour | feature | PR #154 | 1, row 5 (Run 2 or 3) |
| #86 | Faded-colour restoration preset | Tone and colour | feature | Branch `rc86-dsl` | 1, row 12 |
| #87 | Expert mode and the beginner/expert toggle | Tone and colour | feature | PR #166, changes requested | 1, row 13 |
| #88 | In-house colour-negative inversion | Negative conversion | feature | PR #155, approved | 1, row 6 |
| #89 | Negative conversion v2 | Negative conversion | feature | Not started | 5b |
| #91 | Film profile schema v1 | Negative conversion | feature | Not started | 3 |
| #92 | Black-and-white negative and slide modes | Negative conversion | feature | Not started | 3 |
| #93 | Kodachrome slide preset | Negative conversion | feature | Not started | 3 |
| #94 | Compare pane: the in-house conversion | Negative conversion | feature | Not started | 5b |
| #95 | Dust and scratch repair v2 | Restoration and detail | feature | Not started | 5b |
| #97 | Edge-preserving grain and noise reduction | Restoration and detail | feature | Draft PR #302 | 4, lane A |
| #98 | Sharpening v2 | Restoration and detail | feature | Draft PR #307 | 4, lane A |
| #99 | Descreening for printed originals | Restoration and detail | feature | PR #294, changes requested | 4, lane A |
| #100 | Rotate, flip, straighten and crop | Geometry and capture workflow | feature | Not started | 5b |
| #101 | Output size and scaling | Geometry and capture workflow | feature | Not started | 5b |
| #108 | ICC colour transforms in the pipeline | Colour management and output | feature | Plan waits for Luz's sign-off | 4, lane C |
| #109 | Soft-proofing with a printer profile | Colour management and output | feature | Not started | 5b |
| #110 | IT8 scanner profiling via ArgyllCMS | Colour management and output | feature | Audit PR #301, approved; code not started | 0 (audit), 5b (code) |
| #111 | Export formats | Colour management and output | feature | Not started | 5b |
| #113 | Printing: contact sheets and n-up layouts | Colour management and output | feature | Not started | 5b |
| #114 | Project / roll / frame store | Archive and light table | feature | PR #292, changes requested | 4, lane D |
| #115 | Light-table Library | Archive and light table | feature | Not started | 5b |
| #116 | Metadata editing and embedding | Archive and light table | feature | PR #293, changes requested | 4, lane D |
| #117 | Duplicate detection | Archive and light table | feature | Not started | 5b |
| #158 | Preview window scans apply only the six legacy tools | Negative conversion | bug | PR #245, approved | 2 (Run 1) |
| #159 | Tell "saved by a newer version" apart from "corrupt" | — | feature | PR #291, approved | 2 (Run 3) |
| #165 | Queue's Settings File… copies one file's strokes onto every file | — | bug | Closed 2026-12-09 (PR #175) | 1, row 2 |
| #172 | Choose the project's name | — | chore | Decision pending | 0 |
| #173 | Saving over an unreadable settings file hangs on a broken link | — | bug | Closed 2026-12-09 (PR #174) | 1, row 1 |
| #176 | Loading overlay while the app starts | — | feature | Closed 2026-12-10 (PR #178) | 1, row 3 |
| #177 | Tools after the negative conversion measure the raw negative | Negative conversion | bug | Not started | 2, Luz's lane |
| #179 | Pick a selective-colour hue from the picture | Tone and colour | feature | Not started | 3 |
| #180 | Local contrast's venv check | Tone and colour | bug | Not started | 2, Luz's lane |
| #183 | Start Scan can run at the same time as a Scan Jobs run | — | bug | Closed 2026-12-16 (PR #184) | 1, row 3b |
| #185 | Task board: record #144, #156, #165 and #173 as completed | — | docs | Closed 2026-12-19 (PR #186) | 1b |
| #189 | Task board: move the merged #144 and #173 fixes to Completed | — | docs | Closed 2026-12-15 as a duplicate of #185; PR #190 closed | 1b |
| #193 | Scanning another strip overwrites the previous strip's files | — | bug | PR #198, approved | 1b, group 2 (Run 1) |
| #194 | Edit applies saved settings again to a file that already has them | — | bug | PR #222, approved | 1b, group 4 (Run 1) |
| #195 | Raw archive of a Preview-window scan keeps the adjusted copy | — | bug | PR #232, approved | 1b, group 1 (Run 3) |
| #196 | 16-bit greyscale files open white in Edit | — | bug | Closed 2026-12-19 (PR #237) | 1b, group 4 |
| #197 | Apply Preset to All Files leaves out unsaved changes | — | bug | Closed 2026-12-19 (PR #241) | 1b, group 4 |
| #199 | Two presets with similar names overwrite each other | — | bug | Closed 2026-12-19 (PR #227) | 1b, group 1 |
| #200 | A damaged settings file or preset can crash the Edit pane | — | bug | Closed 2026-12-19 (PR #233) | 1b, group 1 |
| #201 | The Guide's grain step says to add grain | — | bug | Closed 2026-12-19 (PR #230) | 1b, group 1 |
| #202 | A film look at partial strength is saved at full strength | — | bug | PR #238, approved | 1b, group 4 (Run 1) |
| #203 | The Edit pane keeps showing the previous photo after a failed load | — | bug | Closed 2026-12-19 (PR #240) | 1b, group 4 |
| #204 | The Edit pane's Presets menu misses presets saved elsewhere | — | bug | Closed 2026-12-19 (PR #231) | 1b, group 1 |
| #205 | Export cuts a 16-bit positive to 8-bit | — | bug | Closed 2026-12-19 (PR #223) | 1b, group 1 |
| #206 | Export archives the wrong original scan | — | bug | Closed 2026-12-19 (PR #236) | 1b, group 3 |
| #207 | One wrong-typed value in settings.json stops the window opening | — | bug | Closed 2026-12-19 (PR #217) | 1b, group 1 |
| #208 | 16-, 48- and 64-bit output files lose the scan's dpi | — | bug | Closed 2026-12-19 (PR #224) | 1b, group 1 |
| #209 | Multi-sampling, dust detection and grain reduction at 0 | — | bug | PR #239, approved | 1b, group 1 (Run 1) |
| #210 | darktable fails on scans whose names contain spaces or brackets | — | bug | PR #226, approved | 1b, group 1 (Run 1) |
| #211 | Convert says Done before every converter finishes | — | bug | Closed 2026-12-19 (PR #243) | 1b, group 3 |
| #212 | Converting a scan again overwrites its earlier results | — | bug | Closed 2026-12-19 (PR #228) | 1b, group 3 |
| #213 | Queue: a read-only folder hangs the run | — | bug | Closed 2026-12-19 (PR #242) | 1b, group 3 |
| #214 | Convert Selected Frames names frames by tick order | — | bug | Closed 2026-12-19 (PR #244) | 1b, group 3 |
| #215 | Noise reduction fails with a curly bracket in a name | — | bug | Closed 2026-12-19 (PR #225) | 1b, group 2 |
| #216 | Scan Jobs: one unwritable batch folder stops the run | — | bug | PR #234, approved | 1b, group 2 (Run 3) |
| #218 | Calibration's Save darktable XMP preset always fails | — | bug | Closed 2026-12-19 (PR #235) | 1b, group 1 |
| #219 | A name containing & shows as a blank row | — | bug | Closed 2026-12-19 (PR #229) | 1b, group 3 |
| #220 | Library thumbnails can show another file's picture | — | bug | Closed 2026-12-19 (PR #221) | 1b, group 1 |
| #246 | AGENTS.md file tree lists the startup checks and the loading overlay | — | docs | Closed 2026-12-19 (PR #247) | 1, row 14 |
| #248 | CI apt install step retries on failure | — | chore | Closed 2026-12-19 (PR #249) | 1, row 15 |
| #250 | The Model trailer on branch commits is lost when a PR is squash-merged | — | chore | Decision pending (Luz decides) | 0 |
| #251 | GUI redesign tracker: four workspaces, a Jobs drawer and shareable themes | — | feature | Tracker | 5 |
| #252 | Redesign decision record: workspaces, theme files and layout options | Redesign decisions | docs | PR #278, changes requested | 5 |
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
| #281 | Changelog and task board: record the merged bug-fix batch | — | docs | Waits for Run 1 | 1, after Run 1 |
| #282 | Changelog and task board: record the merged editing-tool batch | — | docs | Waits for Run 2 | 1, after Run 2 |
| #283 | Adjusted and multi-pass exposures keep the scan's dpi in their 16-, 48- and 64-bit outputs | — | bug | PR #312 | 2 |
| #284 | Export says when it leaves the ICC profile out of a positive | — | bug | PR #310 | 2 |
| #285 | A scan never overwrites an earlier one whose name differs only in letter case | — | bug | Not started | 2 |
| #286 | Start Scan never overwrites the previous scan when there is no batch name | — | bug | PR #311 | 2 |
| #287 | Scan & Archive keeps each scan's minilab and Negative Vibes positive | — | bug | PR #309 | 2 |
| #288 | Export stops offering the previous scan after a conversion that produced nothing | — | bug | PR #308 | 2 |
| #289 | A raw archive of a 16-bit greyscale scan records its real picture's fingerprint | — | bug | Not started | 2 |
| #290 | A colour op on a grey file no longer forces a 16-bit save down to 8-bit | — | bug | Not started | 2 |
| #295 | Show affected area no longer freezes the window while you adjust | — | performance | Not started | 2 |
| #296 | Number fields no longer change a loaded value when they lose focus | — | bug | Not started | 2 |
| #297 | Selective colour at full size uses far less memory | — | performance | Not started | 2 |
| #298 | A pipette pick in the Edit pane no longer freezes the window | — | performance | Not started | 2 |
| #299 | Measuring points never change how a scan is rendered | — | bug | Not started | 2 |
| #300 | Loading settings with a partial-strength film look no longer drops the whole file | — | bug | Not started | 2 |
| #303 | Changelog and task board: record the Run 3 batch | — | docs | Waits for Run 3 | 1, after Run 3 |
| #304 | Presets and archives saved by a newer version are kept and named, never hidden or overwritten | — | bug | Not started | 2 |
| #305 | The op-version rule says how to add a parameter to an existing op | — | docs | Not started | 2 |
| #313 | Stop lets a multi-pass exposure finish all its passes | — | bug | Not started | 2 |
| #314 | The archive index shows the scan time of real scans | — | bug | Not started | 4, lane D 3 |
| #315 | Adaptive contrast at full size uses far less memory | — | performance | Not started | 2 |
| #405 | The redesign record and wireframes carry River's six layout decisions | Redesign decisions | docs | Branch `rc405-dsl` | 5 |
| #406 | The window fits a laptop screen, and a hidden pane no longer sets its size | — | bug | Not started | 2, today's layout |
| #407 | Scan, Convert, Export and Calibration scroll, so their bottom controls stay reachable on a laptop screen | — | bug | Not started | 2, today's layout |
| #408 | A scanned frame opens in Develop with its scan settings, and saving a tweak updates its one finished picture | Workspaces | feature | Not started | 5 |
| #409 | Undo and redo work in Capture | Workspaces | feature | Not started | 5 |
| #410 | Export takes a picture finished in Develop, with its scan as the original | Workspaces | feature | Not started | 5 |
| #411 | Export a whole roll's finished pictures in one go | Workspaces | feature | Not started | 5 |
| #412 | Scan a whole roll to finished pictures in one run, with optional Auto on every frame | Workspaces | feature | Not started | 5 |
