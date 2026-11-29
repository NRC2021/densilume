# Plan: Fix Issue #11 — right-click "Open With" launch crash

**Issue:** https://github.com/NRC2021/pickle-negatives/issues/11
**Investigation:** [`issue-11-right-click-launch-crash-investigation.md`](issue-11-right-click-launch-crash-investigation.md)
**Planner:** Big Pickle (planner session), 2026-11-29 · **Scale:** small — one lane, two blocks

---

## Goal

Make Pickle Negatives Studio launch successfully when a TIFF is opened from
the file manager (right-click → Open With), by declaring
`Gio.ApplicationFlags.HANDLES_OPEN` and routing opened TIFFs into the
existing Convert/Queue workflow. Also fix the swallowed exit code in the
`python3 -m studio` path so launch failures are never silent again.

## Constraints + conventions

> **Retired (2026-11-29, issue #13):** the GitHub auth fallback below
> (classic PAT from the remote URL) is no longer needed — and no longer
> possible, since the `origin` remote is de-tokenized. The default
> fine-grained PAT now covers all issue/PR operations. The note is kept
> as a historical record of the #11 orchestration.

- **Hard constraints (project AGENTS.md):** no sudo, no pip, no VueScan, no
  reverse engineering, originals never modified. Nothing in this plan needs
  any of them.
- **Commits:** author as `Big Pickle <big-pickle@localhost>`, message format
  `fix: …` / `docs: …`. Always invoke git as
  `PATH="$HOME/.local/bin:$PATH" git …`.
- **Environment:** Ubuntu 26.04.1, Python 3.14.4, GTK 4.22.4, Wayland
  display available (`WAYLAND_DISPLAY=wayland-0`) — GUI verify commands work
  on this host as written. **Never launch two instances simultaneously**
  (they race to register the `org.picklenegatives.Studio` D-Bus name; see
  investigation doc, "Hypotheses ruled out").
- **Host-specific vfunc signature (empirically verified):**
  `do_open(self, files, n_files, hint)`. Do **not** write
  `do_open(self, files, hint)` — it raises `TypeError` on this PyGObject
  build. If in doubt, re-run the probe in Appendix A.
- **GitHub auth:** the default `gh` token (fine-grained PAT) can create/edit
  issues and comments but **cannot** create labels or touch repo labels,
  and may not open PRs. Fallback that is known to work for full repo access:
  the classic PAT embedded in the git remote. Use it without echoing it:
  `TOKEN=$(git config --get remote.origin.url | sed -n 's#.*://[^:]*:\([^@]*\)@.*#\1#p')`
  then prefix commands with `GH_TOKEN="$TOKEN"`.
- **Files off-limits to everyone:** `studio/adapters/base.py`,
  `research/**`, `docs/decisions/**` (existing policy), and every file not
  named in a block's Scope.

## Blocks

### Block A — code fix: handle files opened via "Open With"

- **ID + title:** A — `HANDLES_OPEN` + `do_open` routing + exit-code fix
- **Goal:** The app survives launch-with-file and routes opened TIFFs into
  the workflow; the module entry point propagates exit codes.
- **Context:** Root cause and evidence are in the investigation doc. The
  three facts you must not re-derive: the vfunc signature on this host is
  `(files, n_files, hint)`; with files present GApplication emits `open`
  *instead of* `activate` (so `do_open` must create the window itself);
  `ConvertPage.set_input_path(path)` (convert_page.py:125) and
  `QueuePage._add_to_queue(path)` (queue_page.py:157) already exist and are
  the routing targets.
- **Scope:** create branch `fix/issue-11-open-with` (worktree optional —
  this is a single-lane plan). Edit **only** `studio/main.py`,
  `studio/ui/window.py`, `studio/__main__.py`. All other files off-limits.
- **Steps:**
  1. `studio/main.py` — in `StudioApp.__init__`, change
     `flags=Gio.ApplicationFlags.FLAGS_NONE` →
     `flags=Gio.ApplicationFlags.HANDLES_OPEN`.
  2. `studio/main.py` — replace the body of `do_activate` and add two
     members so window creation is shared (with files, `open` fires instead
     of `activate`):

     ```python
     def _ensure_window(self):
         """Create the window on first use. Shared by activate and open."""
         if self._window is None:
             self._window = StudioWindow(application=self)
         return self._window

     def do_activate(self):
         """Called when the application is activated (no files)."""
         self._ensure_window().present()

     def do_open(self, files, n_files, hint):
         """Called when files are opened via the file manager (`%F`).

         With files present GApplication emits ``open`` instead of
         ``activate``, so this method must create and present the window.
         This PyGObject build passes the file count as a separate argument.
         """
         window = self._ensure_window()
         window.present()
         paths = [f.get_path() for f in files if f.get_path() is not None]
         window.handle_opened_files(paths)
     ```

  3. `studio/ui/window.py` — add `from pathlib import Path` to the imports,
     then append this public method to the "Cross-page communication"
     section (after `on_compare_selection_changed`):

     ```python
     def handle_opened_files(self, paths):
         """Route files opened via the file manager ("Open With").

         TIFF files only. A single TIFF feeds the Convert page (same path
         as a completed scan, so Export has the original); several TIFFs
         feed the Queue page. Returns the number of files routed.
         """
         tiffs = [p for p in paths if Path(p).suffix.lower() in (".tif", ".tiff")]
         if not tiffs:
             return 0

         if len(tiffs) == 1:
             path = tiffs[0]
             self._last_scan_path = path
             self._pages["convert"].set_input_path(path)
             self._list_box.select_row(self._nav_rows["convert"])
         else:
             for path in tiffs:
                 self._pages["queue"]._add_to_queue(path)
             self._list_box.select_row(self._nav_rows["queue"])
         return len(tiffs)
     ```

     (`select_row` triggers the existing `_on_nav_selected` handler, which
     switches the stack page and keeps the sidebar in sync — one mechanism,
     no new wiring.)
  4. `studio/__main__.py` — propagate the exit code:

     ```python
     """Entry point: python -m studio"""

     import sys

     from .main import main

     if __name__ == "__main__":
         sys.exit(main())
     ```

  5. **Temporary debug aid:** add `print(f"[debug] open routes: {paths}")`
     as the first line of `handle_opened_files`. You will remove it in
     step 7.
- **Verify (run each sequentially — never two GUI instances at once). From
  the repo root, a display is live:**

  | # | Command | Expected |
  |---|---------|----------|
  | V1 | `timeout 8 /home/river/.local/bin/pickle-negatives-studio ~/Downloads/Test.tiff; echo $?` | exit **124** (window stayed up); **no** `GLib-GIO-CRITICAL`; debug line shows the TIFF routed to Convert |
  | V2 | `timeout 8 /home/river/.local/bin/pickle-negatives-studio ~/Downloads/Test.tiff /home/river/Pictures/film-scans/default.tiff; echo $?` | exit **124**; debug line shows both TIFFs routed to Queue |
  | V3 | `timeout 5 python3 -m studio; echo $?` | exit **124**; window opens on Scan page (no regression) |
  | V4 | `timeout 8 python3 -m studio ~/Downloads/Test.tiff; echo $?` | exit **124** (pre-fix this was 0 with a critical) |
  | V5 | `PATH="$HOME/.local/bin:$PATH" git diff` | contains no `print(` debug lines (see step 7) |

  Step 7: remove the debug `print`, re-run V1 (expect the same result minus
  the debug line), then commit:
  `PATH="$HOME/.local/bin:$PATH" git add studio/main.py studio/ui/window.py studio/__main__.py`
  and commit as `Big Pickle <big-pickle@localhost>` with message
  `fix: handle files opened via file manager right-click Open With (#11)`.
  Push the branch (the remote embeds credentials):
  `PATH="$HOME/.local/bin:$PATH" git push -u origin fix/issue-11-open-with`.
- **Done:** V1–V5 all pass; branch pushed; working tree clean.
- **Depends on:** none.

### Block B — documentation, board, PR, issue closure

- **ID + title:** B — CHANGELOG + TASK_BOARD + testing docs + close #11
- **Goal:** Record the fix per project conventions and close the GitHub
  issue with evidence, via a PR merged to `main`.
- **Context:** Block A's branch `fix/issue-11-open-with` passed its verify
  matrix. The task board already carries the BUG-11 row (added when the
  issue was filed); this block moves it to Completed. GitHub auth note in
  "Constraints + conventions" above (use `GH_TOKEN="$TOKEN"` fallback for
  label/PR operations if the default token 403s).
- **Scope:** edit **only** `CHANGELOG.md`, `TASK_BOARD.md`, `AGENTS.md`
  (Testing section only). No code files.
- **Steps:**
  1. `CHANGELOG.md` — insert above `## [0.0.1] — 2026-11-29`:

     ```markdown
     ## [Unreleased]

     ### Fixed

     - **Right-click "Open With" launch crash** (GitHub #11): the app exited
       before any window appeared when a TIFF was opened from the file
       manager. The application now declares `HANDLES_OPEN`, presents the
       window, and routes opened TIFFs into the workflow — a single TIFF
       becomes the Convert page input, several TIFFs populate the Queue
       page.
     - `python3 -m studio` now propagates the application exit code
       instead of always exiting 0.
     ```

  2. `TASK_BOARD.md` — move the BUG-11 row from "In progress" to
     "Completed" with notes:
     `Fixed via `fix/issue-11-open-with` — HANDLES_OPEN + do_open routing; verified V1–V5 (2026-11-29)`.
  3. `AGENTS.md` — in the Testing section, after the "Test the GUI" block
     (`timeout 5 python3 -m studio`) and before "Test scanner detection",
     add:

     ````markdown
     Test file-manager "Open With" (right-click regression, must stay up
     until the timeout kills it — exit 124 — with no GLib-GIO-CRITICAL):
     ```bash
     timeout 8 ~/.local/bin/pickle-negatives-studio ~/Downloads/Test.tiff
     ```
     ````

  4. Commit on the same branch:
     `docs: changelog, task board and testing notes for issue #11`,
     then push.
  5. Open the PR (fall back to `GH_TOKEN="$TOKEN"` if the default token
     403s):
     `gh pr create --repo NRC2021/pickle-negatives --base main --head fix/issue-11-open-with --title 'fix: resolve right-click Open With launch crash (#11)' --body 'Closes #11. Root cause, evidence and verify matrix: docs/plans/issue-11-right-click-launch-crash-investigation.md and docs/plans/issue-11-right-click-launch-crash-fix.md. All verify commands V1–V5 pass.'`
  6. Merge the PR (`gh pr merge … --merge`), delete the branch if offered.
  7. Close the loop on the issue — post the verification transcript as a
     comment and close:
     `gh issue close 11 --repo NRC2021/pickle-negatives --comment "Fixed and merged via PR to main. V1–V5 all pass: single-TIFF open routes to Convert, multi-TIFF routes to Queue, plain launch unchanged, no GLib-GIO-CRITICAL, module path propagates exit codes."`
     (The issue may auto-close from the PR's `Closes #11`; the explicit
     close with comment is idempotent — check the state first with
     `gh issue view 11`.)
- **Verify:**

  | # | Command | Expected |
  |---|---------|----------|
  | V6 | `gh pr view fix/issue-11-open-with --repo NRC2021/pickle-negatives --json state,merged --jq '.state + " " + (.merged|tostring)'` | `MERGED true` |
  | V7 | `gh issue view 11 --repo NRC2021/pickle-negatives --json state --jq .state` | `CLOSED` |
  | V8 | `PATH="$HOME/.local/bin:$PATH" git status --short` on `main` after pulling | clean |
- **Done:** V6–V8 pass; CHANGELOG/TASK_BOARD/AGENTS updated on `main`.
- **Depends on:** A.

## Dependency graph

```
A (code fix) ──► B (docs, PR, closure)
```

Single lane; no parallelism available (B needs A's verified branch). No two
blocks touch the same file.

## Merge intent

One branch, sequential commits (`fix: …` then `docs: …`), merged to `main`
as a single PR by the orchestrator after V1–V5 pass. Integration points:
`main.py` ↔ `window.py` (`handle_opened_files` is the only new cross-file
contract; its signature and behavior are pinned in Block A step 3). If any
verify command fails, stop — do not improvise fixes outside this plan;
escalate back to a planner session with the failing transcript.

## Acceptance criteria

1. Right-click a `.tiff` → Open With Pickle Negatives Studio: window
   appears, no `GLib-GIO-CRITICAL`, the TIFF is the Convert page input.
2. Multiple TIFFs: window appears on the Queue page with all files queued.
3. Plain launch (no arguments) unchanged: window opens on the Scan page.
4. `python3 -m studio` propagates real exit codes (no more silent 0).
5. No debug prints in the merged diff.
6. `CHANGELOG.md`, `TASK_BOARD.md`, `AGENTS.md` updated; PR merged; issue
   #11 closed with the passing verification attached.
7. All hard constraints respected (no sudo, pip, VueScan, reverse
   engineering — none are needed).

## Appendix A — probe (re-run if the do_open signature is ever doubted)

```python
#!/usr/bin/env python3
import sys, gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import Adw, Gio

class ProbeApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id="org.picklenegatives.HandlesOpenProbe",
                         flags=Gio.ApplicationFlags.HANDLES_OPEN)
    def do_open(self, *args):
        print(f"do_open called with {len(args)} args: "
              f"{[type(a).__name__ for a in args]}", flush=True)
        print(f"  file: {args[0][0].get_path()}", flush=True)
        self.quit()

sys.exit(ProbeApp().run(sys.argv))
```

```console
$ timeout 8 python3 probe.py ~/Downloads/Test.tiff
do_open called with 3 args: ['list', 'int', 'str']
  file: /home/river/Downloads/Test.tiff
```
