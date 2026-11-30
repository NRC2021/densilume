# Changelog

All notable changes to Pickle Negatives Studio will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Added

- **Embedded preview canvas on the Scan page** (GitHub #46, PR #49):
  the separate preview window is gone — a `Preview` button (Ctrl+P)
  reveals the preview inline, where exposures are drawn by hand (drag
  to draw, drag to move, corner handles to resize, Delete to remove),
  zoomed (wheel zoom at the cursor, zoom in/out/`Fit`/`100%` buttons,
  double-click an exposure to zoom to it, Ctrl+drag or middle-drag to
  pan) and scanned. `Detect Frames` auto-detection remains as a helper
  whose results become editable exposures. Per-exposure settings:
  `Brightness` and `Contrast` (-100..100) shifts and optional
  multi-pass capture (a second pass at a shifted brightness,
  auto-aligned and merged into ONE file — no more misaligned
  multi-exposure layers); labels use the owner's vocabulary
  (`Exposure 1 — 36.5 × 24.0 mm`). `Scan Selected Exposures…` scans
  each ticked exposure to its own file (`<stem>_exposure01.tiff`,
  …), keeps `_capture8` originals when a deeper output is chosen,
  routes one result to Convert and several to the Queue page, and
  stops honestly between exposures (Stop/Escape; the scan in progress
  finishes). Preview acquisition honors the source — backlit
  Transparency Unit previews cover the TPU film area (68.58 ×
  242.316 mm, live-probed) — and a new `Preview Quality` setting
  chooses `Detailed (400 dpi)` (a true 400-dpi scan, ~20–35 s live)
  or `Fast (preview mode)`.

### Fixed

- **Preview DPI mapping bug** (GitHub #45, part of PR #48): exposure
  boxes landed ~2× off because the pixel-to-mm mapping trusted the
  TIFF dpi tag — live probe: epkowa's preview mode delivers ~200×320
  dpi while the tag claims 400×400. The DPI is now computed per axis
  from requested-mm vs delivered-px (flatbed and Transparency Unit
  alike), and the tag is report-only.
- **Scan resolution silently ignored on Transparency Unit scans**
  (found in the live bug-fix round, PR #51): epkowa resets option
  values whenever `--source` changes, so any command sending
  `--resolution` before `--source` was silently scanned at the
  source's hidden defaults (300×320 dpi on the TPU; the flatbed
  escaped only because its default is 400). Every scan command now
  sets `--source`/`--film-type` before the scanning options, with a
  regression test pinning the order.

## [1.0.1] — 2026-11-29

### Added — Owner feature round (GitHub #32–#35, PRs #37–#41)

- **Output bit-depth options** (GitHub #32, PR #37): new headless
  `studio/depth.py` (+ a venv-side script) turns the 8-bit scan
  into honestly-labeled deeper output files — an 8-bit option that
  is a byte-identical copy, 16-bit grayscale (pure PIL, mode
  `I;16`, each value widened ×257 onto the full 0–65535 range),
  and 48-bit RGB / 64-bit RGBA via the sanctioned filmscan venv's
  tifffile backend (subprocess only, never imported). The input is
  never modified (verified, not assumed), conversion never raises,
  and every converted TIFF embeds an ImageDescription noting the
  upconversion. Without the venv the 48/64-bit options honestly
  drop out of the list. Live-verified: a 48-bit RGB conversion of
  a merged frame read back as bits per sample [16, 16, 16], input
  file unchanged.
- **Acquisition core: preview, per-frame and multi-pass scanning**
  (GitHub #33, PR #38): `studio/acquire.py` gained `preview_scan`
  (native `--preview=yes` full-platen scan with the real DPI read
  back from the TIFF, not assumed), `scan_frame` (mm-area scans
  with platen clamping and brightness control) and `scan_frames`
  (sequential multi-frame/multi-pass orchestration — `{index}`
  template naming, `_pN` pass suffixes, per-frame failure
  isolation, a `stop_check` hook, progress callbacks). Live-
  verified on the real V550: preview 18.9 s at read-back
  400×400 dpi (1696×3743 px, ~19 MB); a 36×24 mm frame window at
  400 dpi scanned in 16.4 s to a valid TIFF.
- **Multi-pass auto-align & merge** (GitHub #34, PR #39): new
  headless `studio/hdr.py` (+ a venv-side script). `align_passes`
  registers a moving pass to a reference — cv2 `findTransformECC`
  (EUCLIDEAN: translation AND rotation) via the filmscan venv,
  pure-PIL exhaustive translation search as the venv-less
  fallback. `merge_passes` blends passes with midrange-closeness
  weights (clipped pixels contribute nothing), Gaussian-smoothed
  to avoid seams, into ONE 8-bit TIFF; the report includes
  per-pass offsets and `rms_between_passes`. Live-verified with
  passes at brightness 0 and −40 (32.8 s for both): ECC found
  genuine mechanical drift — dx −0.43 px, dy −0.02 px, rotation ≈
  −0.006° — and corrected it; `rms_between_passes` = 33.6 proves
  the brightness-shifted pass genuinely carries different
  captured data (real information to merge, not a LUT remap).
- **Preview window with selectable frames** (GitHub #35, PR #40):
  `studio/ui/preview_dialog.py` — a modal window over the Scan
  page showing the preview scan with frames auto-detected via
  `framedetect`, drawn as clickable selectable rectangles (GTK4
  snapshot-based overlay), a synced All/None checklist, optional
  multi-pass capture (switch + extra-pass brightness offset),
  per-frame scanning to separate files with merge and depth
  applied, and an honest Stop (the frame in progress finishes;
  the session stops between frames). One result routes to the
  Convert page, several to the Queue page. The Scan page gained
  an "Output Bit Depth" ComboRow with the honest capture-is-8-bit
  subtitle and the `_capture8` post-scan convention (8-bit
  captures preserved on disk as `*_capture8.tiff`; the deep file
  takes the chosen name), plus a "Preview & Select Frames…" button
  gated on scanner health. New persisted settings: `depth_index`,
  `multiexposure_enabled`, `multiexposure_offset`. GUI smoke and
  the installed-launcher regression both pass (exit 124, zero
  GLib-GIO-CRITICAL); suite totals: 229 tests green under system
  `python3 -m unittest discover`, venv pytest 165 passed / 64
  skipped (GUI tests skip there by design).

### Added — 2026-11-29 issue sweep

- **Multi-frame strip auto-detection** (GitHub #5): new pure-Pillow
  `studio/framedetect.py` (no GTK, no numpy) finds frame boundaries in
  a full-platen strip scan via two-axis row projection — flat
  inter-frame gaps separate busy frame regions; the axis with more
  frames wins, boxes are returned in original pixels with a small
  margin, capped at 36. A "Frames" group on the Convert pane lists
  detected frames with checkboxes, and "Convert Selected Frames" runs
  every checked frame through every selected adapter, one item at a
  time so Escape stops it honestly between conversions. Frames are
  extracted to `<scan>_frames/frame_NN.tif`; the original scan is only
  ever read. The acceptance criterion is automated against synthetic
  six-frame strips (horizontal and vertical) with ±0.5 px boundary
  accuracy; corrupt inputs and single-frame scans degrade honestly.
  Detection is ~0.23 s on a 3392×4679 scan.
- **Keyboard shortcuts and accessibility** (GitHub #8): window actions
  with accelerators — `Ctrl+O` open file, `Ctrl+S` start scan (gated on
  the existing scanner-readiness sensitivity, never bypassed), `Ctrl+E`
  export (same gate), `Ctrl+1..7` switch panes, `Escape` requests a
  stop of the running conversion/queue (effective before the next
  adapter; the one in flight finishes — stated honestly in the F1
  help), `F1` shows the shortcut list. Tooltips on every interactive
  element across the five main panes; screen-reader labels via
  `update_property`; focus traversal untouched. Escape also resets
  remaining queue entries to pending. 11 new tests in
  `tests/test_shortcuts.py`, including a machine-checked
  no-conflicting-accels assertion.
- **User manual** (GitHub #9): `docs/USER_MANUAL.md` — zero to a first
  archived positive in ten explicit steps, plus honest coverage of
  installation (`./install.sh` and repo-checkout paths), the scanning
  workflow, a five-adapter comparison table, reading the Compare pane
  stats (neutrality via Mean RGB), export/archival best practices with
  the manifest contents, Dmin calibration, and eight troubleshooting
  entries (including the real quirk that picking an input via the
  Convert pane's own chooser leaves Export without a paired original).
  Every quoted label and path was verified against the source; the
  known limitations (8-bit only, no ICE, calibration preset records
  Dmin without splicing negadoctor params) are stated plainly. Linked
  from README.md; screenshots are marked TODO placeholders.
- **Installation scripts** (GitHub #6): `install.sh` and `uninstall.sh`
  at the repo root — fully user-local (no sudo), idempotent clean-copy
  install to `~/.local/share/pickle-negatives/` with a launcher at
  `~/.local/bin/pickle-negatives-studio`, a `.desktop` entry, and the
  hicolor icon. Required dependencies (python3, Pillow, GTK4 +
  libadwaita) abort the install when missing; scanimage and the
  converter adapters are honest warnings only. `uninstall.sh` removes
  exactly the four artifacts and deliberately preserves user settings.
  Verified end to end in an isolated fake `$HOME`: install → launcher
  smoke (app stays up) → uninstall (zero leftovers) → idempotent
  re-install.
- **CI pipeline** (GitHub #10): `.github/workflows/ci.yml` runs on every
  push and pull request — ruff lint (syntax errors, unused imports,
  undefined names), an import smoke check for GTK4/libadwaita and all
  `studio` modules, and the full unit test suite on Ubuntu (Python
  3.12+). No scanner or converter tool is needed: GUI tests skip
  without a display, adapter tests run on stubs, and the FilmScanKit
  license regression now skips on machines without the local project.
  Unused imports found by a pre-merge audit were removed across
  `studio/` and `tests/`.
- **ICC profile management on the Export pane** (GitHub #4): new
  `studio/icc.py` resolves the profile choice (sRGB, Adobe RGB, ProPhoto,
  custom `.icc`/`.icm` file) to validated bytes — reusing the profiles
  already on this system (`/usr/share/color/icc`), with a user-local
  override dir (`~/.local/opt/pickle-negatives/share/icc/`) searched
  first and a built-in LittleCMS sRGB fallback so the default is always
  available. The selected profile is embedded into the archived positive
  via PIL's `icc_profile` (TIFF and JPEG; the archived original scan
  stays byte-identical), and the assignment — choice, description,
  source, embedded status — is recorded in the export manifest with the
  hash of the final embedded file. Profile choice and custom file
  persist across restarts (issue #3 settings). Unavailable named
  profiles drop out of the list honestly, like unavailable adapters.
- **User settings persistence** (GitHub #3): new stdlib-only
  `studio/settings.py` stores GUI state at
  `~/.config/pickle-negatives/settings.json` — loaded at startup, saved
  atomically on every change, immune to corrupt files. The Scan
  (resolution, source), Convert/Queue (adapter checkboxes), Export
  (contact-sheet toggle, JPEG quality — new SpinRow, previously
  hardcoded 90) and Library (browse directory) pages all restore their
  state across restarts, and file/dir choosers reopen at the last used
  directories. `generate_contact_sheet` gained a `jpeg_quality` param
  and the chosen quality is recorded in export manifests.
- **Unit test suite for the five converter adapters** (GitHub #1):
  `tests/test_adapters.py` — 59 stub-based tests covering availability
  checks, input validation, conversion packaging, manifest JSON, output
  hashes, image stats and graceful missing-tool handling for NegPy,
  darktable, Negative Vibes, minilab and FilmScanKit. No scanner and no
  real converter tool is ever invoked: each adapter runs against small
  stub executables and an 8×6 TIFF fixture (the darktable adapter's snap
  plumbing runs through a fake `snap` on PATH). Runs with stdlib
  `python3 -m unittest discover -s tests` or the filmscan venv's pytest.
- **Adapter error recovery and retry logic** (GitHub #2): failed
  adapter runs are retried with configurable exponential backoff;
  missing tools and missing inputs fail fast with actionable
  suggestions; each adapter honours a configurable timeout. A
  shared "Recovery" group on the Convert and Queue pages exposes
  max retries, retry backoff and per-adapter timeout; one
  adapter's failure never blocks the remaining ones. Verified by
  `tests/test_recovery.py` and `tests/integration_recovery.py`.

### Changed

- **Project roles renamed** (2026-11-29, directed by River): **Boss
  Pickle** is now the project agent (AI coordinator, reviewer, and
  committer — this repo's agent works under that name), and **River /
  Luz** is the human account owner with ultimate authority. The Big
  Pickle coordinator persona is retired and merged into Boss Pickle
  (`AGENTS/big-pickle.md` retained as history). Living documents
  (AGENTS.md, README.md, ROADMAP.md, TASK_BOARD.md, CLAUDE.md,
  docs/standards.md, agent charters) now reflect this; historical
  records (ADRs, completed task rows, prepared-by lines) keep the names
  that were accurate at the time. Commits are now signed
  `Boss Pickle <boss-pickle@localhost>`.

- **FilmScanKit licensing resolved** (GitHub #7): the account owner's
  clean-room FilmScanKit project now carries a canonical GPL-3.0
  `LICENSE` (copyright Luz and River) plus a `THIRD_PARTY.md` notice
  keeping its bundled LaMa ONNX model under the upstream Apache-2.0
  license. `docs/LEGAL_COMPLIANCE.md` updated — no dependency remains
  unlicensed. Verified by `tests/test_filmscankit_license.py`.

### Fixed

- **Preview flag form on epkowa** (GitHub #41, part of #36): live
  verification on the real V550 found that `scanimage` rejects
  `--preview yes` — epkowa's `--preview` is a `(yes|no)` option
  that only accepts the equals form. `preview_scan` now passes
  `--preview=yes`; re-verified live (18.9 s full-platen preview,
  400×400 dpi read back from the TIFF, 1696×3743 px, ~19 MB).

- **Default `gh` token now covers issue/PR management** (GitHub #13): a
  new fine-grained PAT (Issues, Pull requests, Contents: read & write)
  replaced the read-only one, so `gh issue comment`, `gh label create`,
  `gh issue edit --add-assignee`, `gh pr create` and `gh pr merge` all
  work with the default token — verified live (V1–V6 in
  `docs/plans/issue-13-pat-scope-widening.md`), including a fresh issue
  that retains its assignee and label with no silent drops. The
  `origin` remote URL no longer embeds a classic PAT: git
  authentication goes through the `gh` credential helper
  (`gh auth setup-git`), and the classic-PAT fallback pattern from the
  #11 orchestration is retired.

- **Non-TIFF "Open With" silence** (GitHub #14): files the workflow
  cannot use are no longer silently ignored — the window raises an
  `Adw.Toast` ("Not a TIFF scan — only .tif/.tiff files can be opened",
  with a skipped count when several files arrive) over a new
  `ToastOverlay`. TIFF routing is unchanged. Covered by
  `tests/test_open_with.py`.

- **Right-click "Open With" launch crash** (GitHub #11): the app exited
  before any window appeared when a TIFF was opened from the file
  manager. The application now declares `HANDLES_OPEN`, presents the
  window, and routes opened TIFFs into the workflow — a single TIFF
  becomes the Convert page input, several TIFFs populate the Queue
  page.
- `python3 -m studio` now propagates the application exit code
  instead of always exiting 0.

### Known limitations

- **Capture is 8-bit.** The owner declined the planned one-careful
  16-bit re-test (owner decision recorded 2026-11-29); ADR-0006's
  verified capture limitation stands as final. The 16/48/64-bit
  output options are upconversions of 8-bit captures, and the UI
  and the converted files say so.
- **No infrared / hardware Digital ICE.** The epkowa option list
  exposes no IR/ICE option (probed 2026-11-29); hardware ICE is
  unreachable on this driver path and is parked as a future
  feature (see `backlog/implementation_backlog.md`).
- **Frame detection depends on visible inter-frame gaps.** On the
  owner's current strip placement the loaded strip resolved as one
  large region at default thresholds (a small sliver at tighter
  thresholds — 2 regions); individual 35 mm-style frames did not
  resolve cleanly at the 400 dpi preview. The preview window can
  still scan any detected region; adjusting the strip placement so
  the gaps between frames are visible is the practical fix, and
  sensitivity controls are parked in the backlog.

### Governance

- ADR-0007: owner feature round authorized — output depth,
  preview/frame scanning, multi-pass align & merge; ADR-0006's
  "Multi-exposure/HDR not available" row is superseded by the
  software-emulated multi-pass above.
- ADR-0006 appendix (2026-11-29): the 16-bit re-test skip (owner
  decision), the epkowa IR probe result, and the live verification
  numbers are recorded there.

## [0.0.1] — 2026-11-29

### Added — First functional release

**Pickle Negatives Studio** — a GTK4/libadwaita desktop application for
scanning, converting, comparing, and archiving photographic film negatives
on Linux.

#### Scanner acquisition
- Epson Perfection V550 detection via SANE `epkowa` backend
- 8-bit Color scanning at 400/800/1600/3200 dpi
- Flatbed and Transparency Unit sources
- Negative Film / Positive Film type selection (TPU)
- Ready-light status detection and guidance
- 16-bit is a verified limitation (ADR-0006); the app enforces 8-bit

#### Converter adapters (all five tested end-to-end)
- **NegPy** (0.71.1) — full-frame 16-bit TIFF via headless AppImage `--render`
- **darktable negadoctor** (5.4.0) — neutral-tone JPEG via in-snap CLI with
  measured-Dmin XMP preset
- **Negative Vibes** (`nv-cli`) — scan-aware cropped PPM with software dust
- **minilab** (0.10.2) — full-frame TIFF with film stock looks
- **FilmScanKit** (local) — TIFF with defect mask and inpainting

#### GUI panes (7, all functional)
- **Scan** — device detection, resolution/source/film-type, scan with progress
- **Library** — browse scan files with thumbnail grid; click to send to Convert
- **Convert** — pick adapters via checkboxes, run conversions, see results with stats
- **Compare** — side-by-side thumbnails with dimensions and colour stats; click to select
- **Export** — archive original + chosen positive with JSON manifest and optional contact sheet
- **Queue** — batch-process multiple scan files sequentially
- **Calibration** — measure film base density (Dmin) from unexposed film; generate darktable XMP preset

#### Infrastructure
- Tools persisted to `~/.local/opt/pickle-negatives/` with SHA-256 manifest
- Desktop launcher at `~/.local/bin/pickle-negatives-studio`
- `.desktop` file registered in GNOME (pin-able to dock)
- Legal compliance analysis for all dependency licenses (GPL-3.0, MPL-2.0)
- Five converter trials documented in `research/converter_trials.md`
- V550 SANE capability research in `research/epson_v550_sane.md`

### Known limitations
- 16-bit / 48-bit acquisition fails on this V550 path (`epkowa` transfer error)
- No ICE / infrared channel exposed by SANE on this device
- FilmScanKit has no license file (see `docs/LEGAL_COMPLIANCE.md`)
- darktable snap CLI wrapper is broken for direct exports; adapter uses a
  documented in-snap workaround

### Governance
- ADR-0005: implementation authorized (supersedes no-code restriction)
- ADR-0006: scope defined with SilverFast parity limits documented

---

## Planned for the next release

No fixed number yet. Open and parked work is tracked in GitHub Issues
and `backlog/implementation_backlog.md`; the next release will not be
cut until all open issues are resolved. Parked pending a Boss Pickle
decision: infrared/hardware ICE (blocked on a driver path that exposes
the IR channel) and frame-detection sensitivity controls in the
preview window.
