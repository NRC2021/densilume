# Densilume Task Board

**Maintainer / reviewer:** Dmax (agent)  
**Owner:** River / Luz  
**Columns:** Backlog · Assigned · In progress · Awaiting review · Blocked · Completed

## Status note (2026-11-29)

[ADR-0005](docs/decisions/ADR-0005-implementation-authorization.md) is
**approved**: implementation of Densilume Studio is authorized.
This supersedes the "no application code" restriction in ADR-0003; the
"reuse existing software" principle remains in force. The canonical name is
**Densilume** ([ADR-0004](docs/decisions/ADR-0004-project-name.md)).

Current implementation plan:
[`docs/plans/densilume.md`](docs/plans/densilume.md).

**Owner feature round (2026-11-29, ADR-0007):** output depth, preview/
frame scanning, multi-pass align & merge authorized as issues #32–#36;
plan: [`docs/plans/owner-feature-round-2026-11.md`](docs/plans/owner-feature-round-2026-11.md).

**Preview UX overhaul (2026-11-29 evening, ADR-0008):** embedded
backlit preview with manual exposure boxes, zoom, per-exposure settings
(issues #45, #46); rename (#44) and multi-scanner (#47) parked as
owner-decision/future issues. Plan: `~/.opencode/plan/preview-ux-overhaul.md`.

**Preview window v2 + pro round (2026-11-29 night, ADR-0009):**
owner live-tested and chose a SEPARATE SilverFast-style preview
window over the inline embed; detection must find individual photos;
800 dpi preview; pro features (histogram/levels, film profiles,
sharpen/grain, Smart Heal, color picker) + UI polish. Issues
#52–#56; plan:
[`docs/plans/preview-window-v2-and-adjustments.md`](docs/plans/preview-window-v2-and-adjustments.md).

**Renamed to Densilume Studio (2026-11-30, REN-44 / [GitHub
#44](https://github.com/NRC2021/densilume/issues/44)):** owner-directed
naming decision; full purge of the old naming across the project.
Execution plan: `~/.opencode/plan/rename-to-densilume.md`.

**SilverFast editing parity (2026-11-30, ADR-0011 ACCEPTED):** the
owner approved an in-house editing and inversion engine. The gap analysis
maps about 40 SilverFast tools to Densilume's state and lays out
milestones M0–M6. The M0 foundation comes first: edit recipe, live
preview, edit existing files, 16-bit render path. Each work item
(PAR-01…PAR-73) is a GitHub Issue (#71–#117) labelled
`silverfast-parity`, under GitHub milestones M0–M6.
[Tracking issue #70](https://github.com/NRC2021/densilume/issues/70)
lists the dependencies and the items that can start now. Plan:
[`docs/plans/silverfast-parity.md`](docs/plans/silverfast-parity.md).

**M0 progress (2026-12-02): MILESTONE COMPLETE.** All six work items
closed and merged — PAR-01 (#71, PR #123), PAR-02 (#72, PR #129),
PAR-03 (#73, PR #131), PAR-04 (#74, PR #128), PAR-05 (#75, PR #132),
PAR-06 (#76, PR #130). Suite **807 tests OK** on `main` (518 at the
start of the round). The implementation plans for PAR-03/04/05 are
merged (`docs/plans/issue-73-live-adjustment-preview.md`,
`docs/plans/issue-74-recipe-sidecars.md`,
`docs/plans/issue-75-edit-workspace.md`). Next: M1 (Tone and colour,
PAR-10…PAR-20), then M2 (in-house negative inversion, PAR-30…PAR-37).
Two follow-ups are recorded here and on the issue tracker: the
scan-path LUT-fusion question that comes to a head at PAR-30, and the
pending live V550 check (LIVE-V550-01).

## Blocked

_None currently open._ BLK-001, BLK-002, BLK-004 and BLK-005 are
resolved (see Completed). BLK-002 is closed as a **verified limitation**,
not as a successful 16-bit scan. BLK-005 closed after the owner issued a
new fine-grained PAT and the V1–V6 matrix passed with the default token.
NAME-02 is completed (see Completed).

## Assigned

_No assignments. All implementation work is parked by approved ADR-0003._

## In progress

| ID | Item | Owner | Status |
|----|------|-------|--------|
| MSC-47 | Multi-scanner parallel support ([GitHub #47](https://github.com/NRC2021/densilume/issues/47)) | — | Deferred to backlog OFR-003 (owner decision 2026-11-30); GitHub #47 closed as parked future feature per ADR-0008 |
| LIVE-V550-01 | Live V550 verification of the merged 2026-11-30/12-01 scanner-work batch: PAR-52 saved + built-in frame layouts (#102), OFR-004 named batches and scan-and-archive (#105), PAR-56 multi-sampling (#106), PAR-57 scan-once-split (#107) | River / Luz (owner) | **Pending an owner-available live check.** All four are merged (PRs #122/#127, #119, #121, #120) and unit-tested (suite 586 OK), but none has been exercised on the real V550. A live check needs the owner present: recovery from an unresponsive scanner is a physical power-cycle, so an agent must never attempt it unattended. What to confirm: the `Layouts:` toolbar saves/loads and the 9 built-ins load as exposures in mm; a named batch writes `<name>/` with `<name>_001.tiff` and continues its index across app restarts; multi-sampling at 2/4/8 passes averages the passes and reports the noise estimate; scan-once-split makes ONE scanner call for the ticked exposures and greys out the per-exposure brightness/contrast and multi-pass controls with honest tooltips. This does not block the M0 parity milestone. |

## Awaiting review

| ID | Item | Submitted by | Reviewer | Status |
|----|------|--------------|----------|--------|
| ARC-01 | Proposed architecture (`ARCHITECTURE.md`) | Bulk Loader | Dmax | Parked indefinitely by approved ADR-0003 |
| RES-01–06 | Phase 1 research deliverables | Specialist agents | Dmax | Retained as learning record; no further review required under ADR-0003 |
| RES-07 | Combined professional feature baseline, triaged ([research/combined_feature_baseline.md](research/combined_feature_baseline.md)) | Owner-supplied external draft; Lab triage | Dmax | Reference record; owner-adjudicated 2026-11-30 (RAW = HARDWARE-GATED, calibration = PLANNED); no implementation authorized (ADR-0003, ADR-0005) |

## Backlog

See [`backlog/implementation_backlog.md`](backlog/implementation_backlog.md).
Retained as a research/learning record only. All Phase 2–7 items are parked;
no implementation is authorized.

Future notes from PAR-52 (built-in frame layouts, 2026-12-01):

- **Snap layout boxes to perforations** — register the layout boxes to
  the film's own sprocket grid instead of the holder, making them
  immune to holder placement wander; the real fix for the Lomo
  magnetic carrier (which has no register at all).
- **4-up slide image-aperture refinement** — the slide built-in's
  boxes cover the measured 50 mm mount windows (register C = the
  35 mm holder flipped upside down, measured empty 2026-12-01);
  tightening them to the image aperture wants mounted slides on the
  glass to measure (owner has none in hand).

## Completed

| ID | Item | Owner | Notes |
|----|------|-------|-------|
| ADR-0003 | Project direction decision | Dmax | Approved option A on 2026-11-29: reuse existing software, park greenfield build |
| ADR-0004 | Canonical project name | Dmax | Approved **Densilume** on 2026-11-29; local directory renamed; public repo still deferred |
| BLK-003 | Name collision with an existing package | Bulk Loader | Resolved by ADR-0004; authenticated GitHub check remains as NAME-02 |
| BLK-002 | 16-bit acquisition from the Epson V550 | Bulk Loader | Closed 2026-11-29 as a verified limitation: `epkowa` 16-bit transfer fails repeatably, `epsonscan2` has no depth control, `iscan` offers no 48-bit option. Use 8-bit TIFFs |
| ENV-03 | Ready-light / device state check | Bulk Loader | Direct motherboard USB confirmed; blinking light = not ready; solid green = ready; no scan attempted while unresponsive |
| ENV-04 | Epson `iscan` GUI 16-bit test | User / Bulk Loader | Completed 2026-11-29. Saved `~/Downloads/Test.tiff` is 368x584, 400 dpi, `BitsPerSample (8,8,8)`; user confirms no 48-bit option shown. No reverse engineering involved |
| BLK-004 | Real-strip converter trial | Bulk Loader / subagents | Closed 2026-11-29: all requested tools trialled against the verified 8-bit TIFF (TRL-01–04). No scanner, sudo, pip, VueScan or reverse engineering needed |
| TRL-01 | Trial Negative Vibes on the 8-bit TIFF | General subagent | Completed 2026-11-29: official Flatpak installed at user scope; source-built `nv-cli` converted the TIFF headlessly; GUI headless import/export hook also produced a TIFF. No IR plane; 8-bit samples treated as linear. Details in `research/converter_trials.md` |
| TRL-02 | Trial minilab on the 8-bit TIFF | General subagent | Completed 2026-11-29: official v0.10.2 Linux prebuilt downloaded and ran without sudo/pip; `develop` produced `/tmp/opencode/tools/minilab/output.tif` with warnings about 8-bit/nonlinear input and no frame detection. Details in `research/converter_trials.md` |
| TRL-03 | Trial NegPy on the 8-bit TIFF | General subagent | Completed 2026-11-29: official 0.71.1 AppImage downloaded, SHA256-verified and run headlessly; produced full-size 16-bit TIFF plus JPEG preview. Local `FilmScanKit` alternative also ran successfully. No sudo/pip, no scanner. Details in `research/converter_trials.md` |
| TRL-04 | Trial darktable `negadoctor` on the 8-bit TIFF | General subagent | Completed 2026-11-29: darktable 5.4 snap CLI wrapper is broken for exports; in-snap `darktable-cli` with explicit core paths worked. Built-in preset and measured-Dmin XMPs produced full-resolution positives; measured-Dmin version is the better starting point. Details in `research/converter_trials.md` |
| ACQ-01 | 8-bit flatbed acquisition via `epkowa` | Bulk Loader | Verified 2026-11-29: 392x472 at 400 dpi, 24 bits/pixel, 555072 bytes, valid TIFF |
| ACQ-02 | First full-platen real scan | Bulk Loader | 2026-11-29: 3392x4679 at 400 dpi, 24 bits/pixel, 47,613,504 bytes, valid 46 MiB TIFF; device still healthy afterwards |
| DEC-01 | Approve or reject ADR-0003 | Dmax | Approved |
| BLK-001 | Git availability / repository scaffold | Bulk Loader | Resolved: `git 2.53.0` at `~/.local/bin/git`; local repo initialized on `main` |
| ENV-01 | Verify ADR-0003 environment claims | Bulk Loader | Done 2026-11-29; recorded in `research/feature_parity_matrix.md` |
| ENV-05 | Local tooling / install-capability audit | Explore subagent | Done 2026-11-29. Found local `FilmScanKit` venv with numpy/scipy/cv2/rawpy/tifffile/onnxruntime, darktable 5.4 snap, flathub remote, cargo, curl/wget, and network access; no sudo, pip, uv, pipx, ImageMagick CLI or VIPS CLI. No installs performed |
| IMPL-P0 | Governance gate: ADR-0005/0006 | Dmax | Approved 2026-11-29. Implementation authorized, SilverFast gaps documented |
| IMPL-P1 | Persist tools to `~/.local/opt/densilume/` | Bulk Loader | Done 2026-11-29. NegPy AppImage, nv-cli, minilab, XMPs, build shims all persisted with SHA-256 manifest |
| IMPL-P2 | GTK4/libadwaita GUI shell | Bulk Loader | Done 2026-11-29. Window launches with 7 navigation pages (Scan, Library, Convert, Compare, Export, Queue, Calibration). Placeholder content |
| IMPL-P3 | Scanner acquisition module | Bulk Loader | Done 2026-11-29. `studio/acquire.py` detects V550, runs 8-bit scanimage, enforces 8-bit only, warns on 16-bit requests |
| IMPL-P4 | Five converter adapters | General subagent + Bulk Loader | Done 2026-11-29. All five tested end-to-end against the real TIFF: NegPy (2.6s), darktable (2.1s), Negative Vibes (4.3s), minilab (2.9s), FilmScanKit (510s). Stats match earlier trials |
| IMPL-P5 | Compare / QC pane | General subagent | Done 2026-11-29. `studio/ui/compare_page.py` with thumbnails, stats, click-to-select, empty state |
| IMPL-P6 | Export / archive | General subagent + Bulk Loader | Done 2026-11-29. `studio/export.py` (export_scan, generate_contact_sheet, compute_checksums) + `studio/ui/export_page.py` GUI |
| IMPL-P7 | Queue / batch mode | Bulk Loader | Done 2026-11-29. `studio/ui/queue_page.py` with multi-file batch processing |
| IMPL-P8 | Calibration | Bulk Loader | Done 2026-11-29. `studio/ui/calibration_page.py` with Dmin measurement and XMP preset generation |
| IMPL-LIB | Library page | Bulk Loader | Done 2026-11-29. `studio/ui/library_page.py` with thumbnail grid and file selection |
| GOV-01 | Governance and agent charters established | Bulk Loader | `GOVERNANCE.md`, `AGENTS/` |
| PLAN-01 | Roadmap and task board established | Bulk Loader | `ROADMAP.md`, this board |
| STD-01 | Development standards and source policy drafted | Bulk Loader | `docs/standards.md`, `research/SOURCES.md` |
| BLG-01 | Detailed implementation backlog drafted | Bulk Loader | `backlog/implementation_backlog.md` |
| RES-01–06 | Phase 1 research deliverables | Specialist agents | Six files in `research/`; retained as learning record |
| REP-01 | Initial documentation commit | Bulk Loader | `9a1562c` — documentation only; no application code |
| ISS-02 | Error recovery and retry logic for adapters ([GitHub #2](https://github.com/NRC2021/densilume/issues/2)) | Bulk Loader | Fixed via `feat/issue-2-adapter-recovery` — run_with_recovery (fatal/retryable classification, exponential backoff) + shared Recovery group; verified V1–V6 (2026-11-29) |
| BUG-11 | Right-click "Open With" launch crash ([GitHub #11](https://github.com/NRC2021/densilume/issues/11)) | Bulk Loader | Fixed via `fix/issue-11-open-with` — HANDLES_OPEN + do_open routing; verified V1–V5 (2026-11-29) |
| LIC-07 | Resolve FilmScanKit license ([GitHub #7](https://github.com/NRC2021/densilume/issues/7)) | Bulk Loader | Fixed via `fix/issue-7-filmscankit-license` — GPL-3.0 LICENSE + Apache-2.0 THIRD_PARTY.md added to FilmScanKit; compliance doc updated; `tests/test_filmscankit_license.py` passes (2026-11-29) |
| TEST-01 | Adapter unit test suite ([GitHub #1](https://github.com/NRC2021/densilume/issues/1)) | Bulk Loader | Done 2026-11-29 via `fix/issue-1-adapter-tests`: 59 stub-based tests in `tests/test_adapters.py` covering availability, validation, conversion packaging, manifests, hashes, stats and missing-tool handling; `python3 -m unittest discover -s tests` and venv pytest both pass (64 total); no scanner or real converter tool invoked |
| SET-01 | User settings persistence ([GitHub #3](https://github.com/NRC2021/densilume/issues/3)) | Dmax | Done 2026-11-29 via `feat/issue-3-settings-persistence` (PR #19): `studio/settings.py` + wiring in Scan/Convert/Queue/Export/Library; restart persistence covered by `tests/test_settings.py`; self-review found and fixed a non-local-URI crash in the input chooser |
| UX-14 | Non-TIFF Open With toast ([GitHub #14](https://github.com/NRC2021/densilume/issues/14)) | Dmax | Done 2026-11-29 via `fix/issue-14-open-with-toast`: `Adw.ToastOverlay` + skip notification; TIFF routing unchanged; `tests/test_open_with.py` covers all acceptance criteria |
| ICC-01 | ICC profile management on Export ([GitHub #4](https://github.com/NRC2021/densilume/issues/4)) | Dmax | Done 2026-11-29 via `feat/issue-4-icc-profiles`: `studio/icc.py` (sRGB/Adobe RGB/ProPhoto/custom, system files + builtin fallback), embedding into archived positives, manifest records the assignment; `tests/test_icc.py` (18 tests incl. hash-consistency and original-untouched checks) |
| CI-01 | CI pipeline ([GitHub #10](https://github.com/NRC2021/densilume/issues/10)) | Dmax | Done 2026-11-29 via `feat/issue-10-ci-pipeline`: lint + import check + full suite on every push/PR; license regression now env-guarded; unused imports cleaned |
| INS-06 | Install/uninstall scripts ([GitHub #6](https://github.com/NRC2021/densilume/issues/6)) | Dmax (worker agent) | Done 2026-11-29 via `feat/issue-6-install-script`: user-local clean-copy install + launcher + .desktop + icon; required vs warn-only dependency checks; verified in an isolated fake $HOME incl. launcher smoke and idempotency |
| DOC-09 | User manual ([GitHub #9](https://github.com/NRC2021/densilume/issues/9)) | Dmax (worker agent) | Done 2026-11-29 via `docs/issue-9-user-manual`: `docs/USER_MANUAL.md` (461 lines, ten-step walkthrough, 28 UI strings verified against source), linked from README; limitations documented plainly |
| KBD-08 | Keyboard shortcuts and accessibility ([GitHub #8](https://github.com/NRC2021/densilume/issues/8)) | Dmax (worker agent) | Done 2026-11-29 via `feat/issue-8-shortcuts-a11y`: Ctrl+O/S/E, Ctrl+1..7, Escape (stop-between-items), F1 help; sensitivity gates preserved; tooltips + screen-reader labels; 11 tests incl. machine-checked accel uniqueness |
| FRM-05 | Multi-frame strip auto-detection ([GitHub #5](https://github.com/NRC2021/densilume/issues/5)) | Dmax (worker agent) | Done 2026-11-29 via `feat/issue-5-frame-detection`: pure-Pillow two-axis row projection in `studio/framedetect.py` + Frames group on Convert; acceptance automated on synthetic 6-frame strips (±0.5 px); 10 tests; scanner stubbed in all GUI tests |
| ISS-13 | PAT scope widening ([GitHub #13](https://github.com/NRC2021/densilume/issues/13)) | River / Luz (owner) + Dmax | Done 2026-11-29. BLK-005 held: the default token was a read-only-mode PAT that no permission edit could fix; the owner issued a **new** fine-grained PAT (Issues/Pull requests/Contents = read & write) which was imported into the `gh` keyring. V1–V6 verified live with the default token alone: comment, label create/delete, assignee retention, fresh-issue assignee+label retention (probe #30, closed), PR create+merge, and de-tokenized push via the gh credential helper. `origin` no longer embeds a classic PAT; fallback pattern retired in AGENTS.md and the issue-11 plan |
| FRM-32 | Output bit-depth module — 16/48/64-bit upconversion ([GitHub #32](https://github.com/NRC2021/densilume/issues/32)) | Worker agent (Block A) | Done 2026-11-29 via PR #37: `studio/depth.py` + venv script; 8-bit byte copy, 16-bit gray (PIL `I;16`), 48-bit RGB / 64-bit RGBA (venv tifffile); never-raise contracts; input-untouched verified; 15 tests |
| FRM-33 | Acquisition core — preview, per-frame, multi-pass ([GitHub #33](https://github.com/NRC2021/densilume/issues/33)) | Worker agent (Block B) | Done 2026-11-29 via PR #38: `preview_scan` (`--preview yes`, real-DPI readback), `scan_frame` (mm areas, brightness, platen clamping), `scan_frames` (sequential, failure isolation, stop_check, callbacks); 23 stubbed tests |
| FRM-34 | Align + merge module for multi-pass scans ([GitHub #34](https://github.com/NRC2021/densilume/issues/34)) | Worker agent (Block C) | Done 2026-11-29 via PR #39: `studio/hdr.py` + venv script — cv2 ECC alignment (translation + rotation) with pure-PIL translation fallback; midrange-weighted merge, `rms_between_passes` reporting; 19 tests |
| FRM-35 | Preview dialog + Scan page wiring ([GitHub #35](https://github.com/NRC2021/densilume/issues/35)) | Worker agent (Block D) | Done 2026-11-29 via PR #40: `PreviewDialog` with auto-detected selectable frames (snapshot-based overlay, All/None, honest stop), per-frame files with multi-pass merge + depth; Scan page Output Bit Depth ComboRow + `_capture8` post-scan hook + Preview button; 34 tests; suite 229 OK |
| FRM-36 | Live verification, bug-fix round, release 1.0.1 ([GitHub #36](https://github.com/NRC2021/densilume/issues/36)) | Dmax (Block E) | Done 2026-11-29 via PRs #37–#41: features live-verified on the real V550 (preview 18.9 s, frame scans, multi-pass align & merge, 48-bit readback), preview-flag bug fixed (#41); release 1.0.1 |
| FRM-45 | Preview acquisition v2 — TPU, effective DPI, contrast ([GitHub #45](https://github.com/NRC2021/densilume/issues/45)) | Worker agent (Block 1) | Done via PR #48 (2026-11-29): `preview_scan` v2 honors the source (TPU film area vs full platen), detailed/fast quality, contrast; per-axis computed DPI fixes the preview DPI mapping bug |
| FRM-46 | Embedded preview canvas — zoom, manual boxes, per-exposure settings ([GitHub #46](https://github.com/NRC2021/densilume/issues/46)) | Worker agent (Block 2) | Done via PR #49 (2026-11-29): inline `Preview` (Ctrl+P) canvas with zoom/pan and hand-drawn exposures, per-exposure brightness/contrast/multi-pass, `Scan Selected Exposures…`; separate preview window removed |
| BUG-46 | Live bug-fix round for the preview overhaul | Dmax | Done 2026-11-29: two live-found bugs fixed — the preview DPI mapping (PR #48) and the epkowa source-change option reset that silently scanned TPU at 300×320 instead of the requested resolution (PR #51, regression test pins command order). Live-verified on real film in the TPU: frames 376×566 px at true 400 dpi with per-exposure settings, multi-pass merge offsets <0.01 px, `rms_between_passes` 50.0, 48-bit readback [16,16,16] with `_capture8` preserved |
| ADJ-52 | Image adjustment engine — histogram, levels, sharpening, grain, Smart Heal, WB, film profiles ([GitHub #52](https://github.com/NRC2021/densilume/issues/52)) | Worker agent (Block A) | Done via PR #58 (2026-11-30): `studio/adjust.py` + `studio/filmprofiles.py` (8 stock profiles, honest "not manufacturer data" labeling); 44 new tests; inputs never mutated |
| DET-53 | Detection v2 — individual photos, sliver rejection, blank-strip exclusion ([GitHub #53](https://github.com/NRC2021/densilume/issues/53)) | Worker agent (Block B) | Done via PR #59 (2026-11-30): two-level strip→photo segmentation, mm-aware gap/frame floors via `dpi`, sensitivity 0–100 (unparks OFR-002), `count == len(frames)` always; 9 new tests |
| ULT-54 | Ultra 800 dpi preview quality ([GitHub #54](https://github.com/NRC2021/densilume/issues/54)) | Worker agent (Block C) | Done via PR #57 (2026-11-30): `preview_scan(quality="ultra")` → normal scan at `--resolution 800`, never `--preview`; PR #51 option-order invariant pinned; 6 new tests |
| WIN-55 | Preview window v2 — SilverFast-style separate window ([GitHub #55](https://github.com/NRC2021/densilume/issues/55)) | Worker agent (Block D) | Done via PR #60 (2026-11-30): `PreviewWindow` (ScrolledWindow-contained canvas, MIN_ZOOM fit bug fixed), Draw/Pan/Pick tools, + Add Exposure, always-visible per-exposure settings incl. histogram/levels/profile/sharpen/grain/Smart Heal/WB, Test Scan, sensitivity slider, pipette WB, honest count label; amends ADR-0008 per ADR-0009 |
| POL-56 | UI polish pass — professional but fun ([GitHub #56](https://github.com/NRC2021/densilume/issues/56)) | Worker agent (Block E) | Done via PR #62 (2026-11-30): `studio/ui/style.css`, symbolic icons (2 dead icon names fixed), toasts on silent actions, friendly empty states, spacing consistency; zero behavior changes |
| DOC-G | User manual + changelog for the preview window round | Worker agent (Block G) | Done via PR #61 (2026-11-30): USER_MANUAL preview chapter rewritten against source strings, honesty section ("What this software does NOT do"), CHANGELOG Unreleased; 3 plan-vs-code discrepancies documented (adjusted-file naming, quality label order, test-scan filenames) |
| DET-63 | Detection v3 — split strips into individual photos ([GitHub #63](https://github.com/NRC2021/densilume/issues/63)) | Dmax (Block F live round, 2026-11-30) | Done via PR #64: live testing on the owner's 4-photo 35mm TPU strip caught detection returning one giant box + holder-label garbage. Fixed three root causes (mask-rail axis hijack → dual-orientation scoring; edge-marking gap hiding → extreme-trimmed line stats + margin trim; canvas clipping → tone+flatness line classes with run-assignment) plus strip-sized-region rejection. Live-verified: 4 photo boxes, every edge within 1.4 mm of pixel-derived ground truth; 2 new regression tests (realistic strip fixture); 384 tests + CI green |
| REN-44 | Rename to Densilume Studio ([GitHub #44](https://github.com/NRC2021/densilume/issues/44)) | River / Luz (owner) | Owner-directed naming decision 2026-11-30; full purge. PR #65 merged 2026-11-30 (384 tests + CI green); live cutover complete — repo renamed, tools/settings migrated with backup, launcher/desktop/icon swapped, workspace directory renamed |
| NAME-02 | Authenticated GitHub name check | Dmax | Done 2026-11-30 as part of REN-44: authenticated GitHub, PyPI and Flathub name checks completed during the rename; the canonical name verified clean everywhere |
| IMPL-P9 | Packaging, launcher polish, documentation | Dmax (audit) | Closed 2026-11-30 at release-prep audit: packaging surface complete — install.sh/uninstall.sh, launcher + .desktop + icon (INS-06), README + USER_MANUAL (DOC-09/DOC-G), UI polish (POL-56); no remaining work |
| ISS-66 | Smart Heal detection floods on real content ([GitHub #66](https://github.com/NRC2021/densilume/issues/66)) | Dmax | Fixed 2026-11-30 via PR #67: contrast-threshold floor + speck/scratch shape scope + texture sparsity guard in `studio/adjust.py`; 6 regression tests, suite 390; live-verified on a real scan (500-box saturation → 173 boxes, heal impact 3% → 0.37%); release 1.1.1 |
| ADR-0011 | SilverFast editing parity: in-house editing engine ([ADR-0011](docs/decisions/ADR-0011-silverfast-editing-parity.md)) | River / Luz (owner) | Accepted 2026-11-30; plan [`docs/plans/silverfast-parity.md`](docs/plans/silverfast-parity.md); 47 work items opened as GitHub #71–#117 under tracking issue #70 |
| PAR-01 | Edit recipe schema v1 and op registry ([GitHub #71](https://github.com/NRC2021/densilume/issues/71)) | Dmax | Done 2026-12-02 via PR #123 (squash-merged `b861b9e`): `studio/recipe.py` (`densilume.recipe/1`, strict ValueError validation, atomic `.json`-only save) + `studio/ops/` registry with the canonical order (film look after neutral, before levels); the six adjustments ported as v1 ops; `apply_exposure_adjustments` delegates to the recipe path, byte-identical per the golden test; 68 new tests, suite 586 OK |
| PAR-02 | Render engine with LUT fusion, proxies and before/after ([GitHub #72](https://github.com/NRC2021/densilume/issues/72)) | Dmax (worker agent) | Done 2026-12-02 via PR #129 (squash-merged `05606c0`): `studio/render.py` — `render`/`render_proxy`/`render_file`; consecutive per-channel 1-D ops compose into one float LUT per channel with no intermediate rounding and apply once through `Image.point()`; spatial and cross-channel ops break a run. `render_file` never raises (result dict in the `studio/depth.py` shape), refuses to overwrite its source including symlinks and resolved-path aliases, and names the recipe's canonical-JSON SHA-256 in the TIFF ImageDescription. Design note: whole-recipe consumers (`render_file`, `render_proxy`) use fused LUT runs; the legacy scan path (`apply_exposure_adjustments`) renders one op at a time so it stays byte-identical to 1.1.2 per the plan's golden-test requirement. 18 new tests (fused LUT within 0.5 LSB on all 256 inputs; identity returns an equal image with input untouched; never-raise failure dicts), suite 604 OK. Follow-up: the scan path will want fusion when in-house inversion lands (PAR-30) |
| PAR-03 | Live adjustment preview and reusable AdjustmentPanel ([GitHub #73](https://github.com/NRC2021/densilume/issues/73)) | Dmax (worker agent) | In review 2026-12-02 on `feat/issue-73-live-adjustment-preview` (plan [`docs/plans/issue-73-live-adjustment-preview.md`](docs/plans/issue-73-live-adjustment-preview.md), PR pending): Block A `recipe.exposure_settings_from_recipe()` inverse; Block B GTK-free `LivePreviewController` (120 ms debounce, generation-checked stale drops); Blocks C1–C3 the six tools + reusable `AdjustmentPanel` (`changed` on user edits only, ops out in `CANONICAL_ORDER`, display order unchanged); Block D canvas overlay with pure `compare_layout` (before/after/split) + `pil_to_texture`; Block E preview-window integration — panel replaces the six sidebar rows, `View:` After/Before/Split toolbar buttons + `\` flip, capture settings stay in `Exposure Settings` with their greying logic, exposure dict still the scan source of truth (panel writes back via the inverse), `apply_exposure_adjustments` and the golden test untouched; Block F docs. 42 new tests (5 recipe + 8 controller + 10 panel + 11 canvas + 8 window), suite 680 OK |
| PAR-04 | Persist recipes as sidecars; export manifests record them ([GitHub #74](https://github.com/NRC2021/densilume/issues/74)) | Dmax (worker agent) | Done 2026-12-02 on `feat/issue-74-recipe-sidecars` (plan [`docs/plans/issue-74-recipe-sidecars.md`](docs/plans/issue-74-recipe-sidecars.md)): Block A — `studio/recipe.py` sidecar API (`recipe_hash` = SHA-256 of canonical JSON, `sidecar_path`/`find_sidecar`/`save_sidecar`/`load_sidecar`/`recipe_to_exposure`/`describe`/`image_description`; D1–D10 decisions as written; `load_sidecar` never raises); Block B — `studio/export.py` archives the sidecar and `export_manifest.json` records the recipe hash; Block C — scans write sidecars and the preview window gains `Save Settings to Capture` / `Load Settings from Capture…`; Block D — Convert and Library show a capture's saved settings; Block E — user manual + changelog. 34 new tests (43 recipe + 5 export + 137 reopen + preview-window additions), originals byte-identical throughout, suite 620 OK |
| PAR-05 | Edit workspace: edit existing files, copy/paste settings, presets, undo/redo ([GitHub #75](https://github.com/NRC2021/densilume/issues/75)) | Dmax (worker agent) | Done 2026-12-02 via PR #132 (squash-merged `f6353fe`) — **this closed milestone M0**. The eighth `Edit` pane (Ctrl+8) opens existing TIFFs from `Open Files…` and the Library/Convert/Compare routes with a live preview and the reusable AdjustmentPanel; `Save Edited Copy` writes a NEW `<stem>_edited.tiff` (first free `-2`, `-3`, … name) + the `.densilume.json` sidecar, originals byte-identical; app-wide copy/paste/presets toolbar (`~/.config/densilume/presets/`, partial paste/preset only adds or replaces) shared with the Preview window; per-file undo/redo (Ctrl+Z / Ctrl+Shift+Z, 100 recipe-snapshot states, debounced drag coalescing, the set-recipe signal guard); `Apply Preset to All Files…` with the honest Stop wording. **B0 gate checked the plan's assumed interfaces against the real code first** and recorded four discrepancies (plan §1a) so no block had to guess. 114 new tests (35 recipe-edit + 20 presets + 17 edit-io incl. both acceptance criteria + 15 toolbar + 14 edit-page + 8 routing + shortcuts/preview-window additions), suite **807 OK**. **Accepted against a real scan, not fixtures:** `~/Downloads/Test.tiff` (the actual V550 capture, RGB 368×584 @ 400 dpi) driven through undo/redo (`['levels','grain']` → `['levels']` → empty → redo back), saved to `Test_edited.tiff` + sidecar with the source SHA-256 unchanged, reopened with the recipe round-tripped and no warning note, then a preset applied to 3 real copies giving 3 renders + 3 sidecars with all three originals byte-identical. Owner decision **E7** stands as the plan adjudicated it: "Open With" keeps routing to Convert (its tests are pinned; `main.py` touches the #11 crash area) and `Open in Edit` on the Convert input row covers the gap — a `--edit` desktop action is proposed as a follow-up |
| PAR-06 | Persistent venv worker + 16/48-bit `render_file` ([GitHub #76](https://github.com/NRC2021/densilume/issues/76)) | Dmax (worker agent + Dmax) | Done 2026-12-02 on `feat/issue-76-venv-worker`: `studio/venv_worker.py` (one long-lived filmscan-venv subprocess, line-delimited JSON, availability probe, per-request timeouts, restart-on-crash, never retries a failed request) + `studio/venv_worker_script.py` (standalone; never imports `studio`); `render_file` gains `depth="16"`/`"48"` applying the fused float LUTs via numpy and writing 16-bit TIFF with tifffile. Latency measured: **cold 0.09 s, warm 0.003 s**. Honest fallback to the PIL 8-bit path without the venv, always with a reason; deep files labelled as upconversions (capture is 8-bit, ADR-0006). 13 new tests (`test_venv_worker`), suite 651 OK. **Acceptance criterion corrected** — the issue's "more than 256 distinct levels from an 8-bit gradient" is mathematically impossible (a per-channel LUT maps N inputs to ≤ N outputs); restated in plan §5.1 and tested truthfully: a value-generating step yields 7254 distinct levels against the source's 214, and a pure LUT run is asserted bounded by its source |
| ISS-68 | Smart Heal misses real film defects and paints flat blocks ([GitHub #68](https://github.com/NRC2021/densilume/issues/68)) | Dmax | Fixed 2026-11-30 via PR #69: real-film sensitivity calibration (default now reaches the 32–63 dust band) + pixel-scoped content-aware repair (OpenCV Telea via filmscan venv, `studio/inpaint.py`, PIL fallback); suite 398; verified on the owner's capture (0 pixels changed outside the defect mask; defect contrast 39.5→19.0 at default); release 1.1.2 |
| OFR-004 | Named batches and one-click scan-and-archive ([GitHub #105](https://github.com/NRC2021/densilume/issues/105)) | Worker agent (2026-11-30) | Done 2026-11-30 via PR #119 (merged): `Batch name` field (sanitised, safe folder names) → `<name>/` folder with persistent `<name>_001.tiff` numbering that continues across runs/app restarts, aux files sharing the index; preview window `Scan & Archive` + `Convert with:` engine picker (optional conversion into `converted/`, per-scan `archive/<name>/` manifests, honest `"positive_path": null` without an engine, failures never lose scans); 24 new tests, suite 422 OK |
| PAR-57 | Scan once, split into exposures ([GitHub #107](https://github.com/NRC2021/densilume/issues/107)) | Worker agent (2026-11-30) | Done 2026-11-30 via PR #120 (merged): `Scan once, split into exposures` option in the preview window governs `Scan Selected Exposures…` AND `Scan & Archive` — ONE `scan_frame` capture over the union of the ticked exposures' mm boxes, cropped per exposure via `extract_frame` (pure `mm_box_to_px` mapping, ≤1 px accuracy) into the existing naming seam (batch/legacy, `_capture8`/`_adjusted` unchanged); the capture is kept as `<first base>_splitsource.tiff` and never modified; per-exposure scanner brightness/contrast and multi-pass honestly disabled in this mode (controls grey out, tooltips say why, worker hard-ignores stale values); stop-before → nothing scanned, stop-during → capture completes and is split into N files; 14 new tests, suite 436 OK |
| PAR-56 | Multi-sampling: average N identical passes ([GitHub #106](https://github.com/NRC2021/densilume/issues/106)) | Worker agent (2026-11-30) | Done 2026-11-30 via PR #121 (merged): per-exposure `Noise reduction by averaging` row (`Off`/`2 passes`/`4 passes`/`8 passes`) captures N passes at identical settings via `scan_frames(passes=…)` (`<base>_pN.tiff` kept, batch + legacy seams), aligns every pass to pass 0 with the EXISTING registration and merges by mean via new `hdr.average_passes` (+ numpy venv path; median of 2 == mean in PIL, median >2 venv-only with an honest failure result) — noise drops by about √N (±15% σ-drop acceptance tested on the PIL path) at N passes of scan time; the merge report records per-pass `dx`/`dy`/`method`/`converged` and `noise_single_pass`/`noise_expected_merged`, surfaced per exposure in the session info with status `noise reduction: averaged 4 passes`; multi-sampling supersedes multi-pass (controls greyed, stale values hard-ignored) and is unavailable in split mode; `Off` path byte-identical; 25 new tests, suite 462 OK |
| PAR-52 | Saved frame layouts ([GitHub #102](https://github.com/NRC2021/densilume/issues/102)) | Worker agent (2026-12-01) | Done 2026-12-01 via PR #122 (B1/B2) and PR #127 (B3, merged): `Layouts:` toolbar controls in the preview window — `Save…` stores the current exposure boxes as a named layout (new stdlib-only `studio/layouts.py`, one atomic JSON file per layout under `~/.config/densilume/layouts/`, file name sanitised like batch names, schema v1 with source + optional notes recorded), `Load` rebuilds them as fresh exposures in one click (mm frames clamped to the source's scan area with the pinned `mm_to_scan_area_v2` semantics, per-exposure settings reset — layouts persist GEOMETRY only, stated in the UI), `Rename…`/`Delete` manage the saved ones with dropdown refresh; loading requires a live preview and every missing/broken layout file is surfaced honestly via the status line (never a crash); B3 ships the 9 built-in starter layouts (dropdown entries marked ` (built-in)`, after the saved ones): V550-measured fixture values pinned by tests (incl. the 4-up slide grid — the 35mm holder flipped upside down at register C, measured 2026-12-01), honest measured/NOMINAL labels (no AI/ICE/infrared-class claims), same load/clamp path as user layouts but `Rename…`/`Delete` refuse with an honest status (`Save…` under a built-in name creates a normal user copy), plus the measured holder notes in the user manual (registers A/B/C with the flip, 0.13 mm at register vs 7.4 mm drift and the closed-but-unregistered 86 mm case, ~9 mm leader-length strip spread, Lomo ~8 × 11 mm per-load scatter); 56 new tests (44 pure + 12 GUI wiring), suite 518 OK |
| PAR-41 | Clone and heal brush stored as recipe strokes ([GitHub #96](https://github.com/NRC2021/densilume/issues/96)) | Worker agent (2026-12-02) | Done 2026-12-02 on `feat/issue-96-retouch-brush`: `studio/ops/retouch.py` (the `retouch` op — strokes stored in the recipe and replayed byte-identically; clone composites the shifted image through the feathered mask, heal fills the hard mask with `adjust.ring_median_fill`; normalised stroke geometry, decision D2) + `studio/ui/retouch_brush.py` (the `Retouch` canvas-tool group on the Edit pane: `Off`/`Clone`/`Heal`, `Radius`, `Hardness`; Ctrl+click sets the clone source, one drag = one undo step; strokes file-specific via `recipe_edit.NON_TRANSFERABLE_OPS`, never travel with copy/paste or presets — decision D4); `retouch` sits immediately after `defect_repair` in `ops.CANONICAL_ORDER` (decision D1, so strokes act on raw scan pixels before inversion and tone); originals never modified; 45 new tests (`test_retouch`, `test_retouch_brush`), suite 901 OK; user manual + changelog updated |
| PAR-64 | Raw archive mode ([GitHub #112](https://github.com/NRC2021/densilume/issues/112)) | Worker agent (2026-12-02) | Done 2026-12-02 on `feat/issue-112-raw-archive` (docs on `feat/issue-112-raw-archive-D`): `studio/raw_archive.py` — the untouched capture plus its settings sidecar archived as checksum-verified copies with `"mode": "raw-archive"`, per-file SHA-256 `checksums` and a reproducible `render_fingerprint` (pixel fingerprint of the archived capture rendered with its settings) in `export_manifest.json`; **an archive is never written to** — an export into a folder that already holds an archive is refused before anything is copied, the originals are never modified, and a re-edit renders BESIDE the archive to `<archive>_renders/<stem>_edited.tiff` (first free `-2`, `-3`, … name) plus that render's own sidecar. Export pane `Raw archive` switch (first row of `Options`, per-export, not persisted) archives without a rendered positive; the Edit pane reopens an archive from `Open Files…` (`export_manifest.json` or the folder, labelled `<folder> (raw archive)`) after re-verifying every archived checksum (`Archive {folder} failed its checksum check: {details}` on failure). USER_MANUAL documents the mode and states the hardware limits plainly — no infrared dust removal and no 48-bit capture on this scanner path (ADR-0006): verified hardware limits, not bugs. 15 new tests (`test_raw_archive`, `test_raw_archive_ui`), suite 865 OK |

## Update rules

- Blockers are added immediately by whichever agent discovers them.
- Bulk Loader maintains this board and escalates blockers to Dmax.
- Under approved ADR-0003, no new implementation task may be created without an
  explicit superseding decision by Dmax.
