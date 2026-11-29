# Changelog

All notable changes to Pickle Negatives Studio will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Added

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

### Added

- **Adapter error recovery and retry logic** (GitHub #2): failed
  adapter runs are retried with configurable exponential backoff;
  missing tools and missing inputs fail fast with actionable
  suggestions; each adapter honours a configurable timeout. A
  shared "Recovery" group on the Convert and Queue pages exposes
  max retries, retry backoff and per-adapter timeout; one
  adapter's failure never blocks the remaining ones. Verified by
  `tests/test_recovery.py` and `tests/integration_recovery.py`.

### Fixed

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

## Planned for [1.0.1]

See GitHub Issues for the full task list. The next release will not be cut
until all open issues are resolved. Key targets — status after the
2026-11-29 issue sweep:
- Unit test suite for all adapters — **done** (#1, PR #19)
- Error recovery and retry logic — **done** (#2, PR #17)
- User preferences / settings persistence — **done** (#3, PR #19)
- ICC profile management — **done** (#4, PR #23)
- Multi-frame strip auto-detection — **done** (#5)
- Proper installation script — **done** (#6, PR #25)
- Keyboard shortcuts and accessibility — **done** (#8, PR #27)
- User documentation / manual — **done** (#9, PR #26)
- CI pipeline — **done** (#10, PR #24)
- Bytecode untracking — **done** (#15, PR #20)
- Non-TIFF Open With toast — **done** (#14, PR #22)
- Remaining: #13 (fine-grained PAT scopes — account owner action on
  GitHub)
