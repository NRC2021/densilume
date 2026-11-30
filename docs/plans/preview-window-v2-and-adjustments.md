# Plan: Preview Window v2 + Pro Adjustment Round

Goal: fix the owner's live-testing complaints (free-floating preview
that covers other widgets, undiscoverable pan, hidden per-exposure
settings, garbage frame detection, no 800 dpi preview) and add the
pro-suite features the owner chose so the app competes with
SilverFast-style tools: histogram/levels, film stock profiles,
sharpening & grain, software dust & scratch "Smart Heal", and a color
picker pipette — then polish the whole app ("professional but fun").
The owner explicitly chose: **a separate preview window, "kinda like
SilverFast but more user friendly"** (this amends ADR-0008's inline
decision — ADR-0009 records it).

Constraints + conventions (from AGENTS.md — violations void the work):
- No pip, no sudo. System Python + PIL only for shipped code. The
  filmscan venv may be used via **subprocess only** (pattern:
  `studio/hdr.py` / `studio/depth.py`) as an optional accelerator.
- **Originals are never modified.** Every adjustment returns a NEW
  image/file; inputs are opened read-only. Output products get new
  paths (`_adjusted` / `_exposureNN` suffixes).
- Honesty rules: "Smart Heal" is software defect detection + repair —
  there is NO infrared channel on the V550 (ADR-0006). NO "AI" or
  "Digital ICE" claims anywhere. Film profiles are *inspired by* stock
  characteristics — never manufacturer data.
- Studio modules stay import-light (stdlib + PIL + gi where needed).
  Never import numpy/cv2 directly in studio code.
- Capture stays 8-bit (ADR-0006, final). `--preview` flag form is
  `--preview=yes` (PR #41). epkowa option order: **source + film-type
  FIRST, then scanning parameters** (PR #51 — epkowa resets options on
  source change). Regression tests pin the command order.
- Git: `PATH="$HOME/.local/bin:$PATH" git ...`, commit as
  `Boss Pickle <boss-pickle@localhost>`, `type: description`.
- Tests must pass: `python3 -m unittest discover -s tests` (system
  python) and `/home/river/.venvs/filmscan/bin/python -m pytest tests/ -q`.
  Ruff is NOT available locally (CI enforces it) — check for unused
  imports manually before pushing.

Blocks: A, B, C (wave 1, parallel) → D (wave 2) → E + docs (wave 3)
→ live verification F. GitHub issues: A=#52, B=#53, C=#54, D=#55,
E=#56.

---

## Block A — Image adjustment engine (issue #52)

Goal: pure image-processing modules every UI feature will call.
Context: no GTK here at all — headless-testable exactly like
`studio/icc.py`. PIL only (`ImageFilter.MedianFilter`,
`ImageFilter.UnsharpMask`, point ops). No venv, no numpy.

Scope — CREATE `studio/adjust.py`, `studio/filmprofiles.py`,
`tests/test_adjust.py`, `tests/test_filmprofiles.py`. Touch NOTHING
else. Do not modify `hdr.py`, `depth.py`, `acquire.py`, any UI file.

### `studio/adjust.py` — exact contract

All functions take a `PIL.Image` and return a NEW `PIL.Image`; the
input is never mutated or closed. `ValueError` on invalid parameters
(a programming error); otherwise no exceptions on valid input.

```python
def histogram(image) -> dict
    # {"red": [256], "green": [256], "blue": [256], "luma": [256]}
    # counts per bucket; luma = Rec.601 integer approximation.

def levels(image, black=0, mid=1.0, white=255) -> Image
    # black/white: 0..255 ints, black < white. mid: gamma 0.1..10.0.
    # Per-channel LUT: out = 255 * ((in-black)/(white-black)) ** (1/mid),
    # clamped 0..255.

def unsharp_mask(image, radius=2.0, amount=1.0, threshold=3) -> Image
    # PIL ImageFilter.UnsharpMask wrapper; radius 0.1..100,
    # amount 0..10, threshold 0..255.

def reduce_grain(image, strength=3) -> Image
    # Median filter; strength 1..7 (odd kernel size, forced odd).
    # strength 0 returns a copy unchanged.

def detect_defects(image, sensitivity=50) -> list[dict]
    # Top-hat detection: defects = bright/dark specks surviving a
    # median background subtraction. sensitivity 0..100 (50 default).
    # Returns [{"x": int, "y": int, "w": int, "h": int}] in image px,
    # at most 500 boxes (largest first), never overlapping by >50%.

def smart_heal(image, sensitivity=50) -> Image
    # detect_defects + repair each box by median fill from its ring of
    # surrounding pixels. Returns a new image. SOFTWARE ONLY — the
    # V550 exposes no infrared channel (ADR-0006).

def white_balance_gains(sample_rgb) -> tuple
    # (r, g, b) float gains that neutralize sample_rgb to its luma:
    # gain_c = luma / max(sample_c, 1). Raises ValueError on empty
    # sample or all-zero.

def apply_white_balance(image, gains) -> Image
    # Per-channel multiply, clamped. gains = (r, g, b) floats.
```

### `studio/filmprofiles.py` — exact contract

```python
PROFILES  # list of dicts, module constant:
    # {"id": str, "name": str, "kind": "color"|"bw",
    #  "base_rgb": (r,g,b) 0..255 hint, "contrast": float 0.5..2.0,
    #  "warmth": float -1.0..1.0, "note": str}

def list_profiles() -> list[dict       # deep copies of PROFILES
def get_profile(profile_id) -> dict    # KeyError with clear message
def apply_profile(image, profile_id, strength=1.0) -> Image
    # Composes: base neutralization toward base_rgb, contrast curve,
    # warmth shift. strength 0.0 = copy, 1.0 = full effect.
```

Include exactly these 8 profiles: portra-400, portra-800, ektar-100,
gold-200, ultramax-400 (color); hp5-plus, tri-x-400, delta-400 (bw).
Every profile carries `"note": "inspired by stock characteristics —
not manufacturer data"`.

Steps: write the two modules first (docstrings in repo style, module
docstring states issue link + honesty notes), then tests.
Tests: histogram bucket-sum equals pixel count; levels endpoints map
0→0/255→255; gamma mid>1 brightens mid-gray; unsharp/grain return
new images and input is untouched (compare bytes before/after);
detect_defects finds injected specks on synthetic noise-free images
and returns [] on clean images; smart_heal reduces defect contrast;
white_balance_gains neutralizes a known color cast; every profile
applies at strength 0 (copy) and 1 (changed); unknown profile raises
KeyError; all 8 profile ids present and unique.

Verify:
```
python3 -m unittest tests.test_adjust tests.test_filmprofiles -v
python3 -m unittest discover -s tests
/home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
```
Done: both suites green, no other file changed
(`git status --short` shows only the 4 scoped files), module imports
are stdlib+PIL only.

Depends on: none.

## Block B — Detection v2 (issue #53)

Goal: `detect_frames` finds INDIVIDUAL PHOTOS, not whole strips; kill
the degenerate sliver; expose sensitivity (unparks OFR-002).

Context: the owner's real preview (1072×3815 px, computed ≈397×400
dpi) resolved as two 26×242 mm strip boxes + one 0.0×2.2 mm sliver.
Root causes, measured: (1) the algorithm splits ONE axis only, so a
side-by-side pair of strips each containing stacked photos merges;
(2) `min_gap_ratio=0.015` needs a ≥53 px gap on a 3559-px axis while
real inter-frame gaps are ≈2 mm ≈ 31 px at 400 dpi — gaps shorter
than the floor are invisible; (3) no minimum physical size filter.

Scope — MODIFY `studio/framedetect.py`, `tests/test_framedetect.py`.
Touch NOTHING else. `extract_frame` stays as-is. Do NOT touch UI.

### Contract (v2, additive)

```python
def detect_frames(image_path, options=None) -> dict
```
Return shape unchanged: `{"frames": [{x0,y0,x1,y1}...], "axis",
"width", "height", "count", "error", "note"}` with `count ==
len(frames)` ALWAYS. Add one key: `"strips": int` (bands found on the
chosen orientation). `axis` now reports the strips' long axis
("vertical" = strips run up-down, photos stacked).

New `options` keys (all optional; legacy keys keep working):
- `dpi`: `(xdpi, ydpi)` floats. When given, gaps and minimum sizes
  are computed in millimetres (the honest way).
- `sensitivity`: int 0..100 (default 50). Mapped by linear
  interpolation through this table (s → flat_threshold, min_gap_ratio,
  min_frame_ratio): 0 → (0.50, 0.030, 0.120); 50 → (0.35, 0.004,
  0.040); 100 → (0.22, 0.0015, 0.020). Legacy explicit keys override
  the mapped values.
- `min_gap_mm` (default 0.8), `min_frame_mm` (default 10.0): used
  when `dpi` is given. Convert to px per axis and use those floors.

Algorithm (prescriptive):
1. Thumbnail as today (`ANALYSIS_WIDTH`, LANCZOS, `scale`).
2. Per-line stddev for BOTH axes as today; `flat[]` per axis.
3. Strip bands on both axes: runs of non-flat lines separated by flat
   runs ≥ the gap floor. Orientation = the axis with FEWER bands
   (strips are fewer than photos); tie → vertical.
4. For each band, run the same flat/gap analysis on the OTHER axis
   restricted to the band → photo regions. Box = band × region.
5. Filters: drop boxes with either side below the frame floor
   (`min_frame_mm`→px, or `min_frame_ratio` fallback — this kills the
   0.0×2.2 mm sliver); drop boxes from bands whose mean line stddev is
   below `0.15 × global_std` (blank/unexposed strip → zero photos —
   the owner's "one of them's not even there"); cap at `max_frames`
   keeping the largest by area, restore reading order.
6. Legacy single-axis path is REPLACED by this; keep legacy option
   keys honored (map `min_gap_ratio` etc. into the same params).

Steps: implement, then extend `tests/test_framedetect.py` (keep all
existing tests passing — if an existing test pins the old
single-axis behavior on a multi-strip image, update it and say so in
the PR). Add tests with synthetic images (PIL-drawn):
two vertical strips of 3+3 stacked photos with ~2 px gaps → 6 boxes,
each ≈ one photo (assert box centers within ±0.5 photo heights);
blank strip beside a real one → only the real strip's photos; a
0×30 px sliver band → no sliver box; `count == len(frames)`;
`sensitivity` 0 vs 100 changes results on a marginal image;
`dpi`-based mm floors reject sub-10 mm boxes; legacy options still
accepted; `strips` key correct; never-raises contract holds for a
truncated file (error dict).

Verify:
```
python3 -m unittest tests.test_framedetect -v
python3 -m unittest discover -s tests
```
Done: green, only the 2 scoped files changed.

Depends on: none.

## Block C — 800 dpi preview quality (issue #54)

Goal: `preview_scan` gains `quality="ultra"`.

Scope — MODIFY `studio/acquire.py` (additive), CREATE
`tests/test_acquire_quality.py`. Nothing else.

Contract:
- `quality="ultra"` → normal scan (`--mode Color --depth 8
  --format tiff`) at `--resolution 800`, NO `--preview` flag.
  `quality="detailed"` (400) and `"fast"` (`--preview=yes`) unchanged.
- Invalid quality strings still raise `AcquisitionError` BEFORE any
  scanner contact (extend the existing validation to include "ultra").
- Computed per-axis DPI logic unchanged (never the TIFF tag).
- **Command order invariant (PR #51):** in every command built here,
  `--source` and `--film-type` come FIRST, then all scanning
  parameters. Keep the existing order-pinning tests passing.
- Docstrings updated to describe the three quality modes + note the
  expected full-TPU scan time at 800 dpi (~60–120 s) for UI tooltips.

Tests in `tests/test_acquire_quality.py` (stub `subprocess.run` like
`tests/test_acquire_frames.py` does): ultra sends `--resolution 800`
and no `--preview`; detailed/fast unchanged; invalid raises before
subprocess is touched; option order preserved for all three modes.

Verify:
```
python3 -m unittest tests.test_acquire_quality tests.test_acquire_frames -v
python3 -m unittest discover -s tests
```
Done: green, only the 2 scoped files changed.

Depends on: none.

---

## Block D — Preview window v2 (issue #55) — WAVE 2

Goal: the SilverFast-style-but-friendly SEPARATE preview window that
fixes every live complaint, wiring A/B/C.

Scope — CREATE `studio/ui/preview_window.py`, `studio/ui/histogram_widget.py`,
`tests/test_preview_window.py`, `tests/test_histogram_widget.py`;
MODIFY `studio/ui/preview_canvas.py`, `studio/ui/scan_page.py`,
`tests/test_preview_canvas.py` (and `tests/test_scan_page_depth.py`,
`tests/test_settings.py`, `tests/test_shortcuts.py` ONLY if widget
counts/wiring force it — call such edits out in the PR). Nothing else.

### D1 — `preview_canvas.py` fixes (same module, its tests updated)
- **Fit bug (the "free-floating" report):** `MIN_ZOOM` 0.2 → 0.02 so
  a 3815-px-tall preview can actually fit; `zoom_at_cursor` clamps to
  `[0.02, MAX_ZOOM]`. `zoom_fit` must always be able to fit the whole
  image.
- **Tool modes:** constructor gains `set_tool("draw"|"pan"|"pick")`,
  default "draw". `pan`: left-drag pans (the "can't move it around"
  fix — no Ctrl/middle-drag required; those still work). `pick`:
  left-click calls `on_pick(x, y)` with PREVIEW-px coords; no box
  drawing. `draw`: current rubber-band/move/resize behavior.
- `on_pick` hook: plain callable or None (like the other hooks).
- Cursor updates per tool (default / grab / crosshair) via
  `set_cursor_from_name` when realized.

### D2 — `studio/ui/histogram_widget.py` (new, GTK4 snapshot, NO cairo)
- `HistogramWidget(Gtk.Widget)`: `set_source(pil_image_or_None)`,
  `set_levels(black, mid, white)`, `on_levels_changed(black, mid,
  white)` callback fired on drag; renders R/G/B histograms (50%
  alpha overlay) + level markers as snapshot rects — same technique
  as `PreviewCanvas` (no `python3-gi-cairo` on this system).
- Pure helpers module-level and headless-tested:
  `histogram_to_points(counts, width, height) -> [(x, y)...]` and
  `clamp_levels(black, mid, white) -> (int, float, int)`.

### D3 — `studio/ui/preview_window.py` (new) `PreviewWindow(Adw.Window)`
Transient for the main window, non-modal, default 1280×800, title
"Preview — Pickle Negatives Studio".
- **Left:** `Gtk.ScrolledWindow` (h+v scrollbars) wrapping the
  `PreviewCanvas` — the canvas gets `set_size_request` = preview px
  size × zoom via its own measure override OR simply fills the
  viewport with its own pan/zoom (keep the canvas's internal
  transform; the ScrolledWindow provides the "contained" feel and
  keyboard/scrollbar access; wire scrollbars to the canvas pan via
  `Gtk.Adjustment` if straightforward — if the canvas keeps internal
  pan, disable scrollbars and rely on the Pan tool + wheel zoom;
  EITHER is acceptable, but the preview must NEVER draw outside its
  container).
- **Top toolbar:** tool toggle (Draw / Pan / Pick Color), zoom out /
  zoom in / Fit / 100%, Detect Frames button + **Sensitivity**
  `Gtk.Scale` (0..100, default 50) in a popover, Preview Quality row
  is NOT here (it lives on the Scan page).
- **Right sidebar** (`Gtk.Box`, ~340 px, scrollable):
  - Exposure list: row per exposure — checkbox, name
    ("Exposure 1"), size label from `format_exposure_label`, select
    on click. **"+ Add Exposure"** button appends a 36×24 mm box
    centered in the current view (via `add_exposure_px`).
  - Selected-exposure settings, ALWAYS VISIBLE (no hidden group —
    the "can't adjust each settings" fix), in an `Adw.PreferencesGroup`
    titled "Exposure Settings": Brightness, Contrast (SpinRows,
    -100..100), Multi-pass switch + offset SpinRow (as today),
    **HistogramWidget** fed by the preview crop of the exposure's px
    box, **Levels** (black/mid/white via the histogram's sliders),
    **Film profile** `Gtk.DropDown` (from `filmprofiles.list_profiles()`,
    first entry "None"), **Sharpen** SpinRow (amount 0..10), **Grain
    reduction** SpinRow (0..7), **Smart Heal** switch + sensitivity
    SpinRow (0..100), **White balance** row showing current gains +
    a "Reset" button (set by the pipette).
  - Buttons: **Test Scan** (scans ONLY the selected exposure's mm box
    at the Scan page's current resolution/settings via
    `acquire.scan_frame`, applies that exposure's software adjustments
    to a `_test.tiff` in the cache dir, and shows the result in a
    simple `Adw.Window` with a `Gtk.Picture`, label of settings used,
    and a note "originals are never modified"), **Scan Selected
    Exposures…** (existing per-exposure flow from scan_page — MOVE
    that session code into preview_window or keep it in scan_page and
    call it; your choice, tests must cover it), **Stop**.
- **Status bar** (bottom): live RGB + mm readout under the cursor
  (motion hook → sample the preview image pixel) and the exposure
  count. The count label must always equal the list length
  (fixes the "2 exposures detected" vs 3 rows bug).
- Per-exposure settings dict gains these keys (extend the existing
  exposure dict in `preview_canvas.make_exposure`, defaults):
  `"levels": (0, 1.0, 255)`, `"profile": None`, `"sharpen": 0.0`,
  `"grain": 0`, `"heal": False`, `"heal_sensitivity": 50`,
  `"wb_gains": None`. Keep `px/mm/checked/brightness/contrast/
  multipass`.
- Software adjustments apply at scan time, in this order, each on a
  NEW file (originals sacred): `smart_heal` (if enabled) →
  `apply_white_balance` (if gains) → `apply_profile` (if set) →
  `levels` → `reduce_grain` (if >0) → `unsharp_mask` (if >0), written
  as `{stem}_adjusted.tiff` next to the capture (or into the output
  dir), and the result feeds the existing depth conversion. If NO
  adjustments are set, no `_adjusted` file is produced.

### D4 — `scan_page.py` rewiring
- Delete the inline preview section (`_build_preview_section` body):
  **Preview** button and **Ctrl+P** now open `PreviewWindow`
  (create once, reuse; pass the current settings + a callback for
  scan completion). The Scan page keeps Scanner Status, Scan Settings
  (Resolution, Source, Film Type, Output Bit Depth, **Preview Quality
  now: Fast / Detailed (400 dpi) / Ultra (800 dpi)** — ultra sends
  `quality="ultra"`, tooltip: "sharp enough to pinpoint frames;
  full TPU area takes ~60–120 s"), Output, Start Scan.
- "Scan Selected Exposures…" flow keeps its exact file naming
  (`{stem}_exposureNN.tiff`, `_capture8` preserved) and multi-pass
  merge behavior (issue #46 acceptance must not regress).

Interaction spec (no judgment calls):
- Draw mode: drag empty space → rubber band → new exposure (as
  today). Drag inside box → move. Corner handles → resize.
  Double-click box → `zoom_to_exposure`. Delete → remove.
- Pan mode: left-drag pans; wheel still zooms at cursor.
- Pick mode: left-click → `on_pick` → window reads the pixel from
  the preview image, shows "RGB(r, g, b) at (x mm, y mm)" in the
  status bar and offers "Use as white balance" (computes gains via
  `white_balance_gains` and stores on the SELECTED exposure; if no
  exposure is selected, the gains go to a window-level default
  applied to newly added exposures).

Tests: histogram pure helpers; levels clamp; preview_canvas tool
modes + MIN_ZOOM fit (a 3815-px-tall texture at fit must have
zoom ≤ 0.2 and the drawn rect within the widget); window builds
headless (`dbus-run-session` smoke like
`tests/test_preview_window.py` pattern from the old
`test_preview_dialog.py` if present — GTK widgets can be
constructed in tests without a display when `Gtk.init` succeeds
under the suite; scanner calls stubbed exactly as
`tests/test_scan_page_depth.py` stubs them); adjustment-order
function unit-tested; exposure dict new keys default correctly;
"Add Exposure" creates a selectable box; count label == list length.

Verify:
```
python3 -m unittest discover -s tests
/home/river/.venvs/filmscan/bin/python -m pytest tests/ -q
dbus-run-session -- timeout 5 python3 -m studio   # exit 124, no CRITICALs
```
Done: both suites green, smokes clean, no file outside scope changed.

Depends on: A (#52), B (#53), C (#54).

## Block E — UI polish pass (issue #56) — WAVE 3

Goal: "professional but fun" — no behavior changes.
Scope — MODIFY `studio/main.py`, `studio/ui/window.py`,
`studio/ui/scan_page.py`, `library_page.py`, `convert_page.py`,
`compare_page.py`, `export_page.py`, `queue_page.py`,
`calibration_page.py`, `recovery_options.py`, `preview_window.py`,
`preview_canvas.py`; CREATE `studio/ui/style.css`, optionally
`tests/test_style.py`. Nothing else.

Steps: load `style.css` via `Gtk.CssProvider` in `main.py`
(`Gtk.StyleContext.add_provider_for_display`); consistent symbolic
icons per page; `Adw.ViewStack`/`Revealer` transitions where trivial;
`Adw.Toast` confirmations on user actions that currently fail silently
(open/save/scan start/stop); friendly empty states (icon + one-line
hint) on Library, Queue, Compare, Export, Convert; spacing/header
consistency (`Adw.PreferencesGroup` titles + descriptions); the
preview window gets the same treatment. Keep it restrained: rounded
cards, accent color, generous spacing — fun through friendliness, not
mascots. Update ONLY test assertions that count widgets/classes.

Verify:
```
python3 -m unittest discover -s tests
dbus-run-session -- timeout 5 python3 -m studio
dbus-run-session -- timeout 8 ~/.local/bin/pickle-negatives-studio ~/Downloads/Test.tiff
```
Done: suites green, smokes exit 124 with zero GLib-GIO-CRITICAL.

Depends on: D (#55).

## Block G — Docs (background, wave 3)

Scope — MODIFY `CHANGELOG.md` (Unreleased: Added/Changed/Fixed),
`docs/USER_MANUAL.md` (preview window chapter: tools, per-exposure
settings, test scan, sensitivity, 800 dpi, honesty notes), README if
screenshots/feature list referenced. Depends on D+E merged. No code.

## Block F — Live verification + fix round (orchestrator, wave 3)

With the owner at the scanner: preview at 400 AND 800 dpi on real
strips in the TPU; detection v2 against the owner's real strips
(expect individual photos, zero slivers, blank-strip exclusion);
draw/pan/pick tools; test scan + per-exposure settings; multi-pass +
`_adjusted` output; GUI smoke + launcher regression + both suites;
fix whatever the live round finds (each fix = regression test + PR).

---

Dependency graph: (A ∥ B ∥ C) → D → (E ∥ G) → F.

Merge intent:
- Wave 1 merges in any order (disjoint files), full suite after EACH.
- D merges only after A+B+C are on main; D's worktree must branch
  from post-merge main.
- E and G both branch from post-D main; E merges first, G second
  (G is docs-only, conflicts limited to CHANGELOG — resolve in
  favor of keeping both entries).
- Conflict resolution intent: never revert another block's feature
  code; prefer the later block's UI text, the earlier block's API.

Acceptance criteria (task level):
1. Owner's five complaints fixed: contained preview (never draws over
   other widgets), easy pan, always-visible per-exposure settings,
   individual-photo detection, 800 dpi preview option.
2. All selected pro features present and honestly labeled.
3. `python3 -m unittest discover -s tests` + venv pytest green; CI
   green (imports + lint + tests); GUI + launcher smokes exit 124
   with zero GLib-GIO-CRITICAL.
4. Originals never modified anywhere (asserted in tests).
5. Issues #52–#56 closed via PRs; TASK_BOARD/CHANGELOG/USER_MANUAL
   updated. No release cut (owner did not request one).
