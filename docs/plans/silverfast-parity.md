# SilverFast editing parity: gap analysis and implementation plan

- **Status:** ACCEPTED. The owner approved
  [ADR-0011](../decisions/ADR-0011-silverfast-editing-parity.md) on
  2026-11-30. Work is tracked as GitHub Issues #71–#117 (one per PAR
  item; PAR-01 = #71) under tracking issue
  [#70](https://github.com/NRC2021/densilume/issues/70), grouped into
  GitHub milestones M0–M6. The dependencies in §5 are recorded on each
  issue as GitHub "blocked by" links.
- **Names (2026-12-06, #169):** every work item is now named only by its GitHub issue
  number. The PAR-xx codes below are this plan's original labels; don't use them in new
  titles, branches, commits or PRs. This table is the one place they are mapped:

  | Old code | Issue | | Old code | Issue |
  |---|---|---|---|---|
  | PAR-01 | #71 | | PAR-40 | #95 |
  | PAR-02 | #72 | | PAR-41 | #96 |
  | PAR-03 | #73 | | PAR-42 | #97 |
  | PAR-04 | #74 | | PAR-43 | #98 |
  | PAR-05 | #75 | | PAR-44 | #99 |
  | PAR-06 | #76 | | PAR-50 | #100 |
  | PAR-10 | #77 | | PAR-51 | #101 |
  | PAR-11 | #78 | | PAR-52 | #102 |
  | PAR-12 | #79 | | PAR-53 | #103 |
  | PAR-13 | #80 | | PAR-54 | #104 |
  | PAR-14 | #81 | | PAR-55 | #105 |
  | PAR-15 | #82 | | PAR-56 | #106 |
  | PAR-16 | #83 | | PAR-57 | #107 |
  | PAR-17 | #84 | | PAR-60 | #108 |
  | PAR-18 | #85 | | PAR-61 | #109 |
  | PAR-19 | #86 | | PAR-62 | #110 |
  | PAR-20 | #87 | | PAR-63 | #111 |
  | PAR-30 | #88 | | PAR-64 | #112 |
  | PAR-31 | #89 | | PAR-65 | #113 |
  | PAR-32 | #90 | | PAR-70 | #114 |
  | PAR-33 | #91 | | PAR-71 | #115 |
  | PAR-34 | #92 | | PAR-72 | #116 |
  | PAR-35 | #93 | | PAR-73 | #117 |
  | PAR-36 | #94 | |  |  |

- **Date:** 2026-11-30
- **Baseline:** `main` @ `8b60721` (release 1.1.2)
- **Supersedes nothing.** This plan builds on RES-01
  (`research/feature_parity_matrix.md`) and RES-07
  (`research/combined_feature_baseline.md`). RES-07's per-item code
  evidence is not repeated here.

## 0. Scope, sources, and ground rules

**Goal:** a photographer can do every *editing and workflow task* that
SilverFast 9 (Ai Studio, the full edition) offers, inside Densilume
Studio. That covers prescan, frame setup, tone and colour, negative
conversion, restoration, colour management, batch work and archiving.
Parity means the same *task* can be done. It does not mean cloning
LaserSoft's UI or algorithms.

**Sources.** SilverFast tool names and one-line descriptions come from
LaserSoft's own pages, accessed 2026-11-30:

- [L1] Feature highlights:
  <https://www.silverfast.com/about-silverfast-why-scanning-basics-of-scanning/why-silverfast/silverfast-feature-highlights/>
- [L2] Ai Studio product page ("SilverFast Ai Studio includes the full
  functionality"):
  <https://www.silverfast.com/products-overview-products-company-lasersoft-imaging/silverfast-scanner-software/silverfast-ai-studio/>

Edition gating comes from RES-01, which used the 2020-10-20 comparison
chart [S9] and First Steps [S10]. Under `research/SOURCES.md` these are
**vendor documentation and marketing claims**. Nothing was verified
against running SilverFast: it has no Linux build, and VueScan and
reverse engineering are forbidden. Rows marked *(not on L1/L2)* are
standard editing features that a SilverFast user expects but that the
fetched pages do not name.

**Ground rules that carry over unchanged:**
- originals are never modified;
- labels stay honest: no "AI", "ICE" or "infrared" for software
  features, and capture is 8-bit;
- no sudo, no pip, no reverse engineering;
- in the app process, use stdlib + PIL + PyGObject only;
- do heavier math in the filmscan venv, as a subprocess.

**Trademarks.** NegaFix, SRDx, iSRD, GANE, AACO, ACR, GCC, SCC, SC2G,
WorkflowPilot, JobManager, PrinTao, HDRi and VLT are LaserSoft names.
This document uses them only to identify the comparison. Densilume
features get descriptive names of their own (for example "Negative
conversion", "Dust & scratch repair", "Grain & noise reduction").

**Status labels** are the RES-07 set: HAVE · PARTIAL · MISSING ·
HARDWARE-GATED · OUT-OF-SCOPE.

## 1. Executive summary

Densilume already covers SilverFast's *acquisition* side well:

- three preview qualities;
- automatic frame detection;
- per-exposure capture settings;
- batch frame scanning;
- software multi-exposure (align + merge);
- archiving with checksums.

The *editing* side is thin. It has 8-bit global levels with one LUT
shared by R, G and B, a single white-balance pipette, 8 creative looks,
USM, a median grain filter and Smart Heal. Negative inversion happens
only inside external converters, which the user cannot control live.

Most SilverFast tools cannot be added well until **four structural
gaps** are closed. Closing them is milestone M0:

1. **No editing model.** Per-exposure settings are an in-memory dict.
   They are applied once, at scan time
   (`ui/preview_window.py:apply_exposure_adjustments`), and then
   forgotten. SilverFast's core loop is prescan → adjust with live
   feedback → scan with those settings → re-optimise later (HDRi RAW +
   JobManager). Densilume needs a **persisted, versioned edit recipe**
   that can be applied to any image and edited again later.
2. **No live feedback.** The user sees the effect of an adjustment only
   after a Test Scan, which is a real scanner pass of about 15 s.
   Every tone and colour tool depends on a live preview of the recipe
   on the prescan, plus a before/after toggle.
3. **No way to edit existing files.** Only Scan Selected Exposures
   applies adjustments. The Queue batch-runs converters and nothing
   else. Re-optimising archives, which SilverFast's JobManager does
   for "already scanned images", is impossible today.
4. **8-bit integer math, and no in-house inversion.** PIL cannot hold
   16-bit RGB. Capture is 8-bit (a hardware limit), but inverting a
   negative stretches a narrow density range across the whole output
   range. Doing that in 8-bit integer steps posterises, so precision
   matters here even though the input is 8-bit. Inversion, the heart of
   film scanning, belongs in-house, under live control
   (ADR-0003/0005 currently say "reuse, don't reimplement"; ADR-0011
   proposes amending that).

After M0, the tools are mostly independent, issue-sized work items
(§5).

## 2. Tool-by-tool gap table

### 2.1 Workflow and acquisition

| SilverFast tool | What it does (per vendor) | Densilume today | Status | Plan |
|---|---|---|---|---|
| Preview Concept | "3 different Previews" [L1] | fast / detailed 400 dpi / ultra 800 dpi (`acquire.preview_scan`) | HAVE | none |
| Frame Detection (IFF+) | automatic detection of originals [L1]; all editions (RES-01) | detection v3, sensitivity slider (`framedetect.py`) | HAVE | PAR-52 adds saved layouts |
| Batch Scanning | scan multiple originals automatically [L1] | `scan_frames` + Scan Selected Exposures | HAVE | none |
| Multi-Exposure | extends dynamic range [L1/L2]; SE Plus and up (RES-01) | brightness-shifted passes, ECC-aligned and fused (`hdr.py`). No analog exposure control on V550 | PARTIAL (software-emulated by design) | none |
| Multi-Sampling | averages repeated reads (RES-01: vendor-hosted review only) | none. `hdr.py` fuses exposures; it does not average | MISSING | PAR-56 |
| Auto frame alignment | straightens frames; SE Plus (RES-01) | no rotation or deskew anywhere | MISSING | PAR-50 |
| ExpressScan | detects the arrangement and minimises scan passes [L1] | each exposure is a separate scanner pass | MISSING | PAR-57 |
| JobManager | batch of frames, each with its own settings; optimises already-scanned images [L1/L2]; Ai Studio (RES-01) | per-exposure settings within one session only; Queue runs converters only | PARTIAL | PAR-05, PAR-53 |
| Multi-Tasking | scan and optimise in parallel [L1] | background threads, but optimisation is inline at scan time | PARTIAL | PAR-53 |
| SAC | scan + archive in one command using presets [L1] | scan, convert and export are separate manual steps | MISSING | PAR-55 |
| WorkflowPilot | assistant that walks through the steps in order [L1] | ten-step guide in the manual only | MISSING | PAR-54 |
| Focus Control | manual focus for thick originals [L1] | V550 `epkowa` exposes no focus option (RES-07 §1) | HARDWARE-GATED | none |

### 2.2 Tone and colour

| SilverFast tool | What it does (per vendor) | Densilume today | Status | Plan |
|---|---|---|---|---|
| Image Automatic | one-click optimisation with presets [L1] | auto levels exist only inside the Negative Vibes adapter | MISSING | PAR-12 |
| 16bit Histogram | additive, overlay and channel-separated RGB/CMY views [L1]; Ai Studio | 8-bit overlay + luma; draggable black/mid/white points | PARTIAL | PAR-10 |
| Gradation curves *(RES-01: "gradation controls", S10)* | master and per-channel curves | none | MISSING | PAR-11 |
| Expert Mode | numeric fine adjustment [L2]; Ai Studio | sliders only; levels have no numeric entry | PARTIAL | PAR-20 |
| Neutral Pipette | removes casts; "settable multiple times" [L1] | one pick → WB gains (`adjust.white_balance_gains`) | PARTIAL | PAR-13 |
| Multiple Densitometer | colour-tone measurement points [L1] | live RGB under the cursor; Calibration single-region Dmin | PARTIAL | PAR-14 |
| GCC | global colour correction [L1/L2] | WB gains and the film-look "warmth" only | PARTIAL | PAR-15 |
| SCC | selective colour correction [L1/L2] | none | MISSING | PAR-16 |
| SC2G | selective colour to grey [L1] | none | MISSING | PAR-17 |
| AACO | adaptive contrast; lightens dark areas [L1]; SE Plus and up (RES-01) | none | MISSING | PAR-18 |
| ACR | restores colour in faded images [L1] | none | MISSING | PAR-19 |
| LAB Format | device-independent LAB [L1] | none (PIL `ImageCms` can do LAB) | MISSING | PAR-63 |
| Kodachrome Mode | scans Kodachrome without blue cast [L1]; SE Plus and up | none | MISSING | PAR-35 |

### 2.3 Negative conversion

| SilverFast tool | What it does (per vendor) | Densilume today | Status | Plan |
|---|---|---|---|---|
| NegaFix | negative → positive with film profiles [L1/L2]; own profiles in Ai Studio (RES-01) | external converters only (Convert pane), with no live control. The measured Dmin is written to an XMP *comment* and never applied. The 8 "film profiles" are creative looks for positives, not inversion profiles | PARTIAL | PAR-30…34 |

### 2.4 Restoration and detail

| SilverFast tool | What it does (per vendor) | Densilume today | Status | Plan |
|---|---|---|---|---|
| SRDx | software dust and scratch removal [L1/L2] | Smart Heal: top-hat detection, Telea/median repair, sensitivity setting. No defect-size control, mask overlay, include/exclude areas or long-scratch detection | PARTIAL | PAR-40 |
| iSRD | infrared dust and scratch removal [L1] | no IR channel on the V550 path (ADR-0006, OFR-001) | HARDWARE-GATED | PAR-40 keeps a mask input so an IR mask could plug in later |
| Clone-Tool | clone pixels [L1] | none (preview tools are Draw/Pan/Pick only) | MISSING | PAR-41 |
| GANE | grain and noise elimination [L1] | median filter 0–7, which also destroys detail | PARTIAL | PAR-42 |
| USM | unsharp masking [L1] | PIL USM; only "amount" is exposed (radius 2 and threshold 3 are fixed) | PARTIAL | PAR-43 |
| Descreening | removes moiré from printed originals [L1] | none | MISSING | PAR-44 |

### 2.5 Colour management, output and printing

| SilverFast tool | What it does (per vendor) | Densilume today | Status | Plan |
|---|---|---|---|---|
| Auto IT8 Calibration | automatic scanner calibration with IT8 targets [L1/L2] | none (COLOR-003 parked) | MISSING | PAR-62 |
| HDRi RAW | 48/64-bit archive with raw data + CM info, for later non-destructive optimisation [L1/L2] | the untouched 8-bit capture is kept, but nothing can re-optimise it later. 64-bit needs IR | PARTIAL; 64-bit HARDWARE-GATED | PAR-04, PAR-05, PAR-64 |
| Printer Calibration (ICC) | colour-calibrate a printer [L1] | none. Building a printer profile needs a measuring instrument | MISSING | PAR-61 (soft-proof with user-supplied profiles) |
| PrinTao | printing tool [L1] | none | MISSING | PAR-65 (low priority) |
| Output formats *(not on L1/L2)* | TIFF / JPEG / PSD / JPEG 2000 (RES-01, S10) | TIFF, JPEG. No PNG export, PDF or multi-page TIFF | PARTIAL | PAR-63 |

### 2.6 Archive and library

| SilverFast tool | What it does (per vendor) | Densilume today | Status | Plan |
|---|---|---|---|---|
| VLT (Virtual Light Table) | quick overview of images [L1]; ratings and filters (RES-01) | Library pane: a thumbnail grid of one folder | PARTIAL | PAR-70, PAR-71 |
| ColorServer | converts large numbers of images [L1] | Queue runs converters only | PARTIAL | PAR-53 |
| Image to Web | publish online [L1] | none. Uploading conflicts with offline operation | OUT-OF-SCOPE | PAR-63 adds a "web" export preset |
| JobMonitor | iPhone status app [L1] | none | OUT-OF-SCOPE | none |

### 2.7 Table-stakes editing features *(not named on L1/L2)*

Every serious editor has these, and none exists today:

- rotate and flip;
- crop inside an exposure;
- output size and scaling (target mm/in/px, output dpi, scale %, resampling);
- before/after toggle;
- undo/redo;
- copying settings between frames;
- saved presets (backlog APP-006);
- saturation and vibrance;
- metadata entry (title, date taken, film stock, camera, notes, copyright).

They are covered by PAR-02, PAR-05, PAR-15, PAR-50, PAR-51 and PAR-72.

## 3. Target architecture (milestone M0)

### 3.1 Edit recipe: `studio/recipe.py`

A recipe is a JSON document that says how to turn one source image into
one rendered result. It is the non-destructive layer: the source pixels
are never touched.

```json
{
  "schema": "densilume.recipe/1",
  "source": {"path": "roll07_exposure03.tiff", "sha256": "…", "size": [3770, 2520],
             "kind": "negative-color"},
  "ops": [
    {"op": "geometry",      "v": 1, "rotate": 90, "flip_h": false, "straighten_deg": 0.4, "crop": null},
    {"op": "defect_repair", "v": 1, "sensitivity": 50},
    {"op": "invert",        "v": 1, "base_rgb": [214, 151, 98], "exposure": 0.0},
    {"op": "neutral",       "v": 1, "gains": [1.02, 1.0, 0.97]},
    {"op": "levels",        "v": 2, "master": [0, 1.0, 255], "r": [3, 1.0, 250], "g": null, "b": null},
    {"op": "curves",        "v": 1, "master": [[0,0],[64,58],[192,200],[255,255]]},
    {"op": "sharpen",       "v": 1, "amount": 1.2, "radius": 1.5, "threshold": 3}
  ],
  "output": {"depth": "16", "icc": "srgb", "size": null},
  "app": "Densilume Studio 1.x"
}
```

- **Stored** as a sidecar, `<source>.densilume.json`, beside the
  capture. That is a new file, so the original stays untouched. Export
  copies the sidecar into the archive, and `export_manifest.json`
  records the recipe hash.
- **Order is canonical, not chosen by the user.** Validation rejects
  ops that are out of order. The canonical order keeps today's relative
  order (heal → WB → profile → levels → grain → sharpen) and slots the
  new ops in around it:
  geometry → defect repair → invert → neutral/WB → film look → levels →
  curves → colour (global, selective, to-grey, saturation) → adaptive
  contrast → grain/noise → sharpen → output (ICC, resize, depth). The
  position of film looks relative to the new colour ops is an open
  question (D4).
- **Each op is versioned** (`"v"`). A behaviour change bumps the
  version and keeps the old code path, so old recipes still render the
  same way.
- **Validation** follows the existing `ValueError` contract (ranges
  checked as in `adjust._number`).
- **Migration:** today's exposure dict maps one-to-one onto
  `defect_repair` / `neutral` / `film_look` / `levels` / `grain` /
  `sharpen`.

### 3.2 Op registry and render engine: `studio/ops/`, `studio/render.py`

- Each op is a small module. It declares `ID`, `VERSION`, a parameter
  schema (name, type, range, default), `is_identity(params)`,
  `apply_pil(image, params)`, and optionally `lut(params)`.
- **LUT fusion.** Capture is 8-bit, so every *per-channel 1-D* op
  (invert, neutral gains, levels, curves, exposure) is exactly a
  256-entry function per channel. `render.py` composes runs of these
  ops into one **float LUT per channel**. That composition has no
  intermediate rounding, which removes the posterisation of stacked
  8-bit steps. The fused LUT is then applied:
  - by PIL `point()` for 8-bit output and live proxies (in-process);
  - by the venv (numpy indexing into a float LUT) for 16/48-bit output.
- **Ops that break a LUT run:** spatial ops (defect repair, adaptive
  contrast, grain/noise, sharpen, descreen) and cross-channel ops
  (selective colour, colour-to-grey, ICC). Pillow covers part of the
  cross-channel work in-process: `Image.convert("RGB", matrix)` takes a
  12-tuple affine colour matrix, and conversion to "HSV" supports hue
  masks. Heavier variants run in the venv.
- **API:**
  - `render(image, recipe, upto=None) -> (image, steps)`, in-process;
  - `render_proxy(preview_crop, recipe)` for live preview;
  - `render_file(src, recipe, out, depth)` for final output, which uses
    the venv when available and PIL otherwise, and returns an honest
    result dict.
- `apply_exposure_adjustments` becomes a thin wrapper over `render`. A
  golden test proves the output is byte-identical to today's for every
  existing setting.

### 3.3 Persistent venv worker: `studio/venv_worker.py` + `venv_worker_script.py`

Today each venv call starts a fresh Python and imports cv2/numpy, so it
pays interpreter and import start-up every time (not measured yet;
measure it before PAR-06). That cost is fine for final renders but adds
up over repeated work. A single long-lived worker speaking line-delimited JSON over
stdin/stdout (files are exchanged as TIFF paths) would serve
`render_file`, noise reduction, adaptive contrast and inpainting. It
would keep today's rules: never imports `studio`, has an availability
probe and timeouts, and the caller always has a fallback. The three
existing scripts can migrate to it later; they do not need to move in
M0.

### 3.4 Live preview and the Edit workspace (UI)

- **`AdjustmentPanel`** (`studio/ui/adjust_panel.py`): the right-hand
  settings stack, pulled out of `preview_window.py` (currently 1,671
  lines). It edits a `Recipe` and emits `changed`. Each tool is its own
  panel module under `studio/ui/tools/`.
- **Live render:** on `changed`, debounce about 120 ms with
  `GLib.timeout_add`, then `render_proxy` the selected exposure's crop
  of the preview TIFF in a worker thread. A generation counter drops
  stale results. A before/after toggle and split view come with it.
  Smart Heal on a proxy is approximate; the final render runs it at full
  resolution, and the UI says so.
- **Two hosts for the same panel:**
  - the Preview window, editing an exposure before capture;
  - a new **Edit** pane/window that opens existing TIFFs (Library,
    Convert output, "Open With") and saves recipe + render. This is
    where JobManager-style "optimise already-scanned images" and
    HDRi-style "re-optimise later" live.
- **Settings tools:** copy and paste the recipe between exposures or
  files; save presets (named partial recipes) under
  `~/.config/densilume/presets/`; undo/redo as a recipe history stack.

### 3.5 Project store: `studio/archive_db.py` (backlog ARCH-001)

Use stdlib `sqlite3`, so no new dependency. It holds the
Project → Roll → Frame hierarchy, capture metadata (date, device,
settings, sha256), recipes, ratings, labels and tags. It is needed by
the light table (PAR-71), JobManager (PAR-53) and scan-and-archive
(PAR-55). Files stay on disk as they are; the database indexes them and
never owns pixels.

## 4. Implementation-strategy notes per tool

The engineering approach for each tool, using published methods only:

- **Curves (PAR-11):** monotone cubic (Fritsch–Carlson) interpolation
  through the control points, sampled to 256 entries. It joins the LUT
  run. The UI is a Gtk.Widget on the `HistogramWidget` pattern
  (snapshot drawing + drag gestures), with the histogram behind it.
- **Auto tone (PAR-12):** per-channel percentile black/white points
  with a clip % (default 0.1%) and a mid-grey gamma estimate. Cast
  removal starts with grey-world/white-patch on the positive. Its
  output is ordinary `levels`/`curves` params that the user can see,
  not a hidden op.
- **Multiple neutral points (PAR-13):** with one point, use gains as
  today. With 2–4 points, solve least-squares per-channel gains (or a
  per-channel curve through the points). Add black-point and
  white-point pipettes that set levels.
- **Densitometer (PAR-14):** up to 8 pinned points showing
  before → after values in RGB 0–255, %, HSL, LAB (via `ImageCms`) and
  density (`-log10(v/255)`), all computed from the original and the
  proxy render.
- **Global colour (PAR-15):** colour balance by tonal range (shadow,
  mid and highlight weights by luminance, with offsets for cyan–red,
  magenta–green and yellow–blue), plus saturation and vibrance on
  HSV/LAB.
- **Selective colour (PAR-16):** six hue vectors (R Y G C B M) plus one
  picked custom hue, each with hue, saturation and lightness shifts and
  a smooth (cosine) hue falloff, plus a mask preview. Works in-process
  in HSV for proxies; the venv handles full-resolution float.
- **Colour to grey (PAR-17):** a channel mixer with per-hue weights,
  reusing PAR-16's hue weighting; the output is "L" or neutral RGB.
- **Adaptive contrast (PAR-18):** shadow/highlight recovery from a
  large-radius blurred luminance mask (in-process). In the venv, CLAHE
  on the LAB L channel can add a "local contrast" strength.
- **Faded-colour restoration (PAR-19):** per-channel robust stretch of
  the faded dye layers plus a saturation lift. It is presented as an
  automatic preset over PAR-11/15 params, so its effect stays
  inspectable.
- **Negative inversion (PAR-30):** RES-03 §4, with
  `T = I / I_base` per channel, `D = −log10(T)`, per-channel D-range
  normalisation (auto from percentiles or from the profile), and an
  output gamma. Film base comes from a rebate pipette, the Calibration
  pane's measured Dmin, or a profile. Everything is per-channel 1-D, so
  it fuses into the LUT. The RES-03 cross-talk matrix is a later,
  separate op.
- **Dust & scratch v2 (PAR-40):**
  - expose defect size (max component area) and intensity;
  - red mask overlay on the preview;
  - include/exclude polygons stored in the recipe;
  - long-scratch detection (thin elongated components via an
    orientation test);
  - keep the `repair_mask` interface so a future IR mask can replace
    detection.
- **Clone/heal brush (PAR-41):** strokes (source offset, points, radius)
  stored in the recipe and replayed at render time, so the result stays
  non-destructive.
- **Grain & noise (PAR-42):** in the venv, `cv2.fastNlMeansDenoisingColored`
  or a bilateral filter with luminance and chroma strengths. The
  in-process fallback stays the median filter, and the UI labels which
  path ran.
- **Descreening (PAR-44):** pick the screen frequency (lpi) and the
  original's dpi, low-pass at the screen period, then re-sharpen. An
  FFT notch filter in the venv is the stretch goal.
- **Multi-sampling (PAR-56):** N passes at identical settings, aligned
  with the existing `hdr` alignment, then mean or median merged. This
  genuinely reduces 8-bit sensor noise, which is honest, measurable
  value.
- **Scan once, split (PAR-57):** one scan covering the union of the
  ticked exposures, then `extract_frame` for each. That means fewer
  scanner passes, which is ExpressScan's benefit, at the cost of
  per-exposure capture brightness. The UI explains the trade-off.
- **IT8 (PAR-62):** ArgyllCMS (`scanin` + `colprof`) as an external tool
  under `~/.local/opt/densilume/`, run by subprocess. It produces an
  input ICC profile that the recipe's colour op applies via
  `ImageCms`. **Licence audit required before adoption** (D5). The
  target and its reference file are supplied by the user.
- **ICC transforms (PAR-60):** `ImageCms.buildTransform` /
  `buildProofTransform` already ship with system PIL. Add rendering
  intents and black-point compensation, convert into the output space
  (today the profile is only tagged), and soft-proof against a
  user-supplied printer profile (PAR-61).

## 5. Milestones and work items

Each item is sized to be one GitHub Issue. "Accept" lists the
acceptance criteria, which must hold in addition to the standing
invariants (originals untouched, honest labels, scanner stubbed in
tests).

### Standing requirements (every parity issue)

Every parity issue's acceptance includes these. The issues summarise
them in their Assumptions Made; this is the full list.

- Originals are never modified: a test compares the source file's bytes before and after.
- Honest labels: no "AI", "ICE" or "infrared" claims for software features. No LaserSoft trademarks (NegaFix, SRDx, GANE, AACO, …) in UI strings or code; name features for what they do.
- App-process code is stdlib + PIL + PyGObject only. numpy/cv2 only inside a `*_venv_script.py` subprocess under the filmscan venv, with a PIL fallback or an honest failure result.
- Pure modules raise `ValueError` on bad parameters and are headless-testable. Tests never touch the scanner or installed tools; GUI tests use the `GTK_AVAILABLE` skip.
- New UI strings are documented in `docs/USER_MANUAL.md`; `CHANGELOG.md` [Unreleased] and `TASK_BOARD.md` are updated.
- Issue titles, branches, PR titles and commits follow `AGENTS.md` →
  Issues, branches and PRs; the PR says `Closes #<N>`; CI is green.

### M0: Editing foundation (blocks everything else)

| ID | Item | Depends | Accept |
|---|---|---|---|
| PAR-01 | Recipe schema v1 + op registry, porting the 6 existing ops | none | JSON round-trip; ValueError contract; canonical-order validation; golden test: `apply_exposure_adjustments` output byte-identical before and after the port |
| PAR-02 | Render engine with LUT fusion, proxies and before/after | PAR-01 | Fused LUT equals sequential float application within 0.5 LSB; identity recipe returns an equal image |
| PAR-03 | Live adjustment preview in the Preview window (debounced, stale-drop, before/after) | PAR-02 | Moving a slider updates the canvas without a scan; tests drive `changed` and assert a render call with the current recipe |
| PAR-04 | Persist per-exposure recipes as sidecars; the manifest records the recipe hash | PAR-01 | Re-opening a capture restores its settings; export archives the sidecar; the original stays byte-identical |
| PAR-05 | Edit workspace: open existing files, edit, save render + recipe; copy/paste settings; presets; undo/redo | PAR-02…04 | Edit an existing TIFF with no scanner present; a preset applied to 3 files gives 3 renders and 3 sidecars |
| PAR-06 | Persistent venv worker + 16/48-bit `render_file` | PAR-02, D2 | **Criterion corrected 2026-12-02 (see §5.1).** A 48-bit render of an 8-bit capture introduces no additional quantisation: a recipe containing a spatial or cross-channel op yields more than 256 distinct levels per channel in 48-bit output (intermediate values the 8-bit write would discard), while a pure per-channel LUT run is correctly bounded by the source's own distinct-value count. The 8-bit render matches the PIL path within 1 LSB. Falls back cleanly without the venv. |

### 5.1 Correction to the PAR-06 acceptance criterion (2026-12-02)

The original criterion read: *"A 48-bit render from an 8-bit capture has
no 8-bit posterisation in a stretched gradient (count of distinct levels
> 256)."* That test is **impossible as written**, and a worker halted on
it rather than fabricate a passing test.

A per-channel 1-D op is a deterministic point map. A function on a set
of 256 distinct input values has **at most 256 distinct outputs**, at any
bit depth. Writing those outputs at 16 bits per sample gives more *bits
per value* — smoother spacing, headroom for further editing — but not
more *values*. This was checked empirically during implementation: a
strong gamma-plus-levels stretch of a 0–255 gradient produced 210
distinct outputs at 16-bit and 175 at 8-bit, both ≤ the source's 256.

Distinct levels beyond the source's count appear only where the pipeline
**generates** intermediate values — a spatial op (sharpen, grain, defect
repair, descreen) or a cross-channel op (colour matrix, selective
colour, ICC) computing weighted sums across pixels or channels. In an
8-bit write those intermediates are rounded away; in a 48-bit write they
survive. A 3×3 box blur of the same gradient produced 254 distinct
16-bit levels against the source's own step count, which is the
measurable proof that the float path is not quantising.

So the criterion is restated in terms of what the plan actually means
by "no 8-bit posterisation":

- **The float pipeline adds no quantisation of its own.** Composing ops
  in float and writing 16-bit preserves every intermediate value the
  ops produce; stacking them in 8-bit integer steps does not.
- **Proof by distinct-level count requires a value-generating op.** The
  >256 distinct-level check runs on a recipe containing a spatial or
  cross-channel op, where the claim is true and testable.
- **A pure per-channel LUT run is bounded by the source.** This is
  correct behaviour, not a defect, and the test asserts the bound rather
  than pretending it can be exceeded.
- **The 8-bit render still matches the PIL path within 1 LSB**, and the
  capture is still 8-bit — deeper files are honest upconversions
  (`studio/depth.py`, ADR-0006).

This changes a *test*, not the feature. Persistent worker, 16/48-bit
output, the fallback and the honest labels are all unchanged.

### 5.2 Decision P2: scans render the whole per-exposure recipe (2026-12-15, #158)

The first round's plan deferred this as decision P2, but the decision
was never written into the repository. Until #158, a Preview-window
exposure was a dict holding only the six original settings (Smart
Heal, white balance, film look, levels, grain, sharpen), so a scan
applied only those six. The #141 seam kept the other tools out of the
exposure dict, and its toasts said scans did not apply them. The
Adjustments panel and the live preview could already show a curve or
per-channel levels, so the scanned file did not match the preview.

**Decision (closes P2).** A scan renders the exposure's whole recipe,
from every scan path: Test Scan, Scan Selected Exposures (also when it
scans once and splits into exposures), and Scan Jobs.

- An exposure keeps what its six keys cannot hold in an `extra_ops`
  list (`recipe.exposure_extra_ops`): every other op, and per-channel
  levels as a `levels` op carrying only its R/G/B overrides.
  `recipe.exposure_full_recipe` merges the six settings and `extra_ops`
  back into one recipe in canonical order. The panel is rebuilt from
  that recipe, so the tools survive a reselection, a box nudge or
  resize, Load Settings from Capture and the end of a scan.
  `ScanJob`'s deep copy carries `extra_ops` into queued jobs.
- `jobs.apply_exposure_adjustments` is the one scan path. An exposure
  with no `extra_ops` still renders one op at a time, so legacy-only
  output stays byte-identical to the pre-recipe code
  (`tests/test_exposure_golden.py`, untouched). An exposure with
  `extra_ops` renders its whole recipe through `render.render`, so its
  `_adjusted` file equals `render.render_file` of the recipe on the
  capture. The sidecar records the whole recipe.
- Load Settings from Capture brings in every tool the file holds except
  `recipe_edit.NON_TRANSFERABLE_OPS` (retouch strokes; decision D4),
  through `recipe_edit.merge_transferable_ops` (#165).
- Save Settings to Capture keeps from the existing sidecar only the ops
  the Adjustments panel has no tool for (`AdjustmentPanel.has_tool`:
  retouch strokes). The #141 rule kept every op beyond the six, and
  saved per-channel levels, because an exposure could not hold them.
  Now that it does, a tool missing from the window was removed there on
  purpose and stays removed.
- Layouts still store box geometry only, so loading a layout resets
  `extra_ops` along with the other per-exposure settings.

**Why the plan and not an ADR.** This finishes what PAR-03/PAR-04 (#73,
#74) already planned: the panel edits the exposure's recipe and the
scan writes that recipe. It is inside ADR-0011's scope and adds no new
capability, tool or dependency. Tools that land later (in-house
inversion, #88; colour balance, #82; and so on) reach scans through
`extra_ops` with no further scan-path change.

### M1: Tone and colour

| ID | Item | Accept |
|---|---|---|
| PAR-10 | Per-channel levels (fixes the shared LUT) + histogram views (overlay / separate R, G, B / luma) + clipping indicators | R-only levels leave G and B unchanged; clipped-pixel overlay is shown on the proxy |
| PAR-11 | Curves: master + R/G/B, control points, numeric entry | Monotone; identity at default; fuses into the LUT |
| PAR-12 | Auto tone and auto cast removal, with presets | Output is visible levels/curves params; on a synthetic cast image, residual cast < 2 levels |
| PAR-13 | Multiple neutral pipettes (up to 4) + black/white-point pipettes | Least-squares gains neutralise all picked points within tolerance |
| PAR-14 | Densitometer with pinned points, before→after, RGB / % / HSL / LAB / density | Values match hand-computed fixtures |
| PAR-15 | Global colour: tonal-range colour balance, saturation, vibrance | Identity at 0; neutral greys stay neutral at saturation changes |
| PAR-16 | Selective colour: 6 vectors + picked hue, mask preview | Shifting "red" leaves a pure-blue patch unchanged |
| PAR-17 | Colour to grey with per-hue weights | Output neutral; weights move the luminance of the matching hue only |
| PAR-18 | Adaptive contrast (shadow/highlight recovery, local contrast) | Shadow mean rises, highlight clipping does not increase |
| PAR-19 | Faded-colour restoration preset | Restores a synthetically faded fixture toward the reference (ΔE drops) |
| PAR-20 | Expert mode: numeric entry for every control; beginner/expert toggle persisted | Every op param is reachable numerically |

### M2: Negative conversion (in-house)

| ID | Item | Accept |
|---|---|---|
| PAR-30 | Colour-negative inversion op (base, log density, per-channel range, gamma), controlled live | On a synthetic negative made from a known positive, the round-trip error is within tolerance; fuses into the LUT |
| PAR-31 | Film-base pipette on the rebate + per-roll base lock; Calibration's Dmin actually applied | The locked base persists for the roll; manual "comment-only XMP" limitation removed |
| PAR-32 | Exposure and per-channel balance in the density domain | Exposure shifts are uniform in density |
| PAR-33 | Film profile schema v1 (FILM-006): inversion profiles + looks, user-created, import/export | Existing 8 looks migrate unchanged (golden test); a user profile round-trips; honesty note retained |
| PAR-34 | B&W negative and positive/slide modes (FILM-003/004) | B&W output is neutral; slide mode skips inversion |
| PAR-35 | Kodachrome slide preset (blue-cast correction curve), labelled as a look, not measured data | Preset loads; labelled honestly |
| PAR-36 | Compare pane shows the in-house conversion alongside the adapter outputs; the adapters stay as alternative engines | The in-house render appears as a Compare entry and can be selected for export; no adapter regression |

### M3: Restoration and detail

| ID | Item | Accept |
|---|---|---|
| PAR-40 | Dust & scratch v2: size and intensity controls, mask overlay, include/exclude polygons, line scratches | A synthetic scratch is detected; excluded regions show 0 changed pixels |
| PAR-41 | Clone/heal brush stored as recipe strokes | Replaying the recipe reproduces a byte-identical result |
| PAR-42 | Edge-preserving grain/noise reduction (venv) with median fallback | Noise σ drops on flat patches while edge MTF is held within tolerance |
| PAR-43 | Sharpening v2: radius, threshold, luminance-only, presets | Luminance-only mode adds no colour fringes |
| PAR-44 | Descreening for printed originals | Moiré peak energy in the FFT is reduced on a synthetic halftone |

### M4: Geometry and capture workflow

| ID | Item | Accept |
|---|---|---|
| PAR-50 | Rotate / flip / straighten + automatic skew detection; crop | Auto-skew recovers a synthetic 2° tilt within 0.2° |
| PAR-51 | Output size and scaling: target mm/in/px, output dpi, scale %, resampling; picks the scan resolution | Requested print size × dpi gives the exact pixel size |
| PAR-52 | Saved frame layouts per holder/format (35 mm strip, 120 6×6/6×7/6×9, slides) | A layout loads as exposures in mm |
| PAR-53 | Job manager: queue of scan jobs with per-frame recipes; batch-apply a recipe to existing files in the Queue | Batch of N files gives N renders + sidecars; honest stop between items |
| PAR-54 | Guided workflow assistant over the same panels | Steps follow the canonical order; can be skipped at any point |
| PAR-55 | Named batches + scan-and-archive preset (OFR-004) | `<name>_001.tiff…`, folder per batch, one action from scan to archive |
| PAR-56 | Multi-sampling (N aligned identical passes, averaged) | Noise σ drops by about √N on a flat patch (stubbed scanner fixtures) |
| PAR-57 | Scan once, split | One scanner call for K exposures; each crop matches its box |

### M5: Colour management and output

| ID | Item | Accept |
|---|---|---|
| PAR-60 | ICC transforms in the pipeline: working/output conversion, rendering intents, BPC | Round-trip conversion error is within tolerance; the profile embedded matches the converted space |
| PAR-61 | Soft-proof against a user-supplied printer profile, with a gamut warning | Out-of-gamut overlay appears on a saturated fixture |
| PAR-62 | IT8 scanner profiling via ArgyllCMS (after the licence audit) | A profile built from a target scan improves ΔE00 on target patches |
| PAR-63 | Export formats: rendered 16-bit TIFF, PNG, LAB TIFF, PDF / multi-page TIFF (PIL `save_all`), web preset | Each format reads back with the right depth and profile |
| PAR-64 | "Raw archive" mode: untouched capture + recipe + manifest, re-openable in Edit | An archive re-opens and re-renders identically |
| PAR-65 | Print layouts (contact sheet / n-up) via Gtk.PrintOperation | Prints to a PDF file in tests |

### M6: Archive and light table

| ID | Item | Accept |
|---|---|---|
| PAR-70 | Project/roll/frame store (sqlite3), migrations | Schema migration tests; checksum verification on read (ARCH-002) |
| PAR-71 | Light table Library: ratings, labels, filters, recursive folders, side-by-side compare, open-in-Edit | Filter by rating/stock/date over a fixture archive |
| PAR-72 | Metadata editing + embedding (EXIF/XMP: title, date taken, film stock, camera, copyright) | Values read back from the exported file |
| PAR-73 | Duplicate detection (sha256 + perceptual hash) | Re-saved copies are flagged; distinct frames are not |

### Sequencing

```
M0 (PAR-01 → 02 → 03/04 → 05; 06 in parallel after D2)
  → M1 (10, 11, 12, 13 first: the everyday tools)
  → M2 (30–32 first: biggest user-visible gap)
  → M3, M5, M4, M6 largely in parallel
```

Suggested first release after M0 + PAR-10…13 + PAR-30…31: live
preview, curves, auto, neutral points and in-house negative conversion.

## 6. Decisions (resolved at acceptance)

ADR-0011 was accepted, and the owner confirmed the defaults below on
2026-11-30. How each point was settled is recorded in the ADR's "Open
points at acceptance" section. Only the ArgyllCMS sign-off (D5, after
the licence audit in #110) is still open.

- **D1.** Amend the "reuse, don't reimplement colour science" principle
  (ADR-0003/0005) to allow an in-house editing and inversion engine.
  The adapters stay as alternative engines.
- **D2.** Numeric engine: in-process PIL for proxies and 8-bit output,
  plus a persistent filmscan-venv worker for 16/48-bit output and heavy
  filters. Also decide whether that venv is an acceptable *required*
  dependency for a distributed build. Today it is a pre-existing local
  venv with no install story.
- **D3.** Recipe storage: sidecar JSON beside the capture (proposed),
  or the project database only.
- **D4.** Canonical op order, in particular where creative film looks
  sit relative to the new colour ops.
- **D5.** New external tools: ArgyllCMS for IT8. Licence (AGPL/GPL
  parts) and user-local install to be audited in
  `docs/LEGAL_COMPLIANCE.md`.
- **D6.** Naming: descriptive Densilume names, never LaserSoft
  trademarks.
- **D7.** Priority order of M1–M6 if the owner wants a different first
  release than the one suggested above.

## 7. Out of scope or hardware-gated

These stay as recorded in ADR-0006:

- infrared dust removal and 64-bit HDRi (no IR channel);
- true 16/48-bit capture;
- analog exposure control;
- manual focus;
- an ADF.

These conflict with offline-first or need hardware Densilume does not
target:

- the JobMonitor mobile app;
- uploading images to the web;
- building printer profiles with a spectrophotometer.

## 8. Test strategy

- **Pure ops:** unittest per op. Required checks are identity at
  defaults, input untouched (pixels and bytes on disk), the ValueError
  contract, and known-answer tests on synthetic images.
- **Golden renders:** a recipe plus a fixture image hashed to a
  committed digest. This catches accidental order or behaviour changes;
  a deliberate change bumps the op version and the golden digest.
- **Venv paths:** `@skipUnless(available())`, plus a parity test that
  the PIL proxy and the venv final render agree within tolerance at
  8-bit.
- **GUI:** the existing `GTK_AVAILABLE` skip pattern and a stubbed
  scanner. Panel tests drive widgets and assert recipe changes; they
  never check rendered pixels.
