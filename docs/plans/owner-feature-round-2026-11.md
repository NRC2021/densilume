# Plan: Owner feature round — output depth, preview/frame scanning, multi-pass align & merge

**Date:** 2026-11-29
**Author:** Boss Pickle (Planner session, GLM-5.3)
**Authorized by:** River / Luz (owner), recorded as ADR-0007
**Issues:** GitHub #32 (depth), #33 (acquisition core), #34 (align & merge),
#35 (preview dialog), #36 (live verification + release 1.0.1)

## Goal

Make Pickle Negatives Studio usable as a real film-scanning workflow, per the
owner's request: output bit-depth options (16/48/64-bit files), a preview
window where each frame ("exposure") of a strip can be selected and scanned
as **separate files**, and multi-pass capture with **automatic alignment and
merging** — fixing the SilverFast pain where its 2-layer multi-exposure TIFFs
"don't line up most the time". Then verify on real hardware and fix whatever
the features shake loose, then cut release 1.0.1.

## Verified facts (do not re-derive)

These were probed live on 2026-11-29 and are the plan's factual ground:

- Scanner: Epson Perfection V550 via `epkowa:interpreter:001:041`, detected
  and healthy. `epsonscan2` backend also present but has no depth control.
- `scanimage --help -d epkowa:...` exposes:
  - `--depth 8|16` — **listed**; 16-bit transfer previously failed
    repeatably (ADR-0006/BLK-002). Owner asked for one careful re-test
    (issue #36, live block only).
  - `--brightness -100..100` and `--contrast -100..100` — usable as the
    exposure-shift knob for multi-pass capture.
  - `--preview=(yes|no)` — native preview mode for the preview window.
  - `-l -t -x -y` in mm, `--source Flatbed|Transparency Unit`,
    `--film-type Positive Film|Negative Film`, resolution list
    400|800|1600|3200.
  - **No infrared/ICE option exists anywhere in the option list.** Hardware
    Digital ICE is therefore unreachable on this driver path. Per the
    owner: skip it, backlog for the future (ADR-0007).
- Python capability matrix:
  - System `python3`: PIL 12.1.1, **no numpy**, GTK4/libadwaita available.
  - `/home/river/.venvs/filmscan/bin/python`: numpy 2.5.5, cv2 5.1.0,
    tifffile 2026.11.26. The venv is a sanctioned tool (hard constraint #4)
    and is invoked via subprocess, never imported.
- CI (`.github/workflows/ci.yml`) enforces on every push/PR:
  - import check of `studio.adapters, studio.settings, studio.icc,
    studio.export, studio.acquire`
  - `ruff check --select E9,F401,F821,F823 studio/ tests/`
  - `xvfb-run -a python3 -m unittest discover -s tests -v` (with
    `GTK_A11Y=none`)
- GUI smoke used throughout the repo: `timeout 5 python3 -m studio`
  (exit 124 = app stayed up = pass). Scanner interactions are **always
  stubbed** in tests; no test may talk to the real scanner.

## Constraints + conventions (binding on every block)

- Hard constraints from `AGENTS.md`: no VueScan, no reverse engineering, no
  sudo, no pip, **originals are never modified** (copy, never overwrite),
  power-cycle + solid green before any scan attempt following a failure,
  only one app uses the scanner at a time.
- Honesty rule (ADR-0006/0007): the UI must state plainly that **capture is
  8-bit** and deeper files are upconverted; multi-pass is exposure-shifted
  capture aligned and merged in software; no infrared-based ICE exists on
  this path. Never claim capabilities the hardware cannot deliver.
- Git: use `PATH="$HOME/.local/bin:$PATH" git ...`; commit as
  `Boss Pickle <boss-pickle@localhost>`; message format `feat: ...`,
  `test: ...`, `docs: ...`.
- Each block works **only** in its assigned worktree under
  `.worktrees/`, on its assigned branch. Workers commit, push, and open a
  PR referencing their issue. **Workers do not merge their own PRs** — the
  orchestrator verifies and merges.
- Every block's "Done" = its verify commands pass in its worktree:
  1. `python3 -m unittest discover -s tests -v` (system python3)
  2. `ruff check --select E9,F401,F821,F823 studio/ tests/` (skip gracefully
     with a note if ruff is not installed locally; CI will still enforce)
  3. `timeout 5 python3 -m studio` (GUI smoke, exit 124 = pass)
- Never break an existing test. Never edit files listed in a block's
  off-limits list.

---

## Blocks

### Block A — Output depth module (issue #32)

- **Goal:** A headless `studio/depth.py` that converts an 8-bit capture into
  16-bit grayscale, 48-bit RGB, or 64-bit RGBA output files, honestly
  labeled, never touching the original.
- **Context:** The V550 capture path is 8-bit only (verified). This module
  is the *output* side of the owner's bit-depth request. It runs under
  system python3 (pure stdlib + PIL) with the filmscan venv as an optional
  subprocess backend for 48/64-bit TIFF writing (system PIL cannot write
  multi-channel 16-bit TIFFs).
- **Scope:**
  - Create `studio/depth.py`
  - Create `studio/depth_venv_script.py` (run BY the venv python; imports
    tifffile/numpy freely — it never imports studio)
  - Create `tests/test_depth.py`
  - Off-limits: every other file, especially `studio/ui/*`, `acquire.py`.
- **Steps:**
  1. `studio/depth.py` public API (module docstring in the house style —
     see `studio/framedetect.py` and `studio/icc.py`):
     - `OUTPUT_DEPTHS = ("8", "16-gray", "48-rgb", "64-rgba")`
     - `DEPTH_LABELS = {"8": "8-bit RGB (no conversion)", "16-gray":
       "16-bit grayscale", "48-rgb": "48-bit RGB (16-bit per channel)",
       "64-rgba": "64-bit RGBA (16-bit per channel)"}`
     - `DEPTH_NOTE = "Capture is 8-bit (verified V550/epkowa limit); output files are upconverted after the scan."`
     - `VENV_PYTHON = Path.home()/".venvs"/"filmscan"/"bin"/"python"`
     - `venv_available() -> bool` — venv python exists and
       `subprocess.run([venv, "-c", "import tifffile, numpy"])` succeeds;
       cache the result at module level.
     - `available_depths() -> tuple` — `("8", "16-gray")` plus
       `("48-rgb", "64-rgba")` when `venv_available()`.
     - `convert_depth(input_path, output_path, depth) -> dict` —
       **never raises** (error dicts, matching `framedetect`'s contract):
       `{"success", "error", "depth", "backend", "bits_per_sample",
       "output_path", "input_unchanged"}`.
       - `"8"`: byte-for-byte `shutil.copyfile`; backend `"copy"`.
       - `"16-gray"`: PIL open → `convert("L")` → widen each value v to
         `v * 257` into `array.array("H")` →
         `Image.frombytes("I;16", size, a.tobytes())` → save TIFF with
         `description=DEPTH_NOTE` (if the PIL build rejects the
         `description` kwarg, save without it — never fail the save over a
         metadata nicety). Backend `"pil"`.
       - `"48-rgb"` / `"64-rgba"`: require the venv; run
         `[VENV_PYTHON, path_to_depth_venv_script, input, output, mode]`
         where mode is `48` or `64`. `depth_venv_script.py`:
         `tifffile.imread(input)` → `astype(numpy.uint16) * 257` → for 64
         append a `numpy.full((H, W, 1), 65535, uint16)` alpha channel →
         `tifffile.imwrite(output, arr, description=...)`. Backend
         `"venv"`.
       - Validate `depth` against `OUTPUT_DEPTHS` and input existence →
         error dicts, no exceptions.
       - The input file is only ever opened read-only. After every
         conversion the caller-visible contract includes
         `"input_unchanged": True` after verifying the input's mtime+size
         were not altered (cheap, honest check).
  2. `tests/test_depth.py`:
     - 8-bit passthrough: output bytes hash == input hash; input untouched.
     - 16-gray: synthetic gradient → PIL readback mode is `I;16`, size
       preserved, max sample in 16-bit space (e.g. a 255 input pixel reads
       back 65535, a 0 pixel reads back 0); input untouched.
     - 48-rgb / 64-rgba: `@unittest.skipUnless` on venv presence; readback
       **via the venv tifffile** (system PIL readback of 16-bit RGB is
       not trustworthy): dtype uint16, channel count 3/4, sample check
       v*257.
     - Bad depth id, missing input → error dicts, no exception.
     - `available_depths()` with and without venv (monkeypatch
       `venv_available`).
- **Verify:**
  - `python3 -m unittest tests.test_depth -v` then the standard trio
    (discover, ruff, GUI smoke).
- **Done:** all tests above pass; `python3 -c` one-liner demo converting a
  synthetic TIFF to each available depth succeeds with readback bits
  verified.
- **Depends on:** none.

### Block B — Acquisition core: preview, per-frame, multi-pass (issue #33)

- **Goal:** Extend `studio/acquire.py` with a native preview scan, a
  per-frame area scan with brightness control, and a sequential
  multi-frame/multi-pass orchestrator — the acquisition plumbing for
  issues #35 and the owner's "each exposure as its own file".
- **Context:** `scan_8bit()` already exists and takes `area` in mm; the
  epkowa backend exposes `--preview`, `--brightness`, and mm geometry
  (see Verified facts). Existing callers (`studio/ui/scan_page.py`) must
  keep working unchanged — this block does NOT touch any UI file.
- **Scope:**
  - Edit `studio/acquire.py` (additive changes only)
  - Create `tests/test_acquire_frames.py`
  - Off-limits: every UI file, `depth.py`, `hdr.py`, `framedetect.py`.
- **Steps:**
  1. Extend `scan_8bit` with `brightness: int = 0` (keyword-only, default
     0). When nonzero, append `["--brightness", str(brightness)]` to the
     command after the film-type handling. All existing call sites are
     unaffected (default 0 → identical command).
  2. Add `preview_scan(output_path, device=None, source="Flatbed",
     film_type=None, timeout=180) -> dict`:
     - Same skeleton as `scan_8bit` but: `--mode Color`, `--depth 8`,
       `--preview yes`, **no** `--resolution` flag (backend preview
       default is fast), full-platen geometry flags.
     - On success, open the TIFF with PIL and read the actual DPI:
       `im.info.get("dpi")` → store `"dpi": (xdpi, ydpi)` floats; if the
       tag is missing, fall back to `(400.0, 400.0)` and set
       `"dpi_assumed": True` (absent/False otherwise). Also record
       `"width"`, `"height"`.
     - Device auto-detection and error handling mirror `scan_8bit`
       (`ScannerNotReady`, `AcquisitionError`).
  3. Add `scan_frame(output_path, area_mm, brightness=0, device=None,
     resolution=400, source="Flatbed", film_type=None, timeout=600)
     -> dict`:
     - `area_mm` is a 4-tuple `(left, top, width, height)` in mm.
     - Validate: numeric, within platen bounds (0..215.9 × 0..297.18),
       positive width/height. Clamp slightly-out boxes and record a
       `"clamped": True` note; raise `AcquisitionError` (clear message)
       only for non-numeric/degenerate input.
     - Delegate to `scan_8bit(..., area=area_mm, brightness=brightness)`.
  4. Add `scan_frames(frames_mm, output_pattern, passes=(0,),
     resolution=400, source="Flatbed", film_type=None,
     on_frame_start=None, on_frame_done=None, frame_timeout=600,
     stop_check=None) -> dict`:
     - `frames_mm`: list of mm 4-tuples. `output_pattern`: a `str.format`
       template that must contain `{index}` (1-based frame number),
       e.g. `"/outdir/roll_frame{index:02d}.tiff"`; raise `ValueError`
       if `{index` is missing.
     - Single-pass (`len(passes) == 1`): each frame's file is
       `output_pattern.format(index=i)`.
     - Multi-pass: pass p (1-based) of frame i writes
       `output_pattern.format(index=i)` with `_p<p>` inserted before the
       extension (deterministic, testable; the merged single file is
       produced later by the caller via `studio/hdr.py`).
     - Sequential — one scanner, one scan at a time. Before each frame,
       consult `stop_check()`; if it returns truthy, stop; remaining
       frames get `"error": "cancelled"`; result carries
       `"stopped": True`.
     - One frame's failure does NOT abort the rest: record the error in
       that frame's result, continue.
     - Frame result: `{"index": i, "area_mm": tuple, "files": [paths],
       "error": None|str, "duration": float}`. Callbacks
       `on_frame_start(index, total)` and `on_frame_done(index, result)`
       run in the calling thread (the UI wraps them with
       `GLib.idle_add`).
     - Overall result: `{"frames": [frame results], "stopped": bool,
       "total": N, "completed": N_done}`.
     - `passes` entries are brightness offsets applied per pass
       (`scan_frame(..., brightness=offset)`).
  5. `tests/test_acquire_frames.py` — every test monkeypatches
     `studio.acquire.subprocess.run` (fake proc with `returncode`/stdout/
     stderr, plus a helper that writes a real ≥1000-byte TIFF to the
     `-o` path so the size check passes):
     - brightness flag present iff nonzero; geometry flags correct;
       film-type flag only for TPU source (mirrors existing behavior).
     - `preview_scan`: flags include `--preview yes`; DPI readback from
       a PIL-written TIFF carrying `dpi=(150, 150)`; dpi-assumed fallback
       when the tag is absent.
     - `scan_frames`: naming single- vs multi-pass; `stop_check` honored
       before the next frame; failure isolation (frame 2 fake returns
       rc 1 → frames 1 and 3 succeed); pattern validation raises;
       callbacks receive 1-based indices.
     - `scan_frame` area clamping and the degenerate-area error.
- **Verify:** `python3 -m unittest tests.test_acquire_frames -v` + the
  standard trio.
- **Done:** all tests pass; `python3 -c "import studio.acquire"` import
  check clean; no behavioral change to `scan_8bit` when brightness is
  default.
- **Depends on:** none.

### Block C — Align + merge module (issue #34)

- **Goal:** A headless `studio/hdr.py` that registers multi-pass scans
  (translation at minimum, full affine via the venv when available) and
  merges them into one TIFF — the "auto lined up and layer it properly"
  the owner asked for, replacing SilverFast's misaligned 2-layer output.
- **Context:** Multi-pass scans of the same frame drift by small
  translation (mechanics), sometimes rotation. The venv has cv2
  (`findTransformECC`) for high-quality alignment; system python3 must
  still work for CI with a pure-PIL translation search. Capture is 8-bit,
  so merged output stays 8-bit; deep-bit output is Block A's job.
- **Scope:**
  - Create `studio/hdr.py`
  - Create `studio/hdr_venv_script.py` (run BY the venv python; may import
    cv2/numpy/tifffile; never imports studio)
  - Create `tests/test_hdr.py`
  - Off-limits: `acquire.py`, all UI files, `depth.py`.
- **Steps:**
  1. `studio/hdr.py` public API (never-raises contract, error dicts):
     - `VENV_PYTHON` (same value as Block A).
     - `venv_available() -> bool` — venv python exists and
       `import cv2, numpy, tifffile` succeeds; cached.
     - `align_passes(reference_path, moving_path, output_path) -> dict`
       with `{"success", "error", "dx", "dy", "rotated", "method",
       "output_path"}`:
       - venv path (`method: "venv-ecc"`): subprocess to
         `hdr_venv_script.py align ref moving output` — grayscale,
         downscale to ≤1000 px on the long edge, cv2.findTransformECC
         (MOTION_EUCLIDEAN, ≤100 iterations), warp the moving image to
         the reference, save; print a one-line JSON report
         `{"dx":…, "dy":…, "alpha":…}` the parent parses.
       - PIL fallback (`method: "pil-translation"`), used when the venv
         is absent: downscale both to ≤256 px wide grayscale; exhaustive
         search dx, dy ∈ [-32, 32] thumbnail-px minimizing RMS via
         `ImageChops.difference` + `ImageStat.Stat`; apply the recovered
         shift at full resolution with
         `Image.transform(size, Image.AFFINE, (1, 0, -dx, 0, 1, -dy))`;
         `rotated` is always False on this path.
     - `merge_passes(input_paths, output_path) -> dict` with
       `{"success", "error", "method", "report"}`:
       - Requires ≥2 input paths → otherwise an honest error dict.
       - venv path: subprocess to `hdr_venv_script.py merge out --ref 0
         in1 in2 [in3…]` — align every pass to pass 0 (ECC), then
         per-pixel weighted blend: weight each pass by
         `1 - |2*(v/255) - 1|` (1 at mid-range, 0 at clipped ends),
         Gaussian-smooth the weights (k≈15) to avoid seams, output
         `Σ w·v / (Σ w + 1e-6)`, saved as 8-bit RGB TIFF with a
         description noting "Merged from N aligned passes".
       - PIL fallback (2 passes only; >2 without venv → error dict):
         translation-align pass 1 to pass 0, build the same closeness
         masks via `point()` LUTs, blur them with
         `ImageFilter.GaussianBlur(8)`, combine with
         `ImageChops.multiply/add` chains and normalize to 8-bit.
       - `report` includes per-pass `dx/dy`, and
         `rms_between_passes` (ImageStat RMS of the grayscale difference
         between the raw first two passes) — this tells the live
         verification whether brightness-shifted passes actually carry
         different data.
     - Inputs are only ever read. Output is a new file.
  2. `tests/test_hdr.py`:
     - Synthetic 400×300 texture (noise + drawn shapes) shifted by a
       known (+7, −4) via `Image.transform` → `align_passes` recovers
       dx≈7, dy≈−4 (±1 px) and the aligned output matches the reference
       (small RMS bound) — on BOTH the PIL path and (skipUnless venv)
       the ECC path.
     - ECC path with a 0.3° rotation (skipUnless venv): aligned output
       RMS against reference under a modest bound.
     - `merge_passes` of two identical passes → ≈ input (mean abs
       diff < 2).
     - Exposure-merge: a dark pass with clipped highlights and a bright
       pass with clipped shadows → spot-check that a formerly-clipped
       highlight in the dark pass comes from the bright pass and vice
       versa.
     - Error paths: missing file, single pass → error dicts.
- **Verify:** `python3 -m unittest tests.test_hdr -v` + the standard trio.
- **Done:** all tests pass on system python3 with AND without the venv
  present (venv tests skip cleanly).
- **Depends on:** none.

### Block D — Preview dialog + Scan page wiring (issue #35)

- **Goal:** The owner-facing feature: a preview window showing the preview
  scan with selectable, auto-detected frames ("exposures"), scanning each
  selected frame to its own file — with optional multi-pass capture
  (align + merge) and the chosen output depth — plus the Scan page's
  output-depth selector.
- **Context:** Depends on merged Blocks A (depth), B (acquisition), C
  (hdr). UI patterns to copy: `studio/ui/scan_page.py` (ComboRows,
  threading + `GLib.idle_add`, `_set_accessible_label`,
  settings persistence with `_loading` guard), `studio/ui/recovery_options.py`
  (shared groups), `studio/ui/convert_page.py` (`request_stop` stop-flag
  pattern). Use `Gtk.Window` for the dialog (transient, modal) — do not use
  `Adw.Dialog` (libadwaita version not guaranteed).
- **Scope:**
  - Create `studio/ui/preview_dialog.py`
  - Edit `studio/ui/scan_page.py`
  - Edit `studio/settings.py` (DEFAULTS additions only)
  - Create `tests/test_preview_dialog.py`, `tests/test_scan_page_depth.py`
  - Off-limits: `acquire.py`, `depth.py`, `hdr.py`, `framedetect.py`,
    `window.py`, all other pages.
- **Steps:**
  1. `studio/settings.py` — add to `DEFAULTS`: `"depth_index": 0`,
     `"multiexposure_enabled": False`, `"multiexposure_offset": -40`.
     Nothing else changes.
  2. `studio/ui/scan_page.py`:
     - Replace the locked `_bitdepth_row` ActionRow with
       `self._depth_row = Adw.ComboRow(title="Output Bit Depth")`; model
       lists `DEPTH_LABELS[d]` for each `d` in
       `depth.available_depths()`. Row subtitle (or group description):
       depth.`DEPTH_NOTE`. Persist/restore via `depth_index` with the
       `_loading` guard; map the selected row back to a depth id stored
       on `self`.
     - Post-scan hook: when the selected depth is `"8"`, behavior is
       exactly today's. Otherwise, the *capture* goes to
       `<chosen_dir>/<stem>_capture8.tiff` (pass that as
       `scan_8bit`'s `output_path`), and after a successful scan
       `depth.convert_depth(capture_path, chosen_path, depth)` produces
       the user-facing deep file. The 8-bit capture is preserved on
       disk and mentioned in the completion status. Never convert in
       place; never modify the capture file.
     - Add a "Preview & Select Frames…" button (secondary style, next to
       Start Scan) that opens `PreviewDialog` transient for the root
       window, passing current scan settings (resolution, source,
       film_type, depth id, output path). Button is insensitive while a
       scan or preview session is running.
  3. `studio/ui/preview_dialog.py` — class `PreviewDialog(Gtk.Window)`:
     - Constructor: `PreviewDialog(settings=None, scan_options=None)`;
       `scan_options` dict: `resolution`, `source`, `film_type`,
       `depth_id`, `output_path`. Default size 900×700, modal, transient
       set by the caller. A `_destroyed` flag guards every
       `GLib.idle_add` callback (standard pattern: wrap idle callbacks
       so they no-op after close).
     - Layout: `Adw.HeaderBar` with buttons: Refresh Preview,
       Detect Frames, Stop (insensitive unless scanning), and
       "Scan Selected Frames…" (suggested-action). Body: a
       `Gtk.ScrolledWindow` containing a `Gtk.Overlay` —
       `Gtk.Picture` (preview pixbuf, scaled to ≤800 px on the long
       edge via `GdkPixbuf.Pixbuf.new_from_file_at_scale`) with a
       transparent `Gtk.DrawingArea` overlay on top whose draw func
       paints the frame rectangles (selected: filled translucent accent
       `rgba(53,132,225,0.35)` + solid border; unselected: thin gray
       border) from `self._frames`; a button-press gesture on the
       overlay hit-tests and toggles the frame under the cursor.
       Below: an `Adw.PreferencesGroup` frame checklist — one
       `Adw.ActionRow` + `Gtk.CheckButton` per frame, labels from
       `format_frame_label(i, mm_box)` (e.g. "Frame 1 — 36.5 × 24.0 mm"),
       synced both ways with the overlay; "All"/"None" rows. Then a
       multi-exposure group: `Adw.SwitchRow` "Multi-pass capture
       (auto-align & merge)" and `Adw.SpinRow` "Extra-pass brightness
       offset" (-100..100, step 5) with subtitle explaining: a second
       pass is scanned at a shifted brightness, aligned, and merged —
       no more misaligned multi-exposure layers. Then a status label and
       a pulsing `Gtk.ProgressBar` (visible only while busy).
     - Preview file: `~/.cache/pickle-negatives/preview.tiff`
       (disposable; create the dir). "Refresh Preview" runs
       `acquire.preview_scan` in a thread; on completion stores the
       preview's pixel size and DPI, loads the pixbuf, and
       **automatically runs `framedetect.detect_frames`** on the preview
       file, converting detected boxes from preview pixels to mm via
       the stored DPI; all frames start selected. If detection finds
       none, status says so (framedetect's `note`) — the user can still
       click-drag? NO — keep scope: selection of detected frames only;
       status text suggests adjusting the strip placement if none found.
     - Module-level pure functions (headless-tested):
       `px_to_mm(box, dpi)`, `mm_to_scan_area(mm_box)` (clamps to platen
       bounds 0..215.9 × 0..297.18), `hit_test(frames, x, y)`,
       `format_frame_label(index, mm_box)`.
     - "Scan Selected Frames…": builds the output pattern
       `{chosen_dir}/{stem}_frame{index:02d}.tiff` from the scan
       option's output path; `passes = (0,)` or, when the switch is on,
       `(0, offset)`. In a thread, per selected frame in order:
       1. `acquire.scan_frames([mm], pattern_for_this_frame, passes=…)`
          (one call per frame keeps progress simple — or one call for
          all frames; implementer's choice, but progress callbacks and
          the stop flag must work either way).
       2. Multi-pass: `hdr.merge_passes([pass1, pass2], merged_path)`
          where `merged_path` is the frame's final path and the pass
          files carry Block B's `_pN` suffix.
       3. Depth ≠ "8": `depth.convert_depth(frame_file,
          frame_file_capture8_renamed…)` — same convention as the Scan
          page: the pass/merged 8-bit file gets a `_capture8` suffix and
          the deep file takes the frame's final path.
       Stop button sets the stop flag (checked between frames; the
       in-flight scan finishes — same honesty as `convert_page`'s
       Escape). Status label narrates per frame ("Scanning frame 2 of
       4…"). On completion: exactly one output →
       `root.on_scan_complete(path)`; more than one →
       `root.handle_opened_files(paths)` (routes them to the Queue
       page, which is the right place for a batch of frames). `root`
       comes from `get_ancestor(Gtk.Window)` and every use is guarded.
     - Accessibility: `_set_accessible_label`-style labels on every
       button (copy the helper); tooltips throughout.
  4. `tests/test_preview_dialog.py` (scanner always stubbed):
     - Pure functions: `px_to_mm`/`mm_to_scan_area` round-trips, clamping,
       `hit_test` boundary behavior, label formatting.
     - Dialog construction with a synthetic preview TIFF (PIL-drawn
       three-frame strip with clear gaps — reuse `tests/test_framedetect.py`
       synthesis tricks if suitable); detect → 3 frames, all selected;
       toggling via the checklist/overlay logic; scan flow with
       monkeypatched `acquire.preview_scan`/`acquire.scan_frames`/
       `hdr.merge_passes`/`depth.convert_depth` stubs asserting call
       shapes (pattern, passes, depth) and that outputs route to
       `on_scan_complete` vs `handle_opened_files` per count.
     - Settings round-trip: multi-exposure switch + offset + depth
       persist (follow `tests/test_settings.py` temp-file pattern).
  5. `tests/test_scan_page_depth.py`: depth ComboRow restore/persist;
     post-scan depth application with monkeypatched `scan_8bit` +
     `depth.convert_depth` (assert capture path naming, chosen path
     gets the deep file, capture file preserved); depth "8" flow
     byte-identical to the old behavior.
- **Verify:** new tests + the standard trio; also
  `timeout 8 ~/.local/bin/pickle-negatives-studio` still shows no
  GLib-GIO-CRITICAL (regression guard for the installed launcher).
- **Done:** all tests pass; a stubbed end-to-end preview→select→scan→
  merge→depth flow works headlessly; GUI smoke clean.
- **Depends on:** A, B, C (all merged).

### Block E — Live verification, bug-fix round, release 1.0.1 (issue #36)

- **Goal:** Verify the new features on the real V550, fix what breaks,
  update the docs honestly, and cut release 1.0.1.
- **Context:** Orchestrator-led, after Block D merges. The scanner is
  detected healthy. `iscan` must be closed. Hard constraint #6: the
  scanner must be power-cycled with a solid green light before any scan
  attempt that follows a failure — 16-bit failed earlier today, so the
  owner is asked to power-cycle before the 16-bit re-test.
- **Steps:**
  1. Preconditions: `scanimage -L` shows the V550 with its proper model
     name; owner confirms solid green after a power-cycle; no other app
     holds the scanner.
  2. 16-bit re-test (one attempt): `scan_frame`-style small-area Color
     scan with `--depth 16` (center ~50×50 mm, 400 dpi, timeout 180 s).
     Record outcome verbatim (stderr tail) in the ADR-0006 appendix and
     CHANGELOG. On failure: stop, owner power-cycles again, confirm
     green, wait, continue with 8-bit tests. On success: escalate to the
     owner before building any 16-bit capture path (that would be a new
     block, not an improvisation).
  3. Preview: run `acquire.preview_scan` live → record DPI, size,
     duration.
  4. Frame detection on the live preview; pick the detected frames.
  5. Frame scans: `scan_frames` on up to 2 detected frames, single-pass,
     400 dpi → verify files valid.
  6. Multi-pass: one frame, passes `(0, -40)` → `hdr.merge_passes` →
     verify: offsets small, `rms_between_passes` recorded (does the
     brightness shift change captured data?), merged file valid.
  7. Depth: convert one merged frame to 48-rgb → readback bits == 16×3
     via the venv.
  8. GUI smoke: `timeout 5 python3 -m studio` (exit 124 = pass), plus
     the installed-launcher regression.
  9. Full suite: `python3 -m unittest discover -s tests -v` and
     `/home/river/.venvs/filmscan/bin/python -m pytest tests/ -q` and
     the ruff selection.
  10. Bug-fix round: every defect found above is fixed on the release
      branch with a regression test before proceeding. The owner asked
      for exactly this: "fix the bugs with the features".
  11. Release 1.0.1: update every 0.0.1 version reference (grep the repo:
      `studio/main.py` or wherever the version string lives, AGENTS.md,
      CLAUDE.md, install.sh, README if applicable); CHANGELOG `[1.0.1]`
      entry covering all five issues; `docs/USER_MANUAL.md` sections for
      the preview window, frame scanning, output depth, and multi-pass
      (with the honest limitations text); TASK_BOARD completed rows;
      ROADMAP progress ticks; backlog entry for infrared ICE as a future
      feature (probe result recorded); commit, tag `1.0.1`, push branch
      + tag; close remaining issues.
- **Verify:** everything above passes; the release tag exists on origin;
  no open GitHub issues remain (repo release rule).
- **Done:** live-verified features, green CI, tagged 1.0.1.
- **Depends on:** D merged.

---

## Dependency graph

```
A (depth)      ─┐
B (acquisition) ─┼──→ D (preview dialog + wiring) ──→ E (live verify, fixes, release 1.0.1)
C (hdr)        ─┘
```

A, B, C are file-disjoint and run in parallel. D starts only after A, B,
C are merged to main. E starts after D merges.

## Merge intent

- Orchestrator merges, in dependency order, after re-running each block's
  verify commands in that block's worktree. Tests run on main after every
  merge — a conflict resolved wrong is worse than a conflict.
- File ownership is disjoint by design; the only expected near-miss is
  `studio/ui/scan_page.py`, which Block D edits **after** Blocks A/B/C
  merged (A deliberately does not touch it). No other overlaps exist.
- If reality contradicts this plan (e.g., epkowa rejects `--preview yes`
  in combination with other flags), the block records the finding, adapts
  the flag set minimally within its own files, and reports it back — that
  is a verified-facts update, not a plan-level redesign. Anything larger
  escalates to the orchestrator.

## Task-level acceptance criteria

1. `python3 -m unittest discover -s tests` passes (system python3) with
   the new tests included; venv pytest green (GUI tests skip there).
2. CI green on main after every merge.
3. Scan page offers output depths 8/16/48/64 (48/64 only when the venv
   backend is present), with the honest capture-is-8-bit note visible.
4. A preview scan opens in the preview window, frames are auto-detected
   and individually selectable, and each selected frame scans to its own
   file; multi-pass frames come out as ONE aligned, merged file per frame.
5. Live hardware session: all steps recorded; 16-bit outcome documented
   either way; no scanner hammering (power-cycle rule respected).
6. Release 1.0.1 tagged and pushed; no open issues; CHANGELOG + manual
   updated.
