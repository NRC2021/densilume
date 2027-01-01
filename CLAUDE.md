# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

**Lumenosity**: a GTK4/libadwaita desktop app (Python 3 + PyGObject) for scanning,
converting, adjusting, comparing and archiving film on Linux (Ubuntu 26.04). It drives an
Epson Perfection V550 through SANE (`scanimage`, `epkowa` backend), wraps five external
negative converters (NegPy, darktable `negadoctor`, Negative Vibes, minilab, FilmScanKit)
as swappable adapters, and (since ADR-0009) has its own adjustment engine in a
SilverFast-style preview window. It was called Densilume Studio until River renamed it
(2026-12-24, #172; decision record ADR-0013, #418). The name you see is Lumenosity and the
command you type is `lumenosity` (#419). The internal names are Lumenosity too (#420): the
app id `io.github.nrc2021.Lumenosity`, the `~/.config/lumenosity/`, `~/.cache/lumenosity/`
and `~/.local/share/lumenosity/` folders, the `.lumenosity.json` sidecars and the
`lumenosity.…/1` format ids. Files saved under the old names are read forever and never
written (`studio/legacy_names.py`). The repository `NRC2021/densilume` keeps its name for now.

- Current release **1.1.2** (2026-11-30). The next release has no number yet: it is cut
  only when every open GitHub Issue is closed. A release means a CHANGELOG entry, a git tag,
  a GitHub release published for that tag, and the version changed in its one place,
  `studio/version.py` (the About dialog and `install.sh` read it). The docs that state the
  current version (`AGENTS.md`, `CLAUDE.md`) are still updated by hand.
- **Active effort: SilverFast editing parity.** Gap analysis and phased plan:
  `docs/plans/silverfast-parity.md`. It is governed by `ADR-0011` (accepted 2026-11-30),
  which authorizes an in-house editing and inversion engine. The work is split into
  GitHub Issues #71–#117, under tracking issue #70 (label `silverfast-parity`, one GitHub
  milestone per phase). Pick up an issue only once every issue in its "Blocked by" list is
  closed.

## Where the truth lives

- `AGENTS.md`: hard constraints, tool locations, roles. Claude Code does not load it on its
  own, so read it. Older docs name agent personas (Dmax, Bulk Loader). They are retired,
  and wherever those docs ask for a persona's approval, read it as the co-owners'.
- **The project has two human co-owners, River and Luz.** They are two different people
  with equal authority, even though older docs write "River / Luz" as if they were one.
  River (`NRC2021`, whose account holds the repo) is the **CEO and QA tester**: the
  business-logic lead, and the one who tries finished work in the running app. Ask River
  about product behaviour, scope, priorities and workflow. Luz (`LRobles917`) is the
  **CSE (Chief Software Engineer)**: the code lead. Ask Luz about architecture,
  implementation, tests and tooling. Either may decide anything; this only tells you who
  to ask first. See `AGENTS.md` → The co-owners. When you give River options to choose
  from, say what each one does and list its pros and cons (same section).
- `TASK_BOARD.md`, `CHANGELOG.md` (Keep a Changelog; new work goes under `[Unreleased]`).
- `docs/decisions/ADR-*.md` (numbered; scope changes need one) and `docs/plans/` (one plan
  per round).
- `docs/USER_MANUAL.md` quotes UI strings verbatim. Update it when you change a label.
- `research/*.md` is a cited research record (RES-01…07). `research/combined_feature_baseline.md`
  (RES-07) holds the per-feature HAVE/PARTIAL/MISSING triage with code references.
- **Stale, do not follow:** `ARCHITECTURE.md`, `docs/standards.md` and `spec/` describe a
  Rust workspace that was never built (parked by ADR-0003). The as-built architecture is below.

## Commands

Run from the repo root with **system `python3`**, which has PIL and PyGObject. The filmscan venv
(`~/.venvs/filmscan/bin/python`) has numpy/cv2/tifffile/pytest but **no PyGObject**.

```bash
python3 -m studio                                   # launch (or ~/.local/bin/lumenosity once installed)
python3 -m unittest discover -s tests -v            # full suite (~400 tests); GUI tests need a display
xvfb-run -a python3 -m unittest discover -s tests -v   # headless, exactly as CI runs it
python3 -m unittest tests.test_adjust -v            # one module
python3 -m unittest tests.test_adjust.LevelsTests.test_identity_at_defaults -v   # one test
~/.venvs/filmscan/bin/python -m pytest tests/ -q    # venv run: GTK tests skip by design
scripts/install_ruff.sh                             # one-time: pinned ruff to ~/.local/bin (no pip, no sudo)
scripts/lint.sh                                     # CI's lint rules (ruff check --select E9,F401,F821,F823)
./install.sh / ./uninstall.sh                       # user-local install to ~/.local (no sudo)
```

Smoke checks that count as pass/fail (from AGENTS.md):
- `timeout 5 python3 -m studio`: exit 124 (the app stayed up) and no `GLib-GIO-CRITICAL`.
- `timeout 8 ~/.local/bin/lumenosity ~/Downloads/Test.tiff`: same; this is the "Open With" regression.
- `python3 tests/integration_recovery.py`: adapter recovery against the shared `~/Downloads/Test.tiff`.

CI (`.github/workflows/ci.yml`, ubuntu-latest): apt-installs PIL + GTK4 + Adw, checks imports,
runs ruff, then runs unittest under `xvfb-run` with `GTK_A11Y=none`.

On a non-Linux checkout (such as a Windows worktree) GTK, SANE and the converters are absent.
Only the pure-module tests (`test_adjust`, `test_framedetect`, `test_filmprofiles`, `test_icc`, …)
can run there, and only once Pillow is importable.

## Architecture (as built)

### Process and dependency model: read this before adding any image math

Code runs at three levels, and the boundaries between them are hard rules:

1. **App process** (`studio/`): stdlib + PIL (including `PIL.ImageCms`) + PyGObject only.
   No numpy, and no pip installs (hard constraint).
2. **Venv subprocesses** (`studio/*_venv_script.py`): numpy/cv2/tifffile work runs as a
   *subprocess* under `~/.venvs/filmscan/bin/python`. Each wrapper module (`depth.py`,
   `hdr.py`, `inpaint.py`) owns its `VENV_PYTHON` path, a cached `available()`/`venv_available()`
   import probe, a timeout, and either a pure-PIL fallback or a graceful failure result. Venv
   scripts never import `studio`, and `studio` never imports venv packages. They exchange
   TIFF files plus argv/stdout. New numeric features should follow this pattern.
3. **External converters** (`studio/adapters/`): black-box CLI tools under
   `~/.local/opt/lumenosity/` or, from before #420, `~/.local/opt/densilume/` (looked up
   path by path, new folder first), called through `BaseAdapter.convert()` (contract in
   `adapters/base.py`; do not change it without review). Each returns a `ConversionResult`
   and writes `<adapter>_manifest.json` (tool version, command, exit code, output hashes,
   stats). That manifest is required by ADR-0005. `adapters/recovery.py:run_with_recovery`
   adds fatal/retryable classification and backoff; `get_all_adapters()` lists all five.

### Workflow and panes

The pipeline is Scan → (Preview window) → Convert → Compare → Export. Queue is batch Convert,
Library browses a folder, and Calibration measures film-base Dmin into a darktable XMP.
Pages never import each other. `StudioWindow` (`ui/window.py`) passes results between them
through `on_scan_complete` → Convert, `on_convert_complete` → Compare, and
`on_compare_selection_changed` → Export. One `Settings` object is shared by every page.
"Open With" (`handle_opened_files`) routes one TIFF to Convert and several to Queue.

Threading: long work runs in `threading.Thread(daemon=True)`, and every UI update goes back
through `GLib.idle_add`. Stop is cooperative: it takes effect between items, and the item
already running always finishes. Keep that "honest stop" wording.

### Key modules

| Module | Role |
|---|---|
| `acquire.py` | Builds `scanimage` commands; V550 detection; `preview_scan` (fast/detailed/ultra), `scan_frame` (mm box), `scan_frames` (batch, passes, `stop_check`, per-frame failure isolation) |
| `framedetect.py` | Pure-PIL strip→photo detection (v3), mm-aware via `dpi`, sensitivity 0–100; `extract_frame` crops from the original into a new TIFF |
| `hdr.py` | Multi-pass align (cv2 ECC in venv; PIL translation fallback) and exposure-fusion merge |
| `depth.py` | 8→16/48/64-bit **upconversion** of output files, labelled as such |
| `adjust.py` / `filmprofiles.py` | Pure-PIL primitives (histogram, levels, USM, median grain, Smart Heal, WB gains) and the creative film looks: the 8 shipped ones are data in `studio/profiles/*.json`, read once at import (#91) |
| `profile_schema.py` / `profile_files.py` | Film profile files `lumenosity.profile/1` (also reads `densilume.profile/1`, #420): kinds `look` and `inversion`, mandatory `note`, own `version` and `contributor`; the photographer's own in `~/.config/lumenosity/profiles/`, with import and export. The schema module imports no op (`filmprofiles` and `ops/film_look.py` need it); a user id starts with `user-`, a shipped one never does (#91) |
| `inpaint.py` | Telea inpainting via venv for substantial Smart Heal masks |
| `denoise.py` / `denoise_venv_script.py` | `noise_reduction` op engine: OpenCV non-local means in the venv with an edge-detail blend; cached, off-GTK-thread `check()` probe that runs the real calls (a fourth startup check); labelled median-filter fallback with a reason (#97) |
| `recipe.py` | Edit recipe schema `lumenosity.recipe/1` (also reads `densilume.recipe/1`; the hash is still worked out with the old id, #420): `Recipe`, `load`/`save` (`.json` only, atomic), `source_from_file`, `exposure_to_recipe` (#71) |
| `ops/` | Op registry: `CANONICAL_ORDER`, `REGISTRY`, `validate_op`, `apply_ops`; one module per versioned op wrapping `adjust`/`filmprofiles` |
| `ops/retouch.py` | The `retouch` op: clone/heal brush strokes stored in the recipe and replayed byte-identically; native op with a custom `validate` (#96) |
| `recipe_edit.py` | Recipe history/clipboard + op merge for the Edit pane: `pick_ops`, `merge_ops`, `RecipeHistory`, `RecipeClipboard` (#75) |
| `presets.py` | Named partial recipes — one atomic JSON file each under `~/.config/lumenosity/presets/` (#75) |
| `edit_io.py` | Edit-pane file I/O: `edited_output_path`, `open_for_edit`, never-raise `save_edit`/`apply_preset_to_files`; originals are never modified (#75) |
| `guide_steps.py` | Guided-edit step model: `STEPS` (ten steps in the op registry's canonical order) and `GuideState` navigation (#104) |
| `icc.py` | Resolves and validates profiles and **embeds** them. No transforms happen anywhere yet |
| `export.py` | Archive folder: byte-identical original + selected positive + `export_manifest.json` + contact sheet + SHA-256 |
| `raw_archive.py` | Raw archive export: `render_fingerprint`, never-raise `export_raw_archive`/`verify_archive`, `open_archive` + the Edit-pane opener; the archive is never written to — a re-edit renders to `<archive>_renders/` beside it (#112) |
| `metadata.py` | Per-picture metadata (title, date taken, film stock, camera, …): the record beside a capture, `captured_at` (taken when the scan starts; a fresh record per scan) written by `acquire.scan_8bit`, or by `jobs`/the split worker on the merged file or each crop, and on export an XMP sidecar plus EXIF in the archived positive (only when no pixel changes; ASCII-only EXIF text). Never writes the original (#116) |
| `archive_db.py` | The project, roll and frame store (stdlib `sqlite3`, `~/.local/share/lumenosity/archive.db`): schema migrations on open, idempotent folder ingest, checksum verification on read, ratings/labels/tags, `relink_roll` for a renamed or moved roll folder (#316), and `fold_roll` to fold a renamed folder already ingested as a second roll back into the original, keeping a record of the retired roll in `folded_rolls` (#335). It indexes files and never writes one (#114) |
| `app_dirs.py` | The only module that names the app's folders: config, cache, data (the archive), converter tools (`find_tool`: new folder, then old) and `display_dir` for messages; worked out from `HOME`/`XDG_DATA_HOME` when asked (#420) |
| `migrate_names.py` | The one-time copy at start-up, run by `main()` before the app exists: the old settings folder (staging folder + rename, marker last) and the archive (SQLite backup from a read-only connection, checked, then renamed); the old folders are never written. A part that cannot be copied is used from its old folder for that run (`app_dirs.set_fallback`) and the window says so once; `flock` keeps two starts apart (#420) |
| `legacy_names.py` | Every name from before the rename (folder name, app id, `.densilume.json`, `densilume.recipe/1`, `densilume.preset/1`): read forever, never written; the only file under `studio/` that spells the old name (#420) |
| `settings.py` | `~/.config/lumenosity/settings.json`; only keys listed in `DEFAULTS` are managed |
| `ui/preview_window.py` | The SilverFast-style window: exposure list, per-exposure settings, Test Scan, Scan Selected Exposures |
| `ui/preview_canvas.py` | mm-space canvas, Draw/Pan/Pick tools; preview cache in `~/.cache/lumenosity/` |
| `ui/edit_page.py` | The `Edit` pane (Ctrl+8): file list, live-preview canvas, AdjustmentPanel, undo/redo (#75) |
| `ui/stage_histograms.py` | Levels/Curves histograms of a converted negative: `count_stages` renders the preview copy up to each tool, `StageHistograms` runs it debounced on a worker and drops stale counts; used by `AdjustmentPanel` only while `invert` is on (#177) |
| `ui/recipe_toolbar.py` | Copy/paste/presets toolbar, shared by the Edit pane and the Preview window (#75) |
| `ui/profiles_row.py` | The Adjustments panel's `Saved profiles` row: use, save, import, export and delete film profiles; using one is one `changed` (#91) |
| `ui/retouch_brush.py` | The `Retouch` brush group on the Edit pane's canvas toolbar: Off/Clone/Heal, Radius, Hardness, Ctrl+click clone source (#96) |
| `jobs.py` | Scan-job core, GTK-free: `ScanJob`, `JobQueue`, `run_exposure`, `run_jobs`, `SCANNER_LOCK` (one scanner user at a time); never-overwrite output naming (#103) |
| `ui/scan_jobs_view.py` | The Queue pane's `Scan Jobs` mode: the queued jobs, `Run Scan Jobs` / `Stop`, honest between-exposure stop (#103) |
| `startup.py` | GTK-free startup checks behind the loading overlay: `StartupChecks` runs the scanner, converter, 48/64-bit output, noise reduction and local contrast probes in parallel on worker threads, reports "started" then one "finished"/"failed" event each, never raises, 45 s deadline (#176) |
| `ui/loading_overlay.py` | The startup `LoadingOverlay`: dark scrim over the panes, card with `Adw.Spinner` (`Gtk.Spinner` before libadwaita 1.6), heading and status lines; `StudioWindow` shows it until every startup check has reported (#176) |
| `ui/guide.py` | The `Guide` toggle + stepper bar in the Edit pane header: moves panel focus to each step's first tool, never changes a setting (#104) |

### How adjustments work today (the main limitation for parity)

Each exposure is a plain dict held in memory by the preview window. Its keys are `mm`/`px`
(the box), `checked`, the capture-time `brightness`/`contrast`/`multipass`, and the
software settings `levels`, `profile`, `sharpen`, `grain`, `heal`, `heal_sensitivity` and
`wb_gains`. They are applied **once, at scan time**, by
`apply_exposure_adjustments()`, which turns the dict into an edit recipe
(`recipe.exposure_to_recipe`) and runs its ops (`ops.apply_ops`) in the canonical order:
smart heal → white balance → film profile → levels → grain → sharpen (#71). The
recipe is persisted beside the capture as its `.lumenosity.json` sidecar (#74; an old
`.densilume.json` one is still read, #420), and the
same settings can be re-applied by editing the file in the `Edit` pane (#75). The
work is 8-bit PIL, and the result is written to
`<stem>_exposureNN_adjusted.tiff` beside the untouched capture.

The `retouch` op (#96) is native — no pre-recipe function wraps it. Clone and
heal brush strokes painted on the `Edit` pane's canvas (`ui/retouch_brush.py`) are kept
in the recipe as normalised stroke geometry (decision D2: points and offset as fractions
of the image, radius as a fraction of the long edge) and replayed on every render, so one
recipe reproduces a byte-identical result at proxy and at full resolution. In
`ops.CANONICAL_ORDER` it sits immediately after `defect_repair` (decision D1), so strokes
act on raw scan pixels, before inversion and tone; heal fills use the deterministic
`adjust.ring_median_fill` (decision D3), never the venv inpaint, so replay is
byte-identical in every environment. Strokes are file-specific
(`recipe_edit.NON_TRANSFERABLE_OPS`, decision D4): they never travel with copy/paste or
presets, and one drag is one undo step. They never enter the exposure dict, so the scan
path above is unchanged.

Per-channel levels (#77), curves (#78) and an in-house colour-negative
conversion (the `invert` op, #88) exist as recipe ops. An exposure keeps
every tool beyond the six legacy settings in its `extra_ops` (#158), so a
scan from the Preview window renders the whole recipe, as the Edit pane
does. Still missing:
- 16-bit processing.

A photographer's own look (#91) travels inside the `film_look` op (its optional `look`
param), and so in an exposure's `profile` key, which is then a dict of the id and the values
instead of an id. A recipe never depends on a profile file. An `inversion` profile only
writes explicit `invert` and `curves` values.

`adjustment_steps()` and `apply_exposure_adjustments()` both derive from
`exposure_to_recipe()`, so they cannot drift apart. `tests/test_exposure_golden.py` pins their
output bytes and steps against a frozen copy of the pre-recipe code: an op change that alters
output needs a new op version, not an edit to a v1 op. The one recorded exception is #209
(River's decision, 2026-12-14), which corrected the `defect_repair`, `grain` and `film_look` v1
ops in place as a one-off; the rule otherwise stands.

Adding a parameter to an existing op (#305): an optional parameter that is absent by default
keeps the op at v1 (a version bump would stop every saved recipe loading, because `validate_op`
accepts only the op's own `VERSION`; #98's precedent). A change to existing output still needs
a new version. A recipe that uses the new parameter fails an older build's `check_params` with
"unknown parameter", so that build says "could not be read", not "saved by a newer version":
#159's "newer" covers only an unknown op id or a higher op version, never an unknown parameter.
Pattern, as `neutral.points` (#80): the op's `validate` takes the key out before `check_params`,
checks it only if present, and leaves it out of the result when absent, so it is not in
`PARAMS` (declared there, it would be written into every saved recipe, and `tests/test_ops.py`
derives its invalid cases from `PARAMS`).

## Invariants (tests and review enforce these)

- **Originals are never modified.** Every function returns a new image or writes a new file.
  Tests compare bytes before and after. Writers refuse to write over their inputs
  (`hdr._require_new_output`, the `depth.py` snapshot check).
- **Honest labelling (ADR-0006/0009).** Software features never claim "AI", "ICE" or
  "infrared". Film looks say "inspired by stock characteristics — not manufacturer data".
  16/48/64-bit outputs are labelled upconversions, except a file averaged from several passes
  (#336), which says "Averaged from N aligned 8-bit passes" instead and still says that capture
  is 8-bit. Capture is 8-bit: 16-bit is a verified hardware limitation, so do not try to "fix" it.
- **`scanimage` option order.** `--source` (plus `--film-type`) comes before every other
  option, because epkowa silently resets resolution on a source change (PR #51 regression
  test). Preview uses only the `--preview=yes` equals form. The "ultra" preview is a normal
  800 dpi scan, never `--preview`.
- **Tests never touch the scanner or the installed tools.** Stub `acquire`/`subprocess`.
  Adapter tests use stub executables. GUI test classes use `@skipUnless(GTK_AVAILABLE)`;
  venv paths use `@skipUnless(<module>.available())`. Scratch space is `/tmp/opencode`
  when it exists.
- **Pure modules raise `ValueError` on bad parameters. Venv wrappers never raise**: they
  return `None` or an error dict so the caller can fall back.
- New persisted settings go into `settings.DEFAULTS`. New dependencies or tools get a
  license audit in `docs/LEGAL_COMPLIANCE.md` (the app is GPL-3.0).
- **Shared tool behaviour lives in `ui/tools/_common.py`.** When two or more Adjustments
  panel tools need the same behaviour, it goes on the `Tool` base class (or a helper) in
  `studio/ui/tools/_common.py` and each tool calls it. Never copy it between tools (Luz,
  PR #153 review; first case: `Tool._lock_rows`).
- Don't use LaserSoft's trademarked tool names (NegaFix, SRDx, GANE, AACO, …) in UI or
  code. Name features for what they do.

## Environment and hard constraints (full list in AGENTS.md)

- No sudo, no pip, no VueScan, no reverse engineering of proprietary binaries. Everything
  is user-local.
- Converter tools are in `~/.local/opt/densilume/` on the project host (`tools_manifest.json`
  records SHA-256); the app looks in `~/.local/opt/lumenosity/` first and never moves them (#420).
  FilmScanKit is in `~/Applications/FilmScanKit/`. darktable is a snap (5.4).
- Scanner: only one app may use it at a time (close `iscan`). After a failure, power-cycle
  it and wait for a solid green light. Don't hammer an unresponsive device.

## Process

### Issues, branches and PRs

Full rules: `AGENTS.md` → Issues, branches and PRs. In short:

- **Each piece of work has one name: its issue number.** Write `#82`. Don't put PAR-xx, the
  milestone codes (M0–M6) or the older board IDs (OFR-, BLK-, ADJ-, …) in new titles,
  branches, commits or PR text. The PAR-xx → issue table in `docs/plans/silverfast-parity.md`
  is the only place the old codes are kept.
- **The issue comes first.** Planning starts with the issues: check the open ones and create
  one for every work item that lacks one, before any branch or worktree exists. Issue
  titles start with `#<issue> ` (`#82 Global colour balance, saturation and vibrance`).
  GitHub assigns the number on creation, so create the issue, then rename it with
  `gh api -X PATCH repos/NRC2021/densilume/issues/<n> -f title="#<n> <title>"`.
- **Branch `<initials><issue>-dsl`**, one per issue, each in its own worktree: `lr82-dsl`
  for Luz's work, `rc82-dsl` for River's. The initials belong to the co-owner `gh` runs as.
- **PR title `#<issue> <what it does for the user> (<branch>)`**, e.g.
  `#82 Global colour balance, saturation and vibrance (rc82-dsl)`. The body starts with
  its `# Type:` line, then `Closes #<issue>`.
- **The squash commit drops the leading `#<issue> `.** Only squash merging is enabled. The
  subject is `Global colour balance, saturation and vibrance (rc82-dsl)`: set it with
  `gh pr merge <N> --squash --subject "<subject>"` or in the web merge box. Left alone,
  GitHub copies the PR title as it stands, and git treats a line starting with `#` as a
  comment whenever a message is edited. Commits on the branch use the same
  `<what it does> (<branch>)` form.
- **Bodies follow the templates.** Issues use `.github/ISSUE_TEMPLATE/<type>.md` and PRs
  use `.github/pull_request_template.md`, with the same sections: `# Type:`,
  `## What this does for the user` (plain language, no file names), `## Changes`,
  `### Assumptions Made` (numbered) and `## Tests`. `gh issue create --body` and
  `gh pr create --body` skip the templates, so write the body from the template, pass it
  with `--body-file`, and delete its comments.
- **Exactly one `type:` label** on each issue and PR, matching its `# Type:` line:
  `type: bug`, `type: feature`, `type: performance`, `type: docs` or `type: chore`
  (meanings in `AGENTS.md`). Topic labels (`silverfast-parity`, `color-management`, `UX`,
  `needs-scanner`, …) go on top, never instead.
- An issue's acceptance criteria are the checkboxes in its `## Tests` section. Don't close
  an issue without a passing test. After the merge, update `TASK_BOARD.md` and
  `CHANGELOG.md`.

### Review, merge and commits

- **Nobody merges a PR without a co-owner.** River or Luz reviews the PR and confirms
  approval first — a GitHub review approval, or a direct written instruction naming the PR.
  Either co-owner's approval counts; normally it comes from the one the PR is assigned to.
  Green CI is not approval; neither is silence. You may open the PR, run the checks and
  answer review comments, but the merge waits for that sign-off, and you must never push
  straight to `main` to sidestep it. This has no exception for size or risk. Full rule:
  `AGENTS.md` → Merge policy, `GOVERNANCE.md` §1.
- **A PR that is ready for review is assigned to the other co-owner.** A PR opened by
  River (`NRC2021`) is assigned to Luz (`LRobles917`), and the other way round,
  and their review is requested, decided by the PR's GitHub author
  (`gh pr view <N> --json author --jq .author.login`), not the commit author. "Ready" means
  complete, checks run, and not a draft. For a finished PR, use
  `gh pr create ... --assignee <other> --reviewer <other>`. For a draft, assign it when it
  leaves draft: `gh pr ready <N>`, then assign it and request the review with the REST calls
  in `AGENTS.md` → Review assignment. Not `gh pr edit`: on the project host's `gh` 2.46 it
  always fails with a `Projects (classic) is being deprecated` GraphQL error.
  Assignment only requests the review; the merge still waits for approval. Full rule:
  `AGENTS.md` → Review assignment.
- On the project host, git is `~/.local/bin/git`. Commits are **authored by the co-owner
  you are working for**, which is the account `gh` runs as (`gh api user --jq .login`):
  `Luz <47083086+LRobles917@users.noreply.github.com>` or
  `River <142902581+NRC2021@users.noreply.github.com>`. Never author a commit as the other
  co-owner, and never under a persona name such as `Dmax` or `Big Pickle`, which carry no
  provenance. Each commit carries a
  `Model: <provider>/<model>` trailer naming the agent that wrote it (and `Effort: <level>`
  when known), so the work is traceable. **The PR body ends with the same `Model:` line**,
  after any "Generated with" line: a squash merge keeps the PR body and drops the branch
  commits' messages (#250). See `AGENTS.md` → Git conventions.
- Test files open with a docstring naming the issue and the command to run them. Follow
  that convention.
