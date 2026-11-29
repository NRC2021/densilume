# GitHub Issues to create for v1.0.1

These are the Issues that must ALL be resolved before the 1.0.1 release.

---

## Issue 1: Add unit test suite for all five converter adapters

**Labels:** testing, priority-high

Create `tests/test_adapters.py` with tests for:
- Each adapter's `is_available()` returns correct boolean
- Each adapter's `validate_input()` handles missing/invalid files
- Each adapter's `convert()` produces a `ConversionResult` with correct fields
- Manifest JSON is written and parseable
- Output hashes are computed correctly
- Image stats are computed for real files
- Graceful handling when a tool is missing

Use `pytest` if available, or `unittest` from stdlib. Tests should not
require the actual scanner or full-size scans — use small test images.

**Acceptance criteria:** `python3 -m pytest tests/` (or equivalent) passes
with all adapters tested.

---

## Issue 2: Add error recovery and retry logic to adapters

**Labels:** robustness, priority-high

Currently, if an adapter fails (timeout, missing tool, partial output),
the GUI shows an error but doesn't offer recovery. Implement:
- Retry mechanism (configurable max retries with backoff)
- Timeout configuration per adapter
- Better error messages that suggest fixes
- Fallback: if one adapter fails, others should still complete

**Acceptance criteria:** A simulated failure (e.g. temporarily renaming
a tool binary) triggers a clear error message, and the remaining adapters
still complete successfully.

---

## Issue 3: Add user settings persistence

**Labels:** feature, priority-medium

Currently, GUI settings (last scan directory, adapter selection,
preferred resolution, etc.) are lost on restart. Implement:
- A settings file at `~/.config/pickle-negatives/settings.json`
- Load on startup, save on change
- Store: last input/output directories, adapter checkbox states,
  resolution preference, source preference, JPEG quality, contact sheet toggle

**Acceptance criteria:** Change a setting, restart the app, verify the
setting persists.

---

## Issue 4: Add ICC profile management to the Export pane

**Labels:** feature, color-management, priority-medium

Currently, exports don't assign ICC profiles. Implement:
- A profile selector in the Export pane (sRGB, Adobe RGB, ProPhoto, custom)
- Embed the selected profile in exported TIFFs using PIL's `icc_profile` parameter
- Record the assigned profile in the export manifest

**Acceptance criteria:** An exported TIFF opens in an image viewer and
shows the correct embedded ICC profile.

---

## Issue 5: Add multi-frame strip auto-detection

**Labels:** feature, priority-medium

Currently, the user must manually specify the scan area. For film strips
with multiple frames, implement automatic frame detection:
- Detect frame boundaries from the scan (sprocket holes or gaps)
- Display detected frames in the Library/Convert pane
- Allow selecting individual frames for conversion
- Allow batch-converting all detected frames

**Acceptance criteria:** A full-platen scan of a 6-frame strip is
automatically split into 6 individual frame outputs.

---

## Issue 6: Create proper installation script

**Labels:** packaging, priority-medium

Currently, the app runs from the repo checkout. Create an install script
that:
- Copies the `studio/` directory to `~/.local/share/pickle-negatives/`
- Installs the launcher to `~/.local/bin/`
- Installs the `.desktop` file and icon
- Verifies all tool dependencies are present
- Provides an `uninstall.sh`

**Acceptance criteria:** `./install.sh` on a fresh Ubuntu 26.04 results
in a working desktop application without any manual steps.

---

## Issue 7: Resolve FilmScanKit license

**Labels:** legal, priority-high

FilmScanKit at `/home/river/Applications/FilmScanKit/` has no LICENSE
file. Before the 1.0.1 release:
- Add a LICENSE file (GPL-3.0 recommended for consistency)
- Or document that FilmScanKit is for internal use only
- Update `docs/LEGAL_COMPLIANCE.md`

**Acceptance criteria:** A LICENSE file exists in FilmScanKit, or the
adapter is clearly marked as internal-use-only in the compliance doc.

---

## Issue 8: Add keyboard shortcuts and accessibility

**Labels:** UX, priority-low

Add keyboard shortcuts for common actions:
- `Ctrl+O` — open file in Convert pane
- `Ctrl+S` — start scan
- `Ctrl+E` — export
- `Ctrl+1..7` — switch panes
- `Escape` — cancel operation
- `F1` — help

Also add:
- Tooltips on all interactive elements
- Accessible labels for screen readers (`Gtk.AccessibleRole`)
- Focus traversal order

**Acceptance criteria:** All shortcuts work; tooltips display on hover.

---

## Issue 9: Write user documentation / manual

**Labels:** documentation, priority-medium

Create `docs/USER_MANUAL.md` covering:
- Installation and first run
- Scanning workflow (with screenshots)
- Choosing the right converter adapter
- Understanding the Compare pane stats
- Export and archival best practices
- Calibration (Dmin measurement)
- Troubleshooting common issues (scanner not detected, adapter failures)

**Acceptance criteria:** A new user can go from zero to their first
exported positive scan using only this manual.

---

## Issue 10: Add CI/CD pipeline

**Labels:** infrastructure, priority-low

Create `.github/workflows/ci.yml` that:
- Runs on every push and PR
- Lints Python code (ruff or flake8)
- Runs the unit test suite (from Issue 1)
- Verifies all imports work
- Does NOT require the scanner or converter tools (use mocks)

**Acceptance criteria:** A PR that breaks an import or test is flagged
by CI.
