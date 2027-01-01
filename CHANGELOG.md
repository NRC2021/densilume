# Changelog

All notable changes to Densilume Studio will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Added

- **Loading screen while the app starts** (GitHub #176). The window
  now opens at once under a dark overlay with a spinner and a list of
  what the app is checking: the scanner, the converters and 48/64-bit
  output support. Each check adds a line when it starts and one when
  it finishes (or fails), and the overlay closes when the last one has
  answered. The checks used to run on the UI thread, where the
  scanner's `scanimage -L` (run twice, up to 30 s each) froze the
  window until GNOME offered to force-quit it. They now run in
  parallel on worker threads (`studio/startup.py`, GTK-free, 45 s
  deadline per check), and the overlay is `studio/ui/loading_overlay.py`
  (`Adw.Spinner`, or `Gtk.Spinner` before libadwaita 1.6; no GIF
  asset). The scanner check runs `scanimage -L` once
  (`acquire.find_ready_scanner`); `Refresh` also runs off the UI
  thread, holds `jobs.SCANNER_LOCK` and keeps `Start Scan` and `Preview`
  off until it answers, and it is refused with a toast while anything
  is scanning, so a scan never starts alongside `scanimage -L`; the Convert and Queue panes share one converter check, so
  `minilab --version` runs once per startup instead of twice; and a
  saved 48/64-bit output depth is restored once the venv check has
  found it. While the overlay is up the panes are insensitive and the
  window shortcuts are disabled; the header bar stays live. Tests:
  `tests/test_startup.py` (15), `tests/test_loading_overlay.py` (20).

- **Local lint for agents** (GitHub #146). `scripts/install_ruff.sh`
  installs the pinned Ruff 0.17.6 standalone binary user-locally
  (`~/.local/opt/densilume-dev/ruff-0.17.6/`, linked at
  `~/.local/bin/ruff`). There is no pip and no sudo; the script checks
  the download's SHA-256, refuses a mismatch, and does nothing when
  that version is already installed. `scripts/lint.sh` runs CI's exact
  lint (`ruff check --select E9,F401,F821,F823 studio/ tests/`) and warns
  when the installed ruff is not the pinned version. CI now
  pins the same Ruff version. Ruff is MIT and development-only; its
  licence note is in `docs/LEGAL_COMPLIANCE.md`.

- **Per-channel levels, histogram views and clipping indicators**
  (GitHub #77, PAR-10). The `levels` op gains optional `r`/`g`/`b`
  overrides, each `[black, mid, white]` (absent or `None` means the
  channel follows the master values). The op stays version 1, and the
  new params are additive with identity defaults, so a master-only
  recipe renders byte-identically to before (golden test untouched;
  pinned again on all 256 inputs). Levels on R alone leave G and B
  byte-identical. The Levels card gains `Channel:` (`RGB` / `R` / `G` /
  `B` / `Luma`), a `Stacked` view, numeric `Black point` / `Mid gamma`
  / `White point` rows, per-channel `Red levels` / `Green levels` /
  `Blue levels` rows with `Use master levels`, and a `Show clipping`
  toggle that marks the pixels the live preview clips (red at 0, blue
  at 255) in both the Preview window and the Edit pane. Display only:
  no saved file carries the marks (`levels.clipping_mask`,
  `levels.overlay_clipping`, `AdjustmentPanel.decorate_live_result`).
  **Preview window:** scans apply the per-channel values too, since
  #158. In the Edit pane the Levels histogram now shows
  the open file, and on a greyscale (`L`) file the view stays on `RGB`
  with the per-channel rows hidden, since a grey file cannot render
  per-channel levels. Documented in `docs/USER_MANUAL.md`.
  Suite 1090 OK. (#77)

- **Parity round 2 preparation (PAR-10..36):** the shared op-parameter
  schema gains `bool` and `points` kinds (bool rejects ints; points are
  lists of numbered entries with entry-count bounds), the canonical op
  order gains the tone/colour slots and a measurement-only
  `densitometer` slot, and the registry tests are future-proofed so the
  new ops can register without touching the pinned legacy fixtures.

- **Tone curves, master and R/G/B** (GitHub #78, PAR-11). New `curves`
  op (`studio/ops/curves.py`): four independent gradation curves —
  `master` plus `r`/`g`/`b` — through control points `[in, out]`,
  interpolated with a Fritsch–Carlson monotone cubic (monotone points
  give a monotone curve with no overshoot) and sampled to 256 entries
  per channel, so the op joins the render engine's fused LUT run
  (render equals sequential application within 0.5 LSB). The
  colour-channel curves apply first and the `Master` curve last. The
  default is identity, and so is any curve whose points all sit on the
  straight-through diagonal. The `AdjustmentPanel` gains a `Curves`
  card (new `studio/ui/tools/curves_panel.py`): a curve drawn over the
  live histogram — `Curves — click the curve to add, drag to move,
  right-click to delete` — with a `Channel` dropdown (`Master`, `Red`,
  `Green`, `Blue`), a `Preset` dropdown (`Linear`, `Light S`, `Strong
  S`) and `In` / `Out` entries for the selected point. 55 new tests
  (`tests/test_curves.py`). Scans from the Preview window apply the
  curve too, since #158. In the Edit pane the Levels/Curves histograms
  now show the open file, and on a greyscale (`L`) file `Channel` is
  locked to `Master` (its tooltip says why), since a grey file cannot
  render per-channel curves; curve points keep whole-number `In` values.
  (#78)

- **Edit workspace: edit existing files without a scanner** (GitHub
  #75, PAR-05, the last M0 item). The eighth sidebar pane `Edit`
  (`Ctrl+8`) opens TIFFs from its own `Open Files…` button and from
  Library (`Open in Edit`), Convert (`Open in Edit` on the input row,
  `Edit` on a passing result row) and Compare (`Edit Selected
  Output`); `handle_opened_files`/`Open With` routing is unchanged.
  A live preview (the #73 controller: debounced, generation-checked,
  rendered on a worker thread) sits beside the reusable
  `AdjustmentPanel`; `Before`/`After` and zoom controls drive the
  pan/zoom canvas. `Save Edited Copy` writes a NEW
  `<stem>_edited.tiff` (the first free `-2`, `-3`, … name — never an
  overwrite) plus the source's `.densilume.json` settings sidecar;
  the original file is never modified (byte-compare tests).
  `Apply Preset to All Files…` batch-saves every open file with an
  honest `Stop` (the running file finishes). New modules:
  `studio/edit_io.py` (`edited_output_path`, `open_for_edit`,
  never-raise `save_edit` / `apply_preset_to_files`) and
  `studio/ui/edit_page.py`. (#75)
- **Copy, paste and named setting presets** (GitHub #75). The
  `RecipeToolbar` — `Copy Settings`, `Copy Selected Settings…`,
  `Paste Settings`, `Presets` — is shared by the Edit pane and the
  Preview window and carries one app-wide recipe clipboard; a partial
  paste or preset only adds or replaces settings, never removes one
  (whole-recipe paste replaces the set). Presets are named partial
  recipes, one atomic JSON file each under
  `~/.config/densilume/presets/` (backlog APP-006) — new pure module
  `studio/presets.py` with sanitised file names (traversal can never
  survive). In the Preview window the toolbar copies settings between
  exposures. (#75)
- **Undo/redo for settings in the Edit pane** (GitHub #75).
  `Ctrl+Z` / `Ctrl+Shift+Z` (and the `Undo (Ctrl+Z)` / `Redo
  (Ctrl+Shift+Z)` toolbar buttons) step through the last 100 settings
  states per open file — stored as recipe snapshots, so an undo
  restores a state exactly; a slider drag coalesces into one step and
  a paste or preset is one undoable step. New pure module
  `studio/recipe_edit.py` (`pick_ops`, `merge_ops`, `RecipeHistory`,
  `RecipeClipboard`). (#75)

- **Edit recipe schema v1 and op registry** (GitHub #71, PAR-01, the
  first M0 item of the SilverFast parity work). `studio/recipe.py`
  defines the versioned JSON recipe `densilume.recipe/1`: a source
  block (path, SHA-256, size, kind), an ordered list of versioned edit
  ops, and an output block. It loads, saves (atomic; only `.json`
  paths, so a recipe can never overwrite an image) and validates
  strictly: an unknown schema, op, version or key, an out-of-range
  parameter, or ops out of order raise ValueError. `studio/ops/`
  holds the op registry and the canonical op order: geometry → defect
  repair → invert → neutral/WB → film look → levels → curves → colour
  → adaptive contrast → grain → sharpen. Film looks sit after white
  balance and before levels (owner decision, 2026-11-30). The six
  existing adjustments (smart heal, white balance, film profile,
  levels, grain reduction, sharpen) are ported as version-1 ops with
  no algorithm change. 68 new tests (`test_recipe`, `test_ops`,
  `test_exposure_golden`).
- **Recipe render engine with LUT fusion** (GitHub #72, PAR-02).
  `studio/render.py` provides whole-recipe and partial (`upto`) rendering,
  bounded live-preview proxies, and a never-raise 8-bit TIFF file API.
  Consecutive per-channel float LUTs are composed without intermediate
  rounding and applied once through Pillow; spatial and non-LUT ops break a
  run. The before image (`upto=0`) and identity recipe leave their input
  untouched. Rendered TIFFs name the recipe's canonical-JSON SHA-256 in
  ImageDescription, and output-over-source aliases are refused. Deeper output
  depths report an honest unsupported result until PAR-06. 18 new headless
  tests cover every 8-bit LUT input, original-file bytes, failure results and
  metadata.

- **Recipe sidecars** (GitHub #74, PAR-04): settings survive. When an
  exposure with adjustments is scanned, its edit recipe is written
  beside the capture as `<capture>.densilume.json` — always a new
  file; the capture is never modified (and a stale sidecar of the
  same name is rewritten so it never describes a previous capture).
  The `_adjusted.tiff` ImageDescription names the recipe's SHA-256
  hash (the canonical-JSON recipe hash, stable across a save/load
  round trip). The preview window's `Saved settings` row gains
  `Save Settings to Capture` and `Load Settings from Capture…`: a
  missing or corrupt sidecar falls back to defaults with a toast and
  never crashes. The Convert pane (including "Open With" and Library
  double-click) shows a capture's saved settings in a `Saved settings`
  row — shown, not applied; converters still receive the untouched
  file — and the Library status line summarises them. Export archives
  the sidecar beside the original and `export_manifest.json` gains a
  `recipe` entry recording its schema, canonical recipe hash, steps
  and file hash (`null` when there is no sidecar; an unreadable one is
  noted and not archived). 34 new tests (`test_recipe`,
  `test_export_recipe`, `test_preview_window`, `test_recipe_reopen`).

- **Persistent venv worker and 16/48-bit output** (GitHub #76, PAR-06).
  `studio/venv_worker.py` keeps **one** long-lived filmscan-venv
  subprocess (`studio/venv_worker_script.py`) speaking line-delimited
  JSON over stdin/stdout, so repeated deep renders no longer pay Python
  and numpy start-up every call. Measured on this host: **cold 0.09 s,
  warm 0.003 s**. The worker has an availability probe, per-request
  timeouts and restart-on-crash — a request interrupted by a crash is
  reported as failed and never silently retried against stale image
  paths. The venv script stays standalone and never imports `studio`.
  `render_file` gains `depth="16"` (16-bit grayscale) and `depth="48"`
  (16 bits per channel), applying the recipe's **fused float LUTs** at
  full precision through numpy and writing with tifffile. Without the
  venv — or for a recipe carrying an op the high-bit path cannot
  transport — the call falls back to the PIL 8-bit path and **says so**
  in the result dictionary; it never downgrades silently. Deep files are
  labelled as honest upconversions: capture is 8-bit (ADR-0006) and the
  ImageDescription states it next to the recipe hash. The 8-bit path is
  byte-identical to before, pinned by the unchanged golden test.

  *Acceptance criterion corrected (plan §5.1).* The issue's original
  test asked for "more than 256 distinct levels per channel" from an
  8-bit gradient, which is impossible: a per-channel 256-entry LUT maps
  N distinct inputs to at most N distinct outputs at any bit depth. The
  corrected tests assert what is true — a value-generating step (the
  worker's spatial pass) survives at depth and an 8-bit write loses it
  (measured: 7254 distinct levels per channel against the source's
  214), while a pure LUT run is asserted to stay bounded by its source.
  13 new tests (`test_venv_worker`).

- **Live adjustment preview in the Preview window** (GitHub #73,
  PAR-03). The six software adjustments (levels/histogram, film
  profile, sharpen, grain, Smart Heal + sensitivity, white balance)
  move into a reusable `Adjustments` panel (`studio/ui/adjust_panel.py`,
  one module per op in `studio/ui/tools/`) that edits one recipe and
  emits `changed` on every user edit. Moving a control updates the
  selected exposure's box on the preview about a tenth of a second
  after you stop — with NO scan — through the GTK-free debounced
  `LivePreviewController` (120 ms debounce, generation-checked stale
  results dropped) and a canvas overlay: no second render, the canvas
  draws before/after itself. New `View:` toolbar buttons `After` /
  `Before` / `Split` (plus a `\` key flip) choose what the box shows;
  an identity recipe clears the overlay without rendering, a failed
  render reports `Live preview failed: …` honestly, and a Smart Heal
  preview is labelled `Approximate preview; the final render runs at
  full resolution.` The exposure dict stays the source of truth for
  scanning (the panel writes back through
  `recipe.exposure_settings_from_recipe()`), so Test Scan, Scan
  Selected Exposures, split scans and Scan & Archive are unchanged
  and the golden test still pins the output bytes byte-identically.
  42 new tests; suite 680 OK.

- **Clone and heal brush on the Edit pane** (GitHub #96, PAR-41). The
  canvas toolbar gains a `Retouch` group — `Off` / `Clone` / `Heal`
  plus `Radius` and `Hardness` sliders — that paints repair strokes
  straight into the file's recipe. `Clone` copies pixels from a source
  spot set with Ctrl+click (a clone stroke with no source paints
  nothing and toasts `Ctrl+click to set the clone source first`);
  `Heal` fills the brushed area with the median of the pixels just
  around it, through the deterministic `adjust.ring_median_fill`
  factored out of Smart Heal (decision D3 — never the venv inpaint, so
  replay is byte-identical in every environment). One drag paints ONE
  stroke as exactly ONE undo step. Stroke geometry is normalised
  (decision D2): points and offset are fractions of the image and the
  radius a fraction of the long edge, so one recipe replays
  byte-identically at proxy and at full resolution. Strokes are
  file-specific (decision D4, `recipe_edit.NON_TRANSFERABLE_OPS`) and
  never travel with copied settings or presets; a file switch resets
  the brush and its marks. The `retouch` op runs immediately after
  `defect_repair` in the canonical order (decision D1), so strokes act
  on raw scan pixels, before inversion and tone. New modules:
  `studio/ops/retouch.py` (the `retouch` op — feathered-mask clone
  compositing and hard-mask heal fills; 500 strokes of 2000 points,
  radius at most 25% of the long edge) and
  `studio/ui/retouch_brush.py`. Originals are never modified: strokes
  render into the new edited copy only. 45 new tests (`test_retouch`,
  `test_retouch_brush`). (#96)
- **Job manager: three Queue modes and queued scan jobs** (GitHub
  #103, PAR-53). The `Queue` pane gains a mode switcher — `Convert`
  (unchanged), `Apply Preset`, `Scan Jobs` — remembered between
  sessions (the `queue_mode` setting; `Convert` is the fallback).
  `Apply Preset` saves every TIFF in its list with one recipe: a
  preset from the dropdown MERGES its ops into each file's saved
  settings, `Settings File…` REPLACES the whole set; anything else is
  listed as `Not a TIFF — skipped` and never touched. `Scan Jobs`
  runs the jobs queued from the Preview window's new `Add to Scan
  Jobs` button (a snapshot of the ticked exposures — nothing is
  scanned at queue time). New GTK-free core `studio/jobs.py`
  (`ScanJob`, `JobQueue`, `run_exposure`, `run_jobs`, `SCANNER_LOCK`
  — one scanner user at a time, `The scanner is busy with another
  scan` for the caller turned away) and `studio/ui/scan_jobs_view.py`;
  `studio/ui/queue_page.py` hosts the three modes and
  `studio/ui/window.py` owns the shared job queue. Stops are honest
  everywhere — `Stop` and `Escape` in every mode land between
  conversions, files and exposures, and the item already running
  finishes — one item's failure never stops the rest, and output
  names NEVER overwrite: a named batch's numbering continues after
  the highest index already on disk (a second run never restarts at
  001), plain exposure names take the first free name, and earlier
  runs' files stay byte-identical. Original scans are never modified
  (every apply saves a new edited copy plus its settings sidecar).
  (#103)
- **Guided workflow stepper in the Edit pane** (GitHub #104, PAR-54).
  The `Guide` toggle in the Edit pane header opens a stepper bar that
  walks one file through ten editing steps — `Frame the photo`,
  `Repair defects`, `Invert the negative`, `Balance the colours`,
  `Shape the tone`, `Adjust the colour`, `Raise local contrast`,
  `Set the grain`, `Sharpen the image`, `Export the scan` — with
  `Back` / `Skip` / `Next` and a `Don't show the guide again` check
  persisted as the `guide_dismissed` setting. The step order is
  derived from the op registry's canonical order, not hand-written.
  The guide moves panel focus to each step's first tool and **never
  changes a setting** — its only write is the dismissal check; a step
  whose tools are not in the panel yet says `This step's tools aren't available yet — press Skip`. The toggle and the stepper build
  on the first file open, when the bar also opens itself unless
  dismissed. New modules: `studio/guide_steps.py` (pure `STEPS` +
  `GuideState`) and `studio/ui/guide.py`. 26 new tests
  (`test_guide_steps`, `test_guide`). (#104)
- **Raw archive mode** (GitHub #112, PAR-64): the untouched capture
  plus its settings, and no rendered positive. The Export pane's
  `Raw archive` switch (first row of `Options`; a per-export choice,
  never remembered) archives the capture exactly as scanned — a
  byte-identical, checksum-verified copy, its `.densilume.json`
  sidecar when it has one, and an `export_manifest.json` with
  `"mode": "raw-archive"`, the SHA-256 of every archived file and a
  reproducible `render_fingerprint` (the pixel fingerprint of the
  archived capture rendered with its settings — never the file
  bytes), so the frame can be re-derived whenever it is needed. New
  module `studio/raw_archive.py` (`render_fingerprint`,
  `export_raw_archive`, `verify_archive`, `open_archive`) plus the
  Edit-pane opener. **An archive is never written to**: an export
  into a folder that already holds an archive is refused before
  anything is copied, the originals are never modified, and a
  re-edit saves BESIDE the archive as
  `<archive>_renders/<stem>_edited.tiff` (first free `-2`, `-3`, …
  name — never an overwrite) plus that render's own sidecar. The
  Edit pane reopens an archive from `Open Files…`
  (`export_manifest.json` or the folder, labelled
  `<folder> (raw archive)`) after re-checking every archived
  checksum — a failed check reports
  `Archive {folder} failed its checksum check: {details}` and leaves
  the archive closed. The
  user manual documents the mode and states the hardware limits
  plainly: no infrared dust removal and no 48-bit capture on this
  scanner path (ADR-0006) — verified hardware limits, not bugs.
  15 new tests (`test_raw_archive`, `test_raw_archive_ui`); suite
  865 OK. (#112)

- **Global colour balance, saturation and vibrance** (GitHub #82).
  Three `Colour balance` cards — shadows, midtones, highlights — each with
  `Cyan–Red`, `Magenta–Green` and `Yellow–Blue` sliders, whose ranges
  overlap smoothly by brightness so correcting shadows never tints the
  brightest highlights; `Preserve luminosity` (on by default) keeps each
  pixel's brightness while its colour moves, keeps each slider's own
  hue, and leaves pure black and white exactly as they are.
  `Saturation` scales every colour's saturation at constant brightness,
  and `Vibrance` boosts muted colours more than saturated ones
  (weight `1 − S` per pixel). Both keep hue and brightness, and neutral
  greys stay grey. In the Edit pane and the Preview window.

- **Selective colour with an affected-area mask** (GitHub #83). The
  `selective_colour` op adjusts six hue planes (reds through magentas),
  each with amount, width and feather, and brightness for that plane —
  with an affected-area mask, so only the chosen colours move.
  Untouched planes keep their saturation. Its Edit-pane tool shows the
  mask.

- **Multiple neutral points and black/white-point pipettes**
  (GitHub #80). Several `Use as white balance` points can be pinned,
  each with a before → after readout; the gains fit all of them.
  `Pick Black Point` and `Pick White Point` set each channel's
  endpoints from one click. Markers stay on their spot of film when an
  exposure box is moved or resized, and load only from their own
  capture — another capture's settings bring the gains, not the
  markers.

- **An index of projects, rolls and frames** (GitHub #114).
  `studio/archive_db.py` keeps a SQLite index of ingested folders that
  notices changed files by checksum, with ratings, five colour labels
  and tags. Updating or uninstalling the app keeps the archive
  (`install.sh` replaces only `studio/`), readers and ratings are never
  blocked while a roll ingests, and database failures surface as honest
  `ArchiveDatabaseError` messages.

- **GUI redesign decision record and wireframes** (GitHub #252,
  GitHub #253). ADR-0012 — the four workspaces, the Jobs drawer,
  shareable themes with safe import rules — accepted with both
  sign-offs recorded, plus the workspace and label maps dated by
  commit. Twenty wireframe drawings of the redesigned screens and the
  Film Gate look board, with River's look approval recorded. Nothing
  changes in the app yet.

- **ArgyllCMS IT8 licence audit** (GitHub #110). Whether Densilume may
  offer IT8 scanner profiling through ArgyllCMS: either co-owner may
  decide; the conditions on unchanged and changed copies are quoted
  from upstream's licence and Debian's copyright file. Docs only.

- **Next-release guide** (GitHub #181). `docs/plans/next-release.md`
  lists every open issue and the order to work them. Docs only.

- **Adaptive contrast: shadow lift, highlight compression and local
  contrast** (GitHub #85). Dark areas open up and bright areas are held
  back according to what surrounds them; midtones stay put, greys stay
  neutral, and no channel is pushed into pure black or white. `Auto`
  fills in starting values from the picture, `Mask size` follows the
  image size so the live preview matches the full-size file, and
  `Local contrast` is optional. When the stronger local-contrast method
  cannot run, a weaker built-in one does, and the panel, the save
  message and the saved file all say so.

- **In-house colour-negative conversion** (GitHub #88). `Negative
  conversion` turns a colour negative into a positive inside Densilume
  and removes the orange mask's cast, with no film manufacturer data.
  `Auto` measures the frame's film base and density range, skipping the
  dark border of the film holder, and writes plain numbers you can edit:
  `Film base`, `Black density` and `White density` for each channel, and
  `Output gamma`. Scans from the Preview window apply it too.
  Black-and-white negatives and slides have their own choices (#92).

- **Convert to black and white** (GitHub #84). A colour scan turns black
  and white with six sliders that set how bright each colour becomes, or
  a `Filter preset` (red, yellow, green or orange, inspired by coloured
  filters on black-and-white film). Neutral greys keep their brightness,
  lightening or darkening a colour keeps the shading inside it, and
  `Grey output` chooses three equal channels or one grey channel.

- **Noise reduction that keeps edges sharp** (GitHub #97). `Noise
  reduction` sits next to `Grain reduction`, with separate strengths for
  `Luminance noise` and `Colour noise` and a setting for how much edge
  detail to keep. Where the better method cannot run, the median filter
  runs instead: the loading screen says which one this machine will use,
  the note under the tool and the saved file name the one that really
  ran, and a save that used the fallback says so.

- **Re-link a renamed or moved roll folder** (GitHub #316). The archive
  can be told that a renamed or moved folder is a roll it already knows:
  every frame keeps its stars, colour label and tags, the roll keeps its
  name and project, and a scan whose bytes changed on the way is flagged.
  Archive only for now; its button comes with the light table (#115).

- **Black-and-white negatives and slides in the negative conversion**
  (GitHub #92). `Negative conversion` has a `Film` choice: `Colour
  negative`, `Black-and-white negative` or `Slide (positive)`. A
  black-and-white negative comes out as true neutral grey, with no
  orange-mask handling. A slide is not inverted: it starts exactly as
  scanned, and `Auto` sets a black and white point for each channel. A
  scan saved with its settings remembers its Film Type, so a slide opens
  as a slide; the scanner has no black-and-white setting, so you pick
  that one yourself.
  Colour negatives convert exactly as before.

- **Auto tone** (GitHub #79). One click below `Negative conversion` sets
  the black and white points and the midtones and removes a colour cast,
  with neutral, punchy and soft styles. The result lands in the ordinary
  `Levels` and `Curves` controls, where you can keep adjusting it, and
  one `Undo` takes it back. It moves the picture's average brightness by
  a limited amount, so a dusk scene stays dark and a bright one stays
  bright.

- **Densitometer** (GitHub #81). In the Edit pane, turn on `Pick` and
  point anywhere to read the colour there; `Shift+click` pins up to
  eight points that show their value in the file as opened next to their
  value with your current edits. Readings come as RGB, RGB percent, HSL,
  LAB or density, from one preview pixel or a 3 × 3 or 5 × 5 average.
  Pinned points are saved with the edited copy.

- **Descreening for magazine and book scans** (GitHub #99). A `descreen`
  step smooths away the printed dot pattern. You give the print's screen
  frequency, and the step reads the scan's own resolution, so one setting
  works at any scan size. There is no control for it in the window yet:
  it is used through a settings file.

- **Fold an accidentally created roll back into the old one**
  (GitHub #335). When a renamed folder was already added to the archive
  as a new roll, the archive can merge the two: every frame keeps the old
  roll's stars, colour label and tags, anything only the new roll had is
  kept too, and a record of the new roll stays behind. Archive only for
  now; its button comes with the light table (#115).

- **Beginner and Expert modes in the Adjustments panel** (GitHub #87).
  `Beginner` shows only the essential controls. `Expert`, the default,
  shows every control and gives each setting a number field and a reset.
  Switching only hides or shows controls: a hidden setting keeps its value
  and still applies. The choice is remembered, and the Preview window and
  the Edit pane always show the same mode.

- **Restore faded colour** (GitHub #86). One click helps bring back an
  old print or slide whose colours have faded: it stretches each colour to
  its full range and lifts saturation. The values land in the ordinary
  `Curves` and `Saturation` controls, where you can change them, and
  `Colour balance` is set to neutral. A picture's own colours stay, so a
  blue sky stays blue. The button shows in `Expert` only, and in the
  Edit pane one `Undo` takes the change back.

- **More control over sharpening** (GitHub #98). `Sharpen` gains a
  radius, a threshold, a `Brightness only` switch that sharpens without
  colour fringes, and two presets, `Scan default` and `Print`. Scans from
  the Preview window use them too. New sharpening starts with `Brightness
  only` on; settings saved earlier look exactly as they did. In the Edit
  pane, zooming to pixel size or closer now shows the whole picture
  rendered at full resolution, so you judge the real result.

- **Pick a selective-colour hue from the picture** (GitHub #179). In
  `Selective colour`, choose `Custom 1` or `Custom 2`, turn on `Pick
  Hue` and click a colour in the picture: the range is centred on it,
  with no degrees to type. A click on something grey changes nothing,
  and the status line says why.

- **Exports carry the picture's metadata and the time it was scanned**
  (GitHub #116). An archive can hold the title, description, date taken,
  film stock, camera, lens, roll and frame, photographer, copyright and
  notes, in a standard `.xmp` file beside each image and, when that
  changes no pixel, inside the archived positive. The time of the scan
  is recorded when the scan starts. There is no form to type the
  metadata into yet: it comes from a small file beside the scan.

- **Save, share and import your own film profiles** (GitHub #91). The
  settings that work for a film, either a negative conversion with its
  curves or a film look, can be saved under a name, used on any picture
  with one click, and shared as a file. Saving over one of your profiles
  asks first. The eight built-in looks are unchanged.

### Changed

- The preview window's exposure adjustments (Test Scan and Scan
  Selected Exposures) now run through the recipe render engine
  (`recipe.exposure_to_recipe` → `studio.render.render`, issue #72). This
  legacy scan path renders one op at a time to retain its historical 8-bit
  rounding; whole-recipe consumers use fused LUT runs. Output is
  byte-identical to before, which the unchanged golden test pins over a
  matrix of settings; the step names and the UI are unchanged. Invalid settings
  now raise ValueError before any step runs; an unknown film profile
  is a ValueError rather than a KeyError. `clamp_levels` moved from
  the histogram widget to `studio/adjust.py` (still importable from
  the widget).
- **Named batches and one-click scan-and-archive** (GitHub #105,
  OFR-004): a `Batch name (optional)` field on the Scan page
  (sanitised into a safe folder name — traversal, separators and
  unicode can never survive) routes every output into a matching
  `<name>/` folder, numbered `<name>_001.tiff`, `_002`, … — one
  persistent index per scan/exposure that continues across runs and
  app restarts, with auxiliary files keeping the index (`_capture8`,
  `_p1`/`_p2`, `_adjusted`). The preview window gains `Scan & Archive`
  with a `Convert with:` engine picker: scan the ticked exposures,
  optionally convert each finished scan with the chosen converter
  (results into `converted/`), and archive each scan plus its
  converted positive into its own `archive/<name>/` folder with the
  checksum-verified manifest — with no engine the archive holds the
  original only and the manifest records `"positive_path": null`.
  Convert or archive failures never lose the scans. With no batch
  name set, naming and behavior are byte-identical to before.

- **Scan once, split into exposures** (GitHub #107, PAR-57): a
  `Scan once, split into exposures` option in the preview window
  governs BOTH `Scan Selected Exposures…` and `Scan & Archive` —
  exactly ONE capture over the union bounding box of the ticked
  exposures' mm areas, at the session's resolution/source/film type,
  then each exposure is cropped out of it (`extract_frame`, mm→px
  mapping at the capture resolution) into its normal output name:
  batch `<name>_<idx>.tiff` or legacy `<stem>_exposureNN.tiff`, with
  the `_capture8`/`_adjusted` seam unchanged and the per-exposure
  post pipeline (levels, film look, WB, Smart Heal, grain, sharpen)
  still applied. The shared capture is KEPT as
  `<first base>_splitsource.tiff` next to the outputs — the original
  the crops were cut from, never modified (originals are sacred).
  Honest trade-off, stated in the UI: per-exposure scanner
  brightness/contrast and multi-pass are **not applied** in this mode
  (one capture cannot vary scanner settings; multi-pass needs several
  captures) — those three controls grey out with tooltips explaining
  why, and the worker hard-ignores stale values. Stop stays honest:
  before the capture nothing is scanned; during the capture it
  completes and is split into N files. With the option off, the
  per-exposure flow is byte-identical to before.

- **Multi-sampling — noise reduction by averaging N passes** (GitHub
  #106, PAR-56): a per-exposure `Noise reduction by averaging` row
  (`Off`, `2 passes`, `4 passes`, `8 passes`) in the preview window
  captures N passes at IDENTICAL settings via `acquire.scan_frames`
  (pass files `<base>_p1.tiff` … `<base>_pN.tiff`, kept on disk like
  multi-pass's), aligns every pass to the first with the EXISTING
  registration (`hdr.align_passes` / the venv script's shared ECC
  warp — never a new implementation) and merges them per pixel by
  mean into ONE file through the new `hdr.average_passes` (plus a
  numpy venv path; median of two == mean in the PIL fallback, median
  of more needs the venv and says so honestly). Honest label and
  trade-off, straight from the issue: the noise falls by about √N
  (about half at 4 passes) and it costs N scanner passes of scan
  time on the 8-bit capture. The merge report records the mode, the
  pass count, per-pass alignment (`dx`/`dy`/`method`/`converged`)
  and a noise estimate (`noise_single_pass` from the aligned pass
  pairs, `noise_expected_merged` at √N), surfaced per exposure in
  the session info; the status summarises `noise reduction: averaged
  4 passes`. Multi-sampling supersedes multi-pass per exposure (its
  switch and offset grey out and say so; stale values are
  hard-ignored) and is not available in `Scan once, split into
  exposures` mode (one capture cannot be multi-sampled). With the
  row at `Off`, every behavior is byte-identical to before.

- **Saved frame layouts** (GitHub #102, PAR-52): a compact `Layouts:`
  control in the preview window's toolbar — `Save…` records the
  current exposure boxes as a named layout under
  `~/.config/densilume/layouts/` (one JSON file per layout, written
  atomically; the file name is sanitised like batch names, so
  traversal can never survive) and `Load` places them back in one
  click, clamping every box to the source's scan area and resetting
  the per-exposure settings — layouts persist GEOMETRY only, and the
  UI says so. `Rename…` and `Delete` manage the saved ones. Each
  layout records the scan source it was saved under and optional
  notes. Loading requires a preview, and a missing or broken layout
  file is reported honestly in the status line — never a crash. The
  new `studio/layouts.py` is stdlib-only and headless-testable; 46
  new tests, suite 508 OK.

- **Built-in starter layouts with honest labels** (GitHub #102,
  PAR-52): the `Layouts:` dropdown now also lists nine built-in
  layouts (marked with a ` (built-in)` suffix, after the saved ones)
  for the holders actually measured on the owner's Epson V550:
  `Epson 35mm strip — lane 1`/`lane 2`, `Epson 120 6×6 — 3 frames`,
  `Epson 120 6×4.5 — 4 frames`, `Epson 120 6×7 — 3 frames`,
  `Epson 120 6×9 — 2 frames`, `Epson 4-up mounted slides` (the slide
  side of the 35 mm holder — flip it upside down at register C),
  `Lomo 35mm — sprockets (full-bleed)` and `Lomo 35mm — clean
  frames`. Each carries honest measured-or- nominal notes
  (measurement date, holder register, drift numbers; nominal entries
  say `NOMINAL` and tell the user to nudge the boxes after loading) —
  no AI/ICE/infrared-class claims anywhere, and the measured fixture
  values are pinned by tests. Built-ins load through the same clamp
  → mm → px path as saved layouts but can't be renamed or deleted
  (the status explains: load it and `Save…` to keep your own copy);
  `Save…` under a built-in's name is allowed and creates a normal
  user layout shown first in the dropdown. The user manual gains the
  measured holder notes: the registers A (35 mm strips) / C (slides —
  the same holder flipped) / B (120) on the scanner body, engaging
  the register is 0.13 mm repeatability vs 7.4 mm drift (and a wrong
  register can look closed yet sit 86 mm off), 35 mm strip frames
  sitting by their leader length (~9 mm spread between strips), and
  the Lomo magnetic carrier's constant film height (owner finds it
  visibly sharper than sagging film — user experience, not a spec
  claim) but no register (~8 × 11 mm scatter per load). 10 new tests
  (6 pure + 4 GUI wiring), suite 518 OK.

- The preview window's adjustment rows (levels/histogram, film
  profile, sharpen, grain, Smart Heal + sensitivity, white balance)
  moved out of the `Exposure Settings` group into the reusable
  `Adjustments` panel (GitHub #73, PAR-03); `Exposure Settings` keeps
  the CAPTURE settings (brightness, contrast, multi-pass,
  multi-sampling) with their split-mode and multi-sampling greying
  logic unchanged. The rows' visual order and every existing UI
  string are unchanged. Plan decision 9 (flagged): with Smart Heal
  switched off, reselecting an exposure shows the default sensitivity
  (50) instead of the stored value — the exposure dict keeps its old
  `heal_sensitivity`, because the inverse writes it only when the op
  is present.

- **Preview-window scans apply every tool the preview shows**
  (GitHub #158). `Test Scan`, `Scan Selected Exposures…` and
  `Add to Scan Jobs` render the exposure's whole recipe — curves,
  per-channel levels and every panel tool, not just the six legacy
  settings — and the scan's sidecar records them. The old
  "not applied to scans from this window" limitations are gone, and
  `Save Settings to Capture` never deletes a tool the window did not
  show (it names what it kept instead).

- **Settings saved by a newer version of Densilume are reported as
  such** (GitHub #159), not as unreadable: in the Edit pane, `Load
  Settings from Capture…`, Convert and the Library, and when a save keeps
  the old file. You know to update Densilume; only a file that is really
  broken is still called unreadable. Either way the file is kept and
  never overwritten, as before.

- **Selective colour needs far less memory on big scans** (GitHub #297).
  A 24-megapixel image peaked at about 2.4 GB and now peaks at about
  0.55 GB, a little faster and with byte-identical pixels. `Show affected
  area` gets the same saving.

- **`Show affected area` no longer freezes the window** (GitHub #295).
  The mask is drawn in the background with the preview it belongs to; it
  used to hold the window for about two thirds of a second after every
  change with `Smart Heal` on. The mask itself looks the same.

- **Noise reduction by averaging keeps its extra precision in 16-, 48-
  and 64-bit outputs** (GitHub #336). The deep file used to be the 8-bit
  average made wider; it now keeps the finer tones the passes measured,
  and its description says it was averaged from 8-bit passes. The 8-bit
  file is the same as before. An exposure with software adjustments
  still gets the ordinary upconversion.

- **Convert to black and white needs far less memory on big scans**
  (GitHub #351). A 24-megapixel image with a coloured filter peaked at
  about 2.1 GB and now peaks at about 0.43 GB, with identical pixels.

- **Adaptive contrast needs far less memory on big scans** (GitHub #315).
  With all three controls on a 24-megapixel image, the built-in method
  goes from 1.2 GB to 0.66 GB and the stronger external one from 4.0 GB
  to 0.54 GB, with identical pixels and no loss of speed.

- **`Restore faded colour` lifts saturation only as much as the picture
  has faded** (GitHub #375). A badly faded print or slide still gets the
  full lift, and a picture that is barely faded, or not at all, gets
  little or none. A picture that lost only its colour, not its contrast, gets
  little or no lift too; raise `Saturation` by hand for those.

- **Screen readers say the words you see** (GitHub #384). Every button,
  switch and row is now announced starting with the exact words it
  shows, so `Start Scan` is read as "Start Scan". Nothing on screen
  changes.

- **Updating is safer** (GitHub #390). The installer keeps the installed
  app in place until the new version has been copied and checked. If the
  copy fails partway, for example because the disk is full, Densilume
  still starts and the installer says that nothing was changed.

- **Progress, errors and questions look the same in every pane** (GitHub
  #255). While work runs, the status counts what has finished, in the
  same sentence when it is done or stopped. A problem shows in a banner
  at the top of the pane, with what to do next. `Clear Queue` and
  deleting a saved layout ask first, the scanner light always has words
  beside it, and every file chooser is the desktop's own.

- **`Apply Preset to All Files…` says how many files failed** (GitHub
  #401). The Edit pane counts saved files in the same words as the
  Queue. Before, a file that could not be saved was only missing from
  the count.

### Fixed

- **Densilume opens when the Library folder holds a scan** (GitHub #191).
  The Library built each file's thumbnail placeholder with a GTK 3
  call that GTK 4 does not have, so a single image or scan in its
  folder (`~/Pictures` unless another was chosen) stopped the main
  window from being built: the app kept running with nothing on
  screen. `Choose Folder` on such a folder failed the same way. The
  placeholder now uses the GTK 4 call. CI never saw it because its
  `~/Pictures` is empty, and the `timeout 5 python3 -m studio` smoke
  check still exited 124. Two tests in `tests/test_library_page.py`.

- **Retouch strokes stay with the file they were painted on** (GitHub
  #165). The Queue's `Settings File…` copied the chosen file's strokes
  onto every file in the list and dropped each file's own; `Apply
  Preset` (Queue), `Apply Preset to All Files…` and the `Presets` menu
  (Edit pane and Preview window) did the same with a hand-written
  preset that held strokes. Every merge of settings from another file
  now goes through one helper, `recipe_edit.merge_transferable_ops()`,
  which `Paste Settings` already followed (decision D4): incoming
  `NON_TRANSFERABLE_OPS` are never applied, and each file keeps its
  own, for whole and partial applies alike. The rule keys on
  `NON_TRANSFERABLE_OPS`, so densitometer points (#81, PR #164) are
  covered as soon as that op lands; their tests are written and skip
  until it does. Documented in `docs/USER_MANUAL.md`.

- **Saving over an unreadable settings file no longer hangs on a broken
  link** (GitHub #173). The name search for the kept copy
  (`recipe.unreadable_backup_path`) used `Path.exists()`, which follows
  symlinks. A broken link at `<capture>.densilume.unreadable-1.json`
  therefore looked free, the exclusive create refused it, and the search
  returned the same name forever. `Save Settings to Capture`, `Save
  Edited Copy` and `Apply Preset to All Files…` never finished. It now
  uses `os.path.lexists`, so a broken link counts as taken and the kept
  file goes to the next free number; the link is left untouched. Found
  in the review of PR #152. `studio/recipe.py`; one regression test in
  `tests/test_sidecar_keep.py`.

- **A settings file this version cannot read is kept, never overwritten**
  (GitHub #144). `recipe.load` rejects an op id or an op version this
  build does not have, so a sidecar written by a newer build (or edited
  by hand) looked unreadable, and the next save replaced it. Now
  `recipe.save_sidecar_with_backup()` keeps it, byte for byte, as the
  first free `<capture>.densilume.unreadable-<n>.json` (exclusive
  create, so an earlier kept file is never replaced; if it cannot be
  kept, nothing is written and the save reports why), and only a
  completed write of the new settings replaces the original. If that
  write fails, the kept file is removed again and the original stays
  where it was, so a failed save loses nothing and a retry adds no
  duplicate. The kept file is a hard link to the original where the
  folder allows it (so even a file this user cannot read is kept), and
  a byte copy elsewhere (e.g. a FAT/exFAT drive). `recipe.save_sidecar()`
  goes through it, so every writer is covered: `Save Settings to
  Capture`, `Save Edited Copy`, `Apply Preset to All Files…`, scan jobs
  and the raw archive's re-edit. The two interactive saves name the
  kept file in their confirmation (`— the settings file this version
  could not read was kept as <file>`). `Apply Preset to All Files…`
  (Edit pane and Queue) ends its summary with `; {kept} settings
  file(s) this version could not read kept`, and every Edit-pane save
  result (`edit_io.save_edit()`, `save_target()` and the raw archive's
  save hook) carries a `backup` key (the kept file's path, or `None`).
  `Save Settings to Capture` also keeps the existing sidecar's `output`
  block instead of resetting it, since the Preview window has no output
  controls. The Edit pane's `Save Edited Copy` toast now shows a
  successful save's note after a dash, which also surfaces the honest
  "deep render unavailable … writing the 8-bit path instead" fallback
  it used to drop. A readable sidecar saves exactly as before.
  `studio/recipe.py` (new helpers only), `studio/edit_io.py`,
  `studio/ui/preview_window.py`, `studio/ui/edit_page.py`,
  `studio/ui/queue_page.py` and `studio/raw_archive.py` (result shape
  only); 28 new tests in `tests/test_sidecar_keep.py`, one each in
  `tests/test_edit_page.py` and `tests/test_queue_page.py`; the #141
  test that pinned the old overwrite now checks the kept file, and the
  two `tests/test_edit_io_seams.py` key lists include `backup`. Golden
  test untouched.

- **Save Edited Copy no longer fails for a 16- or 48-bit recipe, and the
  venv test run is clean** (GitHub #156, found by the post-round bug
  probe). A recipe's `output.depth` uses the ids `8`, `16-gray`,
  `48-rgb` and `64-rgba`, but `render.render_file` accepted only `8`,
  `16` and `48`, so any recipe depth but `8` made `Save Edited Copy`
  (and the raw archive's re-edit) fail with `render depth '16-gray' is
  not supported`. `render_file` now maps `16-gray` → `16` and `48-rgb` →
  `48`, which is exactly what the venv worker writes; `64-rgba` has no
  render path and still fails, naming the depths that work. Separately,
  `tests/test_curves.py`'s preset tests needed GTK but had no skip
  guard, so the GTK-free venv run (`~/.venvs/filmscan/bin/python -m
  pytest tests/`) failed three tests; they now skip there like the other
  widget tests. In review (Luz) the mapping turned out to expose a wrong
  `16-gray` render: the deep path converted the source to grey first
  and applied only the red channel's table, so a white-balance recipe
  with gains `[1.3, 1.0, 0.6]` turned mid-grey into 166 instead of 134.
  A `16-gray` render now means what it means in `studio/depth.py`, the
  colour render converted to grey at the end: the venv worker receives
  the RGB image and all three tables and converts to grey after them
  (its new `grey_output` flag), a grey source renders single-band as the
  8-bit engine does, and the 8-bit fallback also converts after the
  render. Tests compare the deep render with the 8-bit render converted
  to grey, within one 8-bit step.

- **Preview window: adjustment tools outside the original six no longer
  raise in the exposure-settings seam** (GitHub #141). The window writes
  the Adjustments panel's recipe back into the selected exposure through
  `recipe.exposure_settings_from_recipe()` and reads a saved sidecar
  through `recipe.recipe_to_exposure()`; both raise `ValueError` for any
  op outside `defect_repair`, `neutral`, `film_look`, `levels`, `grain`
  and `sharpen`, so a panel carrying an op the exposure dict cannot
  express broke on every slider move, and a valid sidecar holding one
  was reported as unreadable. The window now builds the exposure dict
  from the six legacy ops and ignores the rest (new
  `_legacy_exposure_recipe()` in `studio/ui/preview_window.py`): a
  legacy-only recipe behaves exactly as before, and the live preview
  still renders the whole recipe. A sidecar that holds such a tool now
  loads its legacy settings, and the toast names what was left out:
  `Settings loaded from <name> — not applied in this window: <tools>`
  (documented in `docs/USER_MANUAL.md`). `Save Settings to Capture` no
  longer overwrites such tools: ops in the capture's existing sidecar
  that the window cannot express (e.g. Edit-pane retouch strokes) are
  carried into the new sidecar, and the toast names them:
  `Settings saved beside <name> — kept from the existing settings:
  <tools>`. The saved file also holds the tools drawn in the window's
  Adjustments panel that an exposure cannot store (for example a
  curve), so they reach the Edit pane; the panel's version wins over
  the same tool in the old file. (Since #158 an exposure holds every
  such tool and scans apply it.) `studio/recipe.py`, the scan path
  and the golden test are untouched; 23 new tests
  (`tests/test_preview_seam.py`), suite 1037 OK. (#141)
- CI lint failure from the recipe toolbar annotation (#75).

- **No two scans use the scanner at the same time** (GitHub #183). A
  `Scan Jobs` run could share the scanner with `Start Scan`, `Preview`,
  `Test Scan` or a split scan, which could make both fail. Now whichever
  starts second scans nothing and says `The scanner is busy with another
  scan`, and the first one finishes normally.

- **The Guide's grain step says what its tool does** (GitHub #201). It
  used to say "Add grain" and then highlight `Grain reduction`, which
  does the opposite. It is now called `Reduce grain and noise`.

- **Library thumbnails always show their own file's picture**
  (GitHub #220). Scans from one session, whose names start the same way,
  could show each other's picture or none.

- **Each `Presets` menu lists the presets that exist** (GitHub #204). A
  preset saved or deleted in the Preview window now shows, or goes, in
  the Edit pane's menu too, and the other way round.

- **16-, 48- and 64-bit outputs keep the scan's dpi** (GitHub #208).
  Other programs opened them at the wrong physical size.

- **A wrong value in `settings.json` no longer stops the window opening**
  (GitHub #207). The app uses the default for that one setting. Before,
  it kept running with no window at all.

- **Presets with similar names no longer overwrite each other**
  (GitHub #199). Saving "B/W punchy" after "B&W punchy" is refused with a
  message, so you can pick another name. Saving under the same name still
  updates the preset.

- **A damaged settings file or preset no longer crashes the Edit pane or
  freezes a render** (GitHub #200). The file opens with default settings
  and a note, and the preset is left out of the `Presets` menu.

- **Calibration's `Save darktable XMP preset` works** (GitHub #218). It
  always failed before. The preset now holds the measured film-base Dmin
  in the values darktable reads.

- **Export no longer damages a positive to add an ICC profile**
  (GitHub #205). A 16-bit positive was cut to 8-bit, a greyscale one got
  an RGB profile and a JPEG was compressed again. Such files are now
  archived byte for byte, and the manifest says why the profile was left
  out.

- **Noise reduction works when a folder or file name has a curly
  bracket** (GitHub #215), such as `Roll {2026}`. The scan used to fail
  with a cryptic error.

- **Names containing `&` or `<` show in full** (GitHub #219). Files,
  folders and messages such as "Rolls & Scans" appeared as a blank row.

- **Converting a scan again keeps the earlier results** (GitHub #212).
  Each run gets its own folder (`negpy/`, then `negpy-2/`), and the new
  results show up in Compare.

- **Export archives the scan you converted** (GitHub #206), not whichever
  file was scanned or opened last. The first result of a session is ready
  to export straight away.

- **`Convert Selected Frames` names each frame by its own number**
  (GitHub #214) and never overwrites an earlier one. Converting frame 3
  alone used to overwrite frame 1.

- **Convert says `Done` only when every converter has finished**
  (GitHub #211). Converters run one after another, `Escape` stops before
  the next one, and a folder that can't be written no longer freezes the
  pane.

- **The Queue carries on past a read-only folder** (GitHub #213). Its
  summary counts only the current run, and a file whose conversions all
  failed no longer gets a green tick.

- **16-bit greyscale files open in Edit with their real tones**
  (GitHub #196). They opened almost completely white, and `Save Edited
  Copy` wrote an all-white file. Frame detection works on them too.

- **The Edit pane never shows the previous photo for a file that fails to
  load** (GitHub #203). The picture area stays empty instead.

- **`Apply Preset to All Files…` keeps your unsaved changes**
  (GitHub #197). It used to go back to each file's last saved settings.

- **Scanning the next strip never overwrites the previous one**
  (GitHub #193), **Start Scan never overwrites the previous scan when
  there is no batch name** (GitHub #286) and **a repeat scan saves
  under the next free name** — every scan path takes a free name
  instead of replacing a file on disk.

- **A file opens in Edit looking exactly as it does on disk**
  (GitHub #194). The Edit pane renders a file exactly as saved; the
  re-edit/raw-archive seam no longer re-applies stale state.

- **darktable converts scans whose names contain spaces, brackets or
  quotes** (GitHub #210). The adapter quotes the file names it passes
  on the command line.

- **One bad batch folder no longer stops a Scan Jobs run, and the
  summary reports Stop honestly** (GitHub #216). A failed folder is
  recorded and the run continues; Stop lands between exposures and the
  summary says so.

- **Multi-sampling, dust detection, grain reduction and film looks do
  what they promise** (GitHub #209). The probe round closed the gap
  between each promised effect and its implementation.

- **A film look at partial strength keeps its strength when saved**
  (GitHub #202). A look loaded at partial strength (settings file or
  preset) opens and saves at that strength; every look picked from the
  list now starts at full strength so no hidden strength carries over;
  undo brings the loaded look back.

- **Adjusted and multi-pass exposures keep the scan's dpi in their
  16-, 48- and 64-bit outputs** (GitHub #283). Adjusted, merged,
  averaged and aligned files carry the capture's resolution tags, so a
  2400 dpi scan prints and imports at its real size. Pixels unchanged.

- **Scan & Archive keeps each scan's minilab and Negative Vibes
  positive** (GitHub #287), and **Export stops offering the previous
  scan after a conversion that produced nothing** (GitHub #288).

- **A raw archive of a Preview-window scan keeps the untouched
  capture** (GitHub #195).

- **Export says when it leaves the ICC profile out of a positive, and
  why** (GitHub #284). The skipped-profile reason reaches the Export
  page's status line, toast and Color Profile text.

- **A greyscale file saved at 16 or 48 bits keeps that depth with colour
  balance or saturation in its settings** (GitHub #290). Those tools
  change nothing on a grey picture, but a paste, a preset or `Apply
  Preset to All Files` could put them there and quietly turn the save
  into an 8-bit file.

- **A scan never overwrites an earlier one whose name differs only in
  letter case** (GitHub #285). On a drive that ignores case, such as an
  exFAT USB stick, scanning `roll` beside `Roll_exposure01.tiff` now
  saves `roll_exposure02.tiff`, in Start Scan, the Preview window and
  Scan Jobs.

- **`Stop` lets a multi-pass exposure finish all its passes**
  (GitHub #313). The passes are merged and the run stops before the next
  exposure, in Scan Jobs and in `Scan Selected Exposures…`.

- **A raw archive of a 16-bit greyscale scan records its real picture's
  fingerprint** (GitHub #289). It used to come from an all-white picture,
  so two different scans of one size got the same one. Archives you
  already have still check out and open as before.

- **Presets and archives saved by a newer version of Densilume are kept
  and named** (GitHub #304). Such a preset stays in the list, marked
  `(saved by a newer version)`, and saving over its name keeps the old
  file as a backup. A raw archive with newer settings opens with default
  settings and says why, instead of reporting a failed checksum check.

- **A preset with a setting this version doesn't know is kept and named
  too** (GitHub #358). A newer version can add a setting to a tool you
  already have. Such a preset used to vanish from the list, and saving
  over its name replaced it with no backup.

- **Clicking through number fields no longer changes a loaded setting**
  (GitHub #296). A value with more digits than the field shows, such as
  a midtone of 1.237, used to be rounded when the field lost focus, with
  an undo step you did not make.

- **A film profile saved below full strength no longer makes the Preview
  window drop the whole settings file** (GitHub #300). Everything else
  loads, the profile loads at full strength with a message that says so,
  and saving back beside the same capture keeps the file's own strength.

- **Neutral-point markers come back on the right spot after the box
  moved** (GitHub #318). Loading an exposure's own settings again puts
  each marker on the film it was picked from. A marker outside the box is
  left out, and the white balance stays exactly the saved one.

- **Exposures split from one scan keep its resolution** (GitHub #334).
  With `Scan once, split into exposures`, each file now records the
  scan's dpi, so other programs show the right print size.

- **The upconversion note shows in every viewer** (GitHub #349). 48- and
  64-bit files carried a second, technical description that some programs
  showed instead of the note.

- **A grey file saved at 16 or 48 bits keeps that depth with selective
  colour in its settings** (GitHub #350), as it already did with colour
  balance and saturation (#290).

- **A grey file saved at 16 or 48 bits keeps that depth with `Convert to
  black and white` in its settings** (GitHub #359). White balance no
  longer tints a grey file saved at 48 bits either, and a colour-negative
  conversion on a grey file is refused there, as at 8 and 16 bits.

- **Edited copies keep the scan's resolution** (GitHub #353). `Save Edited
  Copy`, `Apply Preset to All Files` and a re-edit of a raw archive now
  record the scan's dpi at every depth, so other programs show the right
  print size. A file with a damaged resolution tag still saves, with none.

- **A pipette pick in the Edit pane no longer freezes the window**
  (GitHub #298). On a big scan with `Smart Heal` on, a pick could hold
  the window for more than ten seconds. The spot is now read in the
  background while the status line says `Reading the picked spot…`. The
  pick itself takes about as long as before.

- **A black-and-white scan's 48- and 64-bit files open properly**
  (GitHub #360). With `Grey output` on `Greyscale (one channel)`, the
  48-bit file was really a one-channel file and the 64-bit file opened
  as a stack of thin strips. Both are now normal pictures with three
  equal channels.

- **An empty Edit pane has something to click** (GitHub #372). An `Open
  Files…` button now sits under its message. Before, the button appeared
  only once a file was already open.

- **Measuring points never change a scan** (GitHub #299). An exposure that
  carries Densitometer points now renders exactly as it does without them.
  Nothing in the app puts points on an exposure yet, so no scan made so
  far was affected.

- **The live preview works for a large file with a damaged resolution
  tag** (GitHub #371). It treats such a file as having no resolution
  instead of stopping with `division by zero`.

- **A black-and-white negative keeps one value per row** (GitHub #357).
  After an edit, the red, green and blue boxes of a row in `Negative
  conversion` always save the same number. Before, a value loaded with
  more digits than the box shows could stay behind in two of them.

- **`Copy Selected Settings…` lists only what can be copied**
  (GitHub #319). Retouch strokes and Densitometer points stay with their
  own picture, so they are no longer listed.

- **One reset button per field in Selective colour** (GitHub #380).
  `Hue shift`, `Saturation` and `Lightness` each showed eight identical
  reset buttons in `Expert`, and `Custom hue` two.

- **`Expert` shows only the rows that apply after working in `Beginner`**
  (GitHub #379). Neutral points removed in `Beginner` came back as rows
  whose buttons did nothing, and so did the notes of tools that had been
  turned off.

- **Levels work in `Beginner` after `Auto tone` or a pick** (GitHub #378).
  `Black point`, `Mid gamma`, `White point` and the histogram markers had
  stopped changing the picture. They now move all three colours together,
  so the colour correction is kept.

- **A file with a damaged resolution tag opens in the Edit pane**
  (GitHub #385). On some computers it failed with `division by zero`. It
  now opens at the default resolution, works with `Descreen`, and its
  edited copy is saved without a dpi.

- **The window stays responsive while a large file opens in Edit**
  (GitHub #352). The picture shows first, and the `Levels` and `Curves`
  histograms fill in a moment later. Clicking back to an open file shows
  them at once.

- **Screen readers name the converter check boxes** (GitHub #254) in
  Convert and the Queue. The app's tests now find controls by those names
  too, the way a person does.

- **The `Local contrast` note is right from the start** (GitHub #180).
  It could promise the better method on a computer that can't run it,
  and finding out froze the window the first time the panel was built.
  The app now checks while it starts, behind the loading screen.

- **Tools after the negative conversion measure the converted picture**
  (GitHub #177). With `Negative conversion` on, the `Levels` and
  `Curves` histograms, `Adaptive contrast` → `Auto` and `Use as white
  balance` used to look at the orange negative. They now look at the
  picture you see.

- **Every click on `White density` changes the picture** (GitHub #392).
  After raising `Black density` had pushed White up, the next small step
  on White changed the number but not the picture, and left nothing to
  undo.

- **The archive knows when a scan was made** (GitHub #314). It looked
  for a date tag that the scanner never writes, so scans made in the app
  had no time. It now reads the scan time recorded beside each scan,
  then the dates in the file itself. Archive only for now; the light
  table (#115) will show it.

- **Every control can be reached on a laptop screen** (GitHub #407). The
  Scan, Convert, Export, Calibration and Queue panes scroll when the
  window is too short, while the heading and the error banner stay in
  view. The mouse wheel over a number field on these panes scrolls and
  leaves the number alone.

- **The windows fit a laptop screen** (GitHub #406). The main window and
  the Preview window open inside the screen, and a pane you are not
  looking at no longer keeps the window large. When a row of buttons
  doesn't fit, it continues on a second line, and no button is hidden.
  The settings column is at most 520 pixels wide, so the picture gets
  the rest.

### Governance

- **CI retries its package install** (GitHub #248), so a package source
  that hiccups no longer fails a pull request.

- **The project guide's file tree lists the startup checks and the
  loading overlay** (GitHub #246).

- **The task board shows five merged fixes as finished** (GitHub #185):
  #144, #156, #165, #173 and #191.

- **M0 implementation plans merged** (2026-12-02): three work-block
  plans for the rest of milestone M0 (Editing foundation), each written
  to be handed to worker sessions with disjoint file ownership, a
  verify command per step, and an explicit gate on its dependencies:
  - `docs/plans/issue-73-live-adjustment-preview.md` (PAR-03, #73) —
    the live preview: a reusable `AdjustmentPanel`, a
    `LivePreviewController` with a 120 ms debounce, a worker-thread
    render and a generation counter that drops stale results, and a
    before/after canvas overlay.
  - `docs/plans/issue-74-recipe-sidecars.md` (PAR-04, #74) — the
    sidecar API, the export manifest's recipe hash, the Preview
    window's Save/Load settings, and the Convert and Library
    reopen paths.
  - `docs/plans/issue-75-edit-workspace.md` (PAR-05, #75) — the Edit
    pane: open existing files, edit, save a render plus its recipe,
    copy/paste settings, named presets and undo/redo.
  These are plans only; no behaviour changes with them.
- ADR-0011 accepted (2026-11-30): SilverFast editing parity. It
  authorizes an in-house editing and negative-inversion engine, which
  amends the "reuse, don't reimplement colour science" principle of
  ADR-0003/0005. The converter adapters stay as alternative engines.
  Plan: `docs/plans/silverfast-parity.md`. Work items: GitHub
  #71–#117, under tracking issue #70 and milestones M0–M6.
- `CLAUDE.md` rewritten with the as-built architecture, commands and
  invariants. `ARCHITECTURE.md` and `docs/standards.md` are marked as
  describing the parked Rust design.

- **The op-version rule covers new parameters** (GitHub #305). An
  optional parameter that is absent by default keeps a tool at version 1;
  a change to existing output still needs a new version.

- **The labelling rule names averaged files** (GitHub #362, Luz's
  decision, 2026-12-23). A 16-, 48- or 64-bit file averaged from several
  passes says so (#336) instead of carrying the upconversion note. It
  still says the capture is 8-bit.

- **CI has 10 minutes instead of 5** (GitHub #367), so a slow machine no
  longer fails a good pull request.

- **One version number, and every release published on GitHub** (GitHub
  #388). The About window and the installed desktop entry read the
  version from one file, so they can't disagree. Every release is now
  published on GitHub too, starting with 1.1.2.

- **Agents explain each option when River has to choose** (GitHub #422).
  Each one says what it does, its pros and its cons, with the
  recommended one first and the reason for it.

- **The redesign record carries River's six layout decisions** (GitHub
  #405). ADR-0012, its plan and its drawings now cover one layout for
  laptop and monitor, every adjustment under your control, changing a
  frame after the scan, the way frames move through the app, whole-roll
  runs, and building the layout before the looks.

- **The app will be called Lumenosity** (GitHub #418). ADR-0013, which
  replaces ADR-0010, records the new name and how settings, scans and
  archives carry over. Nothing in the app changes until #419 and #420.

- **`main` says which AI model wrote a change** (GitHub #250). Pull
  requests end with a `Model:` line, because a squash merge keeps the
  pull request's description and drops its commit messages.

- **The tests give the same answer in any order** (GitHub #403). Every
  test that opens the Edit pane or the Preview window now waits for its
  background work before it ends. The app does not change.

---

## [1.1.2] — 2026-11-30

### Fixed

- **Smart Heal: real-film calibration and pixel-scoped, content-aware
  repair** (GitHub #68): the sensitivity curve is recalibrated for
  real scanned film (t = 20 + 235·((100−s)/100)⁴ — the default now
  reaches the 32–63 contrast band where film dust actually lives,
  instead of sitting above it and finding nothing), and repair is now
  **pixel-scoped**: only detected defect pixels are ever replaced, so
  the flat color blocks of previous builds are impossible. Substantial
  damage is rebuilt content-aware via OpenCV Telea inpainting in the
  sanctioned filmscan venv (`studio/inpaint.py`, subprocess-only like
  `studio/depth.py`), with a pure-PIL ring-median fallback. Verified
  on the owner's real capture: 0 pixels changed outside the defect
  mask at every sensitivity, defect contrast reduced 39.5 → 19.0 at
  the default.

---

## [1.1.1] — 2026-11-30

### Fixed

- **Smart Heal detection no longer floods on real content** (GitHub
  #66): the sensitivity mapping could collapse its contrast threshold
  to 2 at 100 (the whole image was returned as one defect) and
  saturated at the 500-box cap on textured scans. Detection now floors
  the contrast threshold, heals only specks and small scratches
  (structures thicker than 8 px are left alone), and escalates the
  threshold on dense texture. On a real scan the default now finds 173
  specks instead of capping at 500, and healing touches 0.37% of
  pixels instead of 3%; isolated dust is still removed 5/5.

---

## [1.1.0] — 2026-11-30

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
  or `Fast (preview mode)`. Superseded within the same development
  cycle by the separate preview window (ADR-0009) — see the entries
  below.

- **SilverFast-style preview window** (GitHub #55, PR #60): `Preview`
  (Ctrl+P) now opens a separate, non-modal window — the owner's
  choice, "kinda like SilverFast but more user friendly" (ADR-0009) —
  containing the preview canvas (always clipped to its container),
  three left-drag tools (`Draw` for exposure boxes, `Pan` to move the
  view, `Pick Color` to read a pixel), zoom controls (`Fit`, `100%`,
  wheel zoom at the cursor), `Detect Frames` with a `Sensitivity`
  slider (0–100), an exposure list with `+ Add Exposure`, and a live
  RGB + mm readout with the exposure count.
- **Per-exposure settings + `Test Scan`** (GitHub #55): an
  always-visible `Exposure Settings` group for the selected exposure —
  `Brightness`/`Contrast` (−100..100), `Multi-pass capture
  (auto-align and merge)` with `Extra-pass brightness offset`, and
  software adjustments applied at scan time in a fixed order (smart
  heal → white balance → film profile → levels → grain reduction →
  sharpen), each on a NEW image and written to a NEW
  `<stem>_exposureNN_adjusted.tiff` — originals are never modified,
  and with no adjustments set no adjusted file is produced. `Test
  Scan` scans only the selected exposure's box at the Scan page's
  current settings and shows the result with the settings used and
  the note that originals are never modified.
- **Histogram & levels** (GitHub #52, PRs #58/#60): a live R/G/B
  histogram of the selected exposure's preview crop with draggable
  black / mid (gamma) / white markers, applied as a per-channel
  levels curve (`studio/adjust.py`).
- **Film stock profiles** (GitHub #52): eight looks — Portra 400,
  Portra 800, Ektar 100, Gold 200, UltraMax 400, HP5 Plus, Tri-X 400,
  Delta 400 — each honestly labeled "inspired by stock
  characteristics — not manufacturer data" (the UI subtitle says
  exactly that).
- **Sharpening & grain reduction** (GitHub #52): per-exposure
  unsharp-mask `Sharpen` (0–10) and median-filter `Grain reduction`
  (0–7).
- **Smart Heal software dust & scratch repair + color picker
  pipette** (GitHub #52/#55): morphological defect detection +
  median-ring repair (`Heal sensitivity` 0–100), and the `Pick Color`
  tool's `Use as white balance` per-channel gains. Honest boundaries:
  Smart Heal is SOFTWARE ONLY — the V550 exposes no infrared channel
  (ADR-0006), so this is NOT Digital ICE and involves no AI — and
  capture stays 8-bit.
- **Ultra (800 dpi) preview quality** (GitHub #54, PR #57):
  `Ultra (800 dpi)` joins `Detailed (400 dpi)` and `Fast (preview
  mode)` — a true 800-dpi scan (never the `--preview` path, whose
  TIFF dpi tag lies), sharp enough to pinpoint frames; a full
  Transparency Unit area takes ~60–120 s.
- **Frame detection v2 with sensitivity** (GitHub #53, PR #59):
  `detect_frames` segments strips and then photos on both axes with
  millimetre-aware gaps and minimum sizes, rejects degenerate
  slivers, skips blank/unexposed strips, reports the `strips` count,
  and exposes a `sensitivity` (0–100) control in the preview window
  (unparks OFR-002).

### Changed

- **Renamed to Densilume Studio** (GitHub #44): the project is renamed
  to Densilume Studio — owner-directed naming decision (2026-11-30) with
  a full purge of the old naming; all prior naming is superseded. The
  launcher is now `densilume` and settings live at
  `~/.config/densilume/settings.json`.
- **The preview is a separate window again, not an inline panel**
  (owner decision, ADR-0009): the Scan page's inline preview (PR #49)
  is replaced by the preview window above; the Scan page keeps
  `Preview` (Ctrl+P), Scanner Status, Scan Settings (including the
  `Preview Quality` row), Output and `Start Scan`. This amends
  ADR-0008's inline-embed decision.
- **Frame detection finds individual photos, not whole strips**
  (GitHub #53): the old single-axis segmentation resolved whole
  strips (plus degenerate slivers such as a 0.0 × 2.2 mm box on the
  owner's 2026-11-29 scan); the two-level strip/photo pass now finds
  each photo, so `Detect Frames` results are per-photo exposures.

### Fixed

- **Auto-detection now splits strips into individual photos**
  (GitHub #63, PR #64): on the owner's real 4-photo 35mm TPU strip,
  detection previously returned one giant box spanning the whole
  strip (plus a garbage box on the empty holder slot). Detection v3
  fixes three root causes: the holder-mask rails that texture every
  scan row can no longer force the wrong analysis orientation (both
  orientations are tried and the one with more frame-sized boxes
  wins); film edge markings no longer hide the inter-frame gaps (line
  statistics are extreme-trimmed and the band margins trimmed); and
  a photo's flat canvas top is no longer clipped away or mistaken for
  base (lines are classified by tone and flatness — out-of-film /
  light-flat / content — uniform dark mattes never split, and canvas
  and base parts land on the photo they belong to). Strip-sized
  regions (holder printing, unsplit strips) are rejected with an
  honest note. Live-verified on the owner's V550: exactly four photo
  boxes, every edge within 1.4 mm of ground truth.
- **Preview no longer draws over other widgets** (GitHub #55): the
  fit zoom was floored at `MIN_ZOOM` 0.2, so a tall Transparency Unit
  preview (~1072×3815 px) rendered larger than its container and
  spilled over the Output row and buttons. `MIN_ZOOM` is now 0.02,
  `Fit` can always fit the whole preview, and the canvas is clipped
  to its container inside a `Gtk.ScrolledWindow`.
- **Exposure count label** (GitHub #55): the count now always equals
  the exposure list's length (was "2 exposures detected" over three
  rows).
- **Per-exposure settings now always visible** (GitHub #55): the
  settings group is no longer hidden until a row is clicked — it is
  always shown and names the exposure being edited.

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
  install to `~/.local/share/densilume/` with a launcher at
  `~/.local/bin/densilume`, a `.desktop` entry, and the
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
  override dir (`~/.local/opt/densilume/share/icc/`) searched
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
  `~/.config/densilume/settings.json` — loaded at startup, saved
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

- **Project roles renamed** (2026-11-29, directed by River): **Dmax**
  is now the project agent (AI coordinator, reviewer, and
  committer — this repo's agent works under that name), and **River /
  Luz** is the human account owner with ultimate authority. The Bulk
  Loader coordinator persona is retired and merged into Dmax
  (`AGENTS/bulk-loader.md` retained as history). Living documents
  (AGENTS.md, README.md, ROADMAP.md, TASK_BOARD.md, CLAUDE.md,
  docs/standards.md, agent charters) now reflect this; historical
  records (ADRs, completed task rows, prepared-by lines) keep the names
  that were accurate at the time. Commits are now signed
  `Dmax <dmax@localhost>`.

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

**Densilume Studio** — a GTK4/libadwaita desktop application for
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
- Tools persisted to `~/.local/opt/densilume/` with SHA-256 manifest
- Desktop launcher at `~/.local/bin/densilume`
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
cut until all open issues are resolved. Parked pending a Dmax
decision: infrared/hardware ICE (blocked on a driver path that exposes
the IR channel). Frame-detection sensitivity controls are no longer
parked — they landed in the preview window (see Unreleased).
