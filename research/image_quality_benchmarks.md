# PickleScan — Image-Quality Benchmarks and QA Methodology

**Owner:** PickleQA  
**Task:** RES-06 (`BLG-007`)  
**Date:** 2026-11-29  
**Status:** Submitted for Big Pickle review / Boss Pickle acknowledgment  

**Scope.** This document defines measurable benchmarks and a test architecture for
professional film-scanning validation. It is research/documentation only; it does
not authorize implementation and does not change `ARCHITECTURE.md`. Crate names
below follow the proposed Rust workspace in `ARCHITECTURE.md` §3
(`pickle-qa`, `pickle-acquire`, `pickle-film`, `pickle-color`, `pickle-restore`,
`pickle-archive`, `pickle-pipeline`, `pickle-types`).

**Claim policy.** Labels follow `research/SOURCES.md`: **Verified**, **Marketing
claim**, **Unverified**, **Contradicted**. Thresholds are explicitly marked
either **Standards-derived (Verified)** or **Project proposal**. A threshold
proposal is not a standard requirement and is not an acceptance criterion until
Boss Pickle approves it. "Marketing claim" is never ground truth. Where a
paywalled ISO text was not available in this session, a public ISO abstract,
ISO preview, or an independent guideline that quotes the standard is cited and
the limitation is stated.

**Reading the threshold labels.**

| Label | Meaning in this document |
|-------|--------------------------|
| **Standards-derived (Verified)** | A published criterion or definition from a cited standard/guideline. It describes the *measurement setup*, not a claim that PickleScan already conforms. |
| **Project proposal** | PickleQA's proposed gate, intentionally provisional; calibrate against a real baseline before hardening. |
| **Project requirement** | A deterministic engineering invariant (e.g. no silent precision loss, no panic on typed hardware errors). |

---

## 1. Metric catalogue

Each metric has: definition, measurement procedure, threshold, required fixture,
and limitations. Section 2 covers fixtures and tiers; Section 3 covers the
automated architecture; Section 4 covers grain-aware restoration and vendor
comparisons.

### 1.1 Scanner acquisition

#### A1. Resolution accuracy and spatial detail

- **Definition.** Two related quantities: (a) *reproduction scale accuracy* —
  measured pixels per unit length of the original divided by the requested
  scale; (b) *spatial frequency response* (SFR/MTF) from a slanted edge, plus
  sharpening/overshoot indicators.
- **Procedure.** Scan a calibrated transmissive scale or ISO-conformant target
  at the requested ppi. Measure a known 10–50 mm interval in at least three
  positions (centre and corners). Compute relative scale error. Separately,
  extract SFR from a slanted edge using a pinned implementation; record SFR
  curves, MTF10/MTF50, and high-/mid-frequency response bands.
- **Threshold.** **Standards-derived (Verified):** FADGI/OpenDICE 2023
  "Photographic Negatives: 35mm to 4x5" four-star reproduction-scale criterion
  is `0.01` (≈1% relative); three-star `0.02`; two-star `0.025`
  (Source S5). ISO 12233:2024 defines resolution and SFR measurement for
  electronic still-picture cameras (Verified — https://www.iso.org/standard/88626.html — accessed 2026-11-29).
  **Project proposal:** report SFR but do not set a universal SFR pass level
  before a device baseline exists; use ±1% scale as the initial hard gate and
  flag >10% SFR regression from the pinned baseline.
- **Fixture.** Calibrated transmissive ruler/grid or target with certified
  dimensions; slanted-edge target compatible with ISO 12233 methodology.
- **Limitations.** Flatbed geometry and focus vary across the platen; film
  shrinkage changes the physical reference; a target with less detail than the
  system cannot measure system resolution (noted in ISO 19264-1 sample, Source
  S1). FADGI criteria are per material category; do not transplant the negative
  criterion to reflective documents without stating the category.

#### A2. Bit-depth preservation

- **Definition.** The acquired sample values retain the device/adapter's
  declared precision: 16-bit mono and 48-bit RGB paths never silently become
  8-bit/24-bit, and a lossless path preserves exact codes.
- **Procedure.** Feed synthetic 16-bit ramps, step ramps, and random code
  patterns through `pickle-acquire` with a mocked SANE backend and through the
  `pickle-types` image constructors. Compare output arrays element-by-element.
  Assert declared pixel format, bytes-per-sample, endianness, and no clipping
  of codes 0 and 65535 in a lossless configuration. Repeat with a real device
  only where the backend declares high-bit-depth support.
- **Threshold.** **Project requirement:** 100% exact sample equality on the
  lossless/mock path; any 8-bit reduction is a hard fail. **Project proposal:**
  real-device path must declare its delivered depth in the capability snapshot
  and must never report a higher depth than it delivers.
- **Fixture.** Generated 16-bit TIFF/raw fixtures with known code values; mock
  SANE backend returning controlled buffers. No hardware required.
- **Limitations.** Some devices perform onboard processing that is not
  lossless; capability detection must be evidence-based (see RES-02). Exact
  equality is not expected after ICC transforms or restoration — those are
  separate metrics.

#### A3. Dynamic range

- **Definition.** Following ISO 15739:2023, DSC dynamic range is the ratio of
  the saturation input level to the minimum input level still captured at
  signal-to-temporal-noise ratio ≥1 (Verified — https://www.iso.org/standard/82233.html — accessed 2026-11-29; ISO preview https://webstore.ansi.org/preview-pages/ISO/preview_ISO+15739-2023.pdf — accessed 2026-11-29).
  For scanning we additionally report usable optical-density range on film.
- **Procedure.** Capture a calibrated transmissive step wedge at fixed settings,
  N≥8 repeats. Linearize via measured OECF, compute per-patch signal and rms
  noise, derive SNR vs input, then report DR in stops/dB and the highest density
  with distinguishable adjacent steps. Use identical illumination and warm-up
  for every repeat.
- **Threshold.** **Standards-derived (Verified):** ISO 19264-1 Level A is
  commonly cited as density 2.3 dynamic range (Metamorfoze 2.0 comparison,
  Source S6); treat as an *orientation*, not a film-scan conformance claim.
  **Project proposal:** initial gate = document DR with SNR curve and require
  usable detail to at least D=2.3 on the reference wedge where the device can
  illuminate it; tighten after V550 baseline.
- **Fixture.** Calibrated transmissive step wedge with certificate/data file;
  repeat captures. Hardware required for real DR; math can be unit-tested with
  synthetic patches.
- **Limitations.** ISO 15739 is written for digital cameras; a scanner has a
  different illumination/capture geometry. Scanner tone curves may be
  nonlinear, density patches may be metamerically different from film dyes,
  and film grain is signal, not sensor noise. Do not quote a single DR number
  without SNR method and settings.

#### A4. Noise (sensor/acquisition, separated from film grain)

- **Definition.** Temporal noise and fixed-pattern noise from ISO 15739:2023
  component analysis; visual noise as a separate output-referred metric
  (Verified — IS&T noise tools, https://www.imaging.org/IST/IST/Standards/Digital_Camera_Noise_Tools.aspx — accessed 2026-11-29).
- **Procedure.** N≥8 repeated scans of a *uniform, grain-free* transmissive
  patch and of a step wedge. After registration (to remove sub-pixel drift),
  compute temporal rms across repeats and fixed-pattern rms across the field;
  report SNR vs signal and visual-noise metric where implemented. Keep a
  separate measurement on a grain-bearing film patch and label it
  "grain+system", never "sensor noise".
- **Threshold.** **Standards-derived (Verified):** FADGI/OpenDICE 2023
  four-star Noise criterion is `1`, three-star `2`, for categories where Noise
  is configured (Source S5). **Project proposal:** for scanner acquisition,
  gate on fixed-pattern/SNR curves relative to the pinned device baseline
  (≤10% degradation triggers investigation) rather than on the FADGI number
  alone.
- **Fixture.** High-uniformity transmissive flat field, step wedge, and a
  grain-bearing reference patch. Hardware required for real values.
- **Limitations.** Dust on the target, lamp warm-up, and slight media movement
  contaminate rms. A single scan cannot separate temporal from fixed-pattern
  noise. FADGI numeric criteria are tool-specific and category-specific.

#### A5. Uniformity / flat field

- **Definition.** Spatial variation of the captured signal over a uniform field,
  reported before and after any flat-field correction.
- **Procedure.** Scan a uniform transmissive field large enough to cover the
  usable area. Sample a grid (e.g. 5×5 regions, excluding the border used for
  alignment), compute per-region mean in L\* or linear signal, report max-min
  and standard deviation; repeat after lamp warm-up and after correction.
- **Threshold.** **Standards-derived (Verified):** FADGI/OpenDICE 2023 four-star
  Uniformity criterion is `0.01`, three-star `0.03`, two-star `0.05` across
  listed categories (Source S5). ISO 19264-1 groups illumination
  non-uniformity under "Geometry" (Verified — https://cdn.standards.iteh.ai/samples/79172/9be3ab0638c649009673e3cdd93b7d42/ISO-19264-1-2021.pdf — accessed 2026-11-29).
  **Project proposal:** require correction to reduce measured variation by
  ≥50% without introducing clipping; final absolute gate set from baseline.
- **Fixture.** Uniform transmissive flat field; calibrated luminance meter if
  available. Hardware required.
- **Limitations.** The numeric FADGI/OpenDICE values are consumed by that
  toolchain with its own units and material definitions; confirm units from the
  target/software documentation before claiming conformance. Lamp ageing and
  warm-up drift change results between sessions.

#### A6. Registration for multi-pass and channel alignment

- **Definition.** Residual geometric error after multi-pass alignment and
  colour-channel misregistration, in pixels at the output resolution.
- **Procedure.** (a) Synthetic: generate pass B from pass A with known
  translation/rotation/scale (including sub-pixel shifts), run alignment, and
  measure residual RMSE against the known transform. (b) Hardware: scan a
  precision grid twice with deliberate repositioning; measure fiducial residual.
  (c) Channel registration: measure per-channel edge displacement on a
  neutral slanted edge.
- **Threshold.** **Standards-derived (Verified):** FADGI/OpenDICE 2023
  Colour Registration four-star criterion is `0.33` px for photographic
  negatives (Source S5). **Project proposal:** multi-pass residual RMSE ≤0.1 px
  on synthetic transforms and ≤0.33 px on physical grid fiducials; report both.
- **Fixture.** Synthetic image pairs with ground-truth transforms; physical
  grid/fiducial target. Synthetic half runs now; physical half needs hardware.
- **Limitations.** Film can warp between passes; the V550 may not support
  repeatable multi-pass transport in the way a dedicated film scanner does.
  Sub-pixel interpolation can mask errors; report the interpolation method.

### 1.2 Film inversion

#### F1. Colour and density accuracy after inversion

- **Definition.** Difference between the inverted digital image and an
  independently established reference rendering of the same exposed frame,
  measured as CIEDE2000 (ΔE00) over corresponding patches plus density error
  on a neutral step scale.
- **Procedure.** Photograph a colour/step target onto the film stock under test,
  develop it, scan the negative, invert with a pinned profile, and compare
  patch means to a reference positive/known target data. Compute ΔE00 per
  ISO/CIE 11664-6:2022 (Verified — https://iso.org/standard/82662.html — accessed 2026-11-29; preview https://cdn.standards.iteh.ai/samples/82662/49c58f6b77784d8ca867dfc2f7cb2161/ISO-CIE-11664-6-2022.pdf — accessed 2026-11-29), reporting mean, median, P90, and max; report ΔD for neutral steps.
- **Threshold.** **Standards-derived (Verified):** FADGI/OpenDICE 2023 reflective
  four-star mean ΔE `2` / P90 `4`, three-star `3.5` / `7` (Source S5); use as a
  *target*, not as proof of conformance for negatives. **Project proposal:** for
  initial film-stock profiles accept mean ΔE00 ≤5 and P90 ≤10, with stretch
  goal ≤4/≤10 once reference negatives are available.
- **Fixture.** Physical reference negative + reference positive/target data,
  exact emulsion/process record. **Not available initially** — see §2.3.
- **Limitations.** Dyes are metameric; a target photographed onto film is not
  identical to a printed IT8 target. Emulsion identity uncertainty (e.g. newer
  consumer stocks) must be recorded per `SOURCES.md` rule 4. Manually restored
  images are not metrically ground truth for colour.

#### F2. Base / orange-mask compensation

- **Definition.** Accuracy with which the inversion removes the film base tint
  and orange masking, measured on unexposed developed rebate/leader regions.
- **Procedure.** Identify a clear, developed rebate ROI per stock. Estimate
  base from measured channel means; invert; measure residual neutral colour
  (ΔE00 from the intended neutral) and residual chroma ΔC\*. Test across
  multiple stocks, processing labs, and ageing states. Assert that the profile
  exposes a confidence flag and declines to compensate when no reliable base
  ROI exists.
- **Threshold.** **Project proposal:** residual mean ΔE00 ≤3 and |ΔC\*| ≤2 on
  clear rebate for supported stocks; "unsupported/low confidence" reported
  instead of a guessed base when ROI quality checks fail.
- **Fixture.** Rebate/leader scans from each supported stock, with process and
  age metadata. Requires physical film; desk-check can validate the math with
  synthetic base offsets.
- **Limitations.** Edge printing, fog, developer variation, and ageing change
  the base. Not all formats expose usable rebate. Colour-negative orange mask
  differs from modern "clear" bases; do not assume identical emulsions.

#### F3. Highlight and shadow detail retention

- **Definition.** Ability to keep distinguishable adjacent density steps at
  both ends of the film's response without clipping or crushing, after
  inversion.
- **Procedure.** Use a calibrated exposure series/step wedge on film. Count
  resolvable adjacent steps in shadows and highlights; compute clipped-pixel
  fraction inside the ROI (codes 0/65535 or equivalent); compare pre/post
  inversion local contrast for each step pair.
- **Threshold.** **Project proposal:** ≤0.1% clipped pixels in the calibrated
  ROI for steps declared as in-range; adjacent in-range steps must remain
  separable by ≥2 ΔL\* (or by a documented just-noticeable step criterion);
  report any step loss rather than hiding it with a tone curve.
- **Fixture.** Calibrated step wedge exposure series per stock. Requires
  physical reference material.
- **Limitations.** Development latitude affects the negative before scanning;
  aggressive tone mapping can "recover" detail that was never recorded. The
  ΔL\* gate is provisional and must be checked against visual review.

### 1.3 Colour management

#### C1. ICC transform conformance and reproducibility

- **Definition.** Per-pixel agreement of PickleScan's ICC transforms with a
  pinned reference CMM, and exact preservation of profile bytes in the
  pipeline record.
- **Procedure.** Through `pickle-color`, transform synthetic patch sets across
  pinned v2/v4 profiles using lcms2 with fixed flags/rendering intents; compare
  against independently generated reference values. Verify profile ID/hash is
  stored in `PipelineDocument` and that processing is deterministic for a
  pinned profile set.
- **Threshold.** **Project proposal:** 16-bit output within ±1 code value of
  reference where transforms agree, or mean ΔE00 ≤1 for in-gamut patches;
  profile blob hash must match byte-for-byte. Fail on any profile substitution.
- **Fixture.** Synthetic patch images; pinned ICC profile blobs and hashes.
  No scanner required.
- **Limitations.** ICC.1:2022 (v4.4.0.0) is the current profile specification
  (Verified — https://color.org/icc_specs2 — accessed 2026-11-29). v2/v4 and
  different rendering intents are not interchangeable; gamut clipping makes
  round-trip equality impossible outside gamut. Rounding behaviour must be
  recorded.

#### C2. IT8 / target-based profiling accuracy (ΔE methodology)

- **Definition.** Colour error of the scanner/profile combination after
  applying a target-derived profile, measured over target patches.
- **Procedure.** Scan a physical IT8/ISO 12641 target with its exact data file.
  Register patches by fiducials, average an inner ROI per patch, convert to
  CIELAB under the target's measurement condition, compute ΔE00 against the
  certificate values, exclude clipped/misregistered patches, and report
  mean / P90 / max plus per-patch residuals. Repeat after profiling to check
  that the profile improves, not merely changes, error.
- **Threshold.** **Standards-derived (Verified):** FADGI/OpenDICE 2023 four-star
  mean ΔE `2` / P90 `4`, three-star `3.5` / `7` for reflective categories
  (Source S5); Metamorfoze Full cites mean ΔE ≤3 / max ≤7 and ISO 19264-1 Level
  A mean ≤4 / max ≤10 (Source S6). **Project proposal:** for transmissive film
  targets initially accept mean ΔE00 ≤4 and P90 ≤10 pending a physical target.
- **Fixture.** Physical transmissive IT8/ISO 12641 target with certified data;
  ISO 12641-2:2019 requires CxF/X-2 data exchange and defines advanced targets
  with >288 patches (Verified — https://www.iso.org/standard/68575.html — accessed 2026-11-29; preview https://webstore.ansi.org/preview-pages/ISO/preview_ISO+12641-2-2019.pdf — accessed 2026-11-29). ISO 12641-1:2016 was technically identical to IT8.7/1 and IT8.7/2 (Verified — https://webstore.ansi.org/preview-pages/ISO/preview_ISO+12641-1-2016.pdf — accessed 2026-11-29); current edition is ISO 12641-1:2025 (https://www.iso.org/standard/84133.html — accessed 2026-11-29).
- **Limitations.** Physical target and certificate are not yet owned. Target
  ageing, data-file mismatch, D50/2° measurement condition (ISO 12641-2
  refers to ISO 13655; Verified in Source S3), and dye metamerism can dominate
  the result. Data-file version must be pinned.

#### C3. Cross-session and cross-device consistency

- **Definition.** Repeatability of colour and geometry after restart,
  recalibration, lamp warm-up, and (eventually) across scanners.
- **Procedure.** Store a golden capture of the same target. Re-scan at defined
  intervals with fixed settings; compute ΔE00 per patch, flat-field drift, and
  registration residual against the golden capture. Do the same after any
  firmware/backend/profile change. If a second scanner arrives, repeat the
  protocol and report per-device results, not a merged average.
- **Threshold.** **Project proposal:** same device/profile mean ΔE00 ≤2 and
  P90 ≤4; across devices mean ΔE00 ≤4, to be renegotiated once devices are
  characterized. Any change in target, profile, or backend starts a new
  baseline.
- **Fixture.** Physical target + stored golden capture and environment record.
  Desk-check can exercise the comparison code with stored golden files.
- **Limitations.** A "golden" capture is only as stable as the target and
  lamp; no cross-device claim is possible with one device.

### 1.4 Restoration

#### R1. Dust/scratch detection precision, recall, and overlap

- **Definition.** Detection quality of the defect mask against ground truth:
  precision, recall, F1, IoU, plus earth-mover's distance (EMD) for long thin
  defects.
- **Procedure.** Inject synthetic dust, dirt, hairs, and scratches with exact
  binary masks into clean scans (seeded RNG). Run each restoration pathway and
  score mask precision/recall/F1/IoU at fixed confidence thresholds; report
  precision–recall curves rather than a single tuned point. Where licensed
  authentic damaged/expert-restored pairs exist, derive approximate masks by
  difference and repeat; report IoU/F1/EMD as in the literature method
  (Verified — Ivanova et al., https://arxiv.org/html/2302.10004 — accessed 2026-11-29).
- **Threshold.** **Project proposal:** for injected defects ≥20 px at 4K,
  recall ≥0.90, precision ≥0.85, F1 ≥0.85, IoU ≥0.75; EMD reported but not
  gated until baseline. For authentic-damage pairs, report values without an
  initial hard gate: published results on real damage are far lower (e.g. IoU
  0.256, F1 0.408 for the best cited segmentation baseline), so a premature
  absolute gate would be misleading.
- **Fixture.** Synthetic damage overlays with masks; optional licensed
  authentic damaged/manually restored pairs. Synthetic path runs now.
- **Limitations.** Binarisation threshold strongly affects IoU/F1; class
  imbalance (few scratches) hides poor rare-class recall — report per class.
  Manual restorations are human ground truth, not physical truth.

#### R2. False positives on genuine detail and intentional grain

- **Definition.** Fraction of clean image content incorrectly masked or
  altered, with explicit accounting for film grain.
- **Procedure.** (a) Grain-only control: clean film scans with no injected
  defects; count mask coverage and largest connected component. (b) Detail
  control: high-frequency natural textures and fine lines; measure mask
  overlap with true edges/texture. (c) Measure noise-power spectrum (NPS) and
  local standard deviation in untouched ROIs before/after restoration.
- **Threshold.** **Project proposal:** ≤0.05% of pixels flagged on defect-free
  grain-only images, no connected component >100 px at 4K, ≤10% change in NPS
  or local σ in untouched ROIs, and zero masking of designated fine-detail
  ROIs above the false-positive area budget.
- **Fixture.** Clean grain-bearing scans, synthetic grain fields with known
  parameters, and detail-rich reference crops. Runs now without scanner if
  fixtures are available.
- **Limitations.** Grain and genuine fine texture overlap defect statistics in
  space and frequency. NPS/Selwyn granularity describe average statistics and
  not the appearance of individual grains (Verified — Stephenson & Saunders,
  http://eprints.bournemouth.ac.uk/10547/1/grain.pdf — accessed 2026-11-29). Human review remains a required sign-off for profile changes.

#### R3. Artefact / inpainting quality metrics

- **Definition.** Fidelity of restored pixels to clean ground truth: PSNR,
  SSIM, LPIPS, plus colour shift outside the mask (ΔE00).
- **Procedure.** Apply restoration to synthetic damaged images with a known
  clean original; compute full-frame PSNR/SSIM/LPIPS (not patch averages),
  ΔE00 outside masks, and report per-damage-class breakdown. Separately score
  licensed authentic damaged/manually restored pairs. Always compare the same
  input through "no restoration" as a control.
- **Threshold.** **Project proposal:** on synthetic injection, PSNR ≥35 dB,
  SSIM ≥0.98, LPIPS ≤0.10, ΔE00 ≤2 outside masks. These are calibration
  targets, not standards: a published study on authentic 4K scans reported
  roughly 39.6 dB / 0.991 / 0.042 for its best pipeline and explicitly notes
  there is no consensus definition of a "good" restoration (Verified —
  https://arxiv.org/html/2302.10004 — accessed 2026-11-29).
- **Fixture.** Clean images + seeded damage overlays; optional licensed
  authentic pairs.
- **Limitations.** PSNR penalizes intentional grain; perceptual metrics are
  trained on natural images and can reward hallucinated detail. Panel review
  must catch colour grading changes and grain smoothing that pixel metrics
  miss. A method that removes grain to raise PSNR must fail R2.

### 1.5 Output and archival

#### O1. Checksum integrity

- **Definition.** Detection of any byte-level change to immutable acquisitions
  and exports using SHA-256.
- **Procedure.** Compute SHA-256 on ingest (FIPS 180-4, Verified —
  https://csrc.nist.gov/pubs/fips/180-4/upd1/final — accessed 2026-11-29),
  persist it with `AcquiredFrame`, recompute on read and on export verification.
  Inject single-bit flips, truncations, and header corruption in fixtures;
  assert detection. Re-hash unchanged files to check false positives.
- **Threshold.** **Project requirement:** 100% detection of injected changes;
  zero false positives on unchanged files; checksum algorithm and digest stored
  with the object.
- **Fixture.** Small fixture files with known digests and mutated copies.
  Runs now; no scanner.
- **Limitations.** A checksum detects corruption, not authenticity or
  malicious replacement unless digests are protected; signing is out of scope
  for RES-06.

#### O2. Metadata and ICC profile embedding

- **Definition.** Presence and exactness of required metadata and profile
  bytes in TIFF/DNG/PNG/JPEG exports.
- **Procedure.** Parse exported files independently of the writer. Check TIFF
  ICC tag 34675 and DNG `AsShotICCProfile` (50831) / `CurrentICCProfile`
  (50833); verify embedded profile bytes equal the pinned profile blob. Check
  FADGI "Embedded Metadata in TIFF Images" recommended fields and PickleScan's
  own capability snapshot/pipeline hash fields.
- **Threshold.** **Project requirement:** profile bytes exact; all declared
  required fields present and parseable. **Project proposal:** warn, not fail,
  on optional metadata that a reader may ignore.
- **Standards basis.** ICC embedding is specified in Annex B / ICC technical
  note (Verified — https://archive.color.org/files/technotes/ICC-Technote-ProfileEmbedding.pdf — accessed 2026-11-29; https://www.color.org/profile_embedding/ — accessed 2026-11-29); FADGI TIFF metadata guideline (https://www.digitizationguidelines.gov/guidelines/digitize-tiff.html — accessed 2026-11-29); DNG spec (https://helpx.adobe.com/content/dam/help/en/photoshop/pdf/dng_spec_1_6_0_0.pdf — accessed 2026-11-29); TIFF ICC tag discussion (https://www.loc.gov/preservation/digital/formats/fdd/fdd000022 — accessed 2026-11-29).
- **Fixture.** Exports produced from synthetic images with pinned profiles.
  Runs now.
- **Limitations.** Baseline TIFF readers need not honour the private ICC tag;
  DNG ICC tags have conditional semantics and may coexist with DNG's own colour
  matrix. Metadata presence is not semantic correctness downstream.

#### O3. Round-trip fidelity

- **Definition.** Equality of pipeline-only round trips and bounded error of
  colour-managed round trips.
- **Procedure.** (a) Synthetic image → pipeline no-op → export 16-bit TIFF →
  reimport → compare pixel arrays. (b) In-gamut patches → ICC A→PCS→B→A with
  pinned profiles → compute ΔE00. (c) Export/import of pipeline document
  (DAG) and re-execution → compare output hashes.
- **Threshold.** **Project requirement:** exact bytes/pixels for (a) and exact
  pipeline re-execution hash for (c). **Project proposal:** mean ΔE00 ≤1 and
  max ≤2 for (b) on declared in-gamut patches.
- **Fixture.** Synthetic 16-bit image, pinned profiles, pinned pipeline
  document. Runs now.
- **Limitations.** Out-of-gamut values cannot round-trip; 8-bit intermediates
  make the guarantee void. ICC transform implementations may legitimately
  differ by rounding.

### 1.6 Performance and memory

#### P1. Throughput / latency

- **Definition.** Wall-clock time for preview acquisition, full-frame
  acquisition, inversion, ICC transform, and restoration on a fixed workload.
- **Procedure.** Pin hardware, CPU governor, OS kernel, compiler/toolchain,
  thread count, and input size (e.g. 4K 16-bit frame; larger 6–8k film frame
  separately). Run ≥7 iterations after warm-up; report median and P95, with
  and without cold caches. Acquisition timing requires a device; processing
  timing does not.
- **Threshold.** **Project proposal:** ≤10% regression against the pinned
  baseline for each stage; cold/warm results reported separately. No absolute
  second-per-frame target until a V550 baseline exists.
- **Fixture.** Synthetic large images; scripted workload. Runs now for
  processing; hardware needed for acquisition stages.
- **Limitations.** Shared CI runners are noisy; use a dedicated runner for
  performance jobs and never gate on a single sample.

#### P2. Memory and resource stability

- **Definition.** Peak RSS, allocator high-water mark, and absence of
  unbounded growth over repeated/batch jobs.
- **Procedure.** Run a 10-frame batch under a memory profiler; sample RSS per
  frame; assert frames are released and that a 100-frame synthetic loop does
  not trend upward. Include 16-bit/48-bit paths and restoration masks.
- **Threshold.** **Project proposal:** peak RSS ≤4× one frame's raw bytes +
  512 MiB for the processing baseline (revisit after profiling); ≤5% RSS
  growth across the last 50 of 100 iterations; no OOM or leak in CI.
- **Fixture.** Synthetic frames and profiler script. Runs now.
- **Limitations.** Allocator caching and OS page cache can mimic growth;
  interpret trends, not single samples. GPU/ONNX runtimes may reserve memory
  outside process RSS.

### 1.7 Linux compatibility and hardware failure handling

#### L1. Linux compatibility

- **Definition.** PickleScan builds, discovers devices, and reports capability
  consistently on pinned Linux environments.
- **Procedure.** CI matrix: Ubuntu 22.04 LTS, 24.04 LTS, and 26.04 LTS (session
  environment) with pinned kernel, `libsane`, SANE backend versions, libusb,
  and compiler. Unit/mock tests run in containers; device discovery and
  enumeration run on the self-hosted USB-attached runner when available.
  Record `scanimage -L`, backend version, and udev permission state.
- **Threshold.** **Project requirement:** build and mock tests green on all
  matrix entries; no panic on absent devices or unsupported options; typed
  errors for every backend status. **Project proposal:** hardware discovery
  demonstrated on at least one Ubuntu LTS plus the session's 26.04.1.
- **Standards basis.** SANE Standard API defines current status codes including
  `SANE_STATUS_UNSUPPORTED`, `DEVICE_BUSY`, `IO_ERROR`, `COVER_OPEN`, `JAMMED`,
  `NO_DOCS`, `NO_MEM`, `ACCESS_DENIED` (Verified — https://sane-project.gitlab.io/standard/api.html — accessed 2026-11-29).
- **Fixture.** CI containers/VMs; mock SANE backend; V550 for HIL.
- **Limitations.** Other distributions and USB permission setups are
  unverified; results are version-specific.

#### L2. Hardware failure and recovery

- **Definition.** Correct handling of device busy, I/O error, cover open,
  jam/no-docs, cancellation, permission denial, and unexpected unplug.
- **Procedure.** Use a mock SANE backend to inject each status at each API
  boundary (`sane_open`, `sane_start`, `sane_read`); assert typed error
  propagation into `pickle-pipeline`, no partial file written as "complete",
  and successful resume of a partial batch from the last committed frame.
  On HIL, repeat safe cases: unplug/replug, cover open, and operator cancel.
- **Threshold.** **Project requirement:** no panic, no silent data loss,
  no overwrite of an immutable `AcquiredFrame`, and exact status category
  retained in logs. **Project proposal:** ≥1 retry with backoff for
  `DEVICE_BUSY`, immediate fail with actionable message for `ACCESS_DENIED`.
- **Fixture.** Mock backend + V550 for real safe cases.
- **Limitations.** Cannot safely inject hardware-level electrical faults;
  backend behaviour may not map cleanly to every SANE status; some devices
  report vendor-specific errors that must be normalized conservatively.

---

## 2. Reference material strategy

### 2.1 Fixture inventory and licensing posture

| Fixture class | Use | Legal / provenance status now | Action |
|---------------|-----|-------------------------------|--------|
| Synthetic ramps, patches, pipelines, defect overlays with masks (A2, C1, O1–O3, P1–P2, R1–R3, L2 mock) | Unit/integration/regression | Own generation; license to be recorded by PickleDocs (recommend CC0 or GPL-compatible for data) | Generate deterministically from seeded scripts; store script hash + RNG seed. |
| FADGI Technical Guidelines 3rd ed. (2023) and OpenDICE criteria | Threshold provenance, target/software methodology | **CC0 1.0 Universal** (Verified — https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf — accessed 2026-11-29) | Safe to quote and mirror; record edition. |
| IT8 / ISO 12641 targets and certified data | C2, C3, F1 support | Physical target not owned; standards themselves are paywalled, public previews used | Purchase/borrow one transmissive and one reflective target; pin certificate/data-file hash. Do not fabricate target values. |
| Physical reference negatives (exposure series on known emulsions) | F1–F3, VAL-001/002/003 | **Not available initially** | Produce in-house when hardware/film budget exists; record stock, ISO, lab, date, storage. Until then, F1–F3 are design-only. |
| Ivanova et al. authentic 4K damaged + expert-restored scans and synthetic damage model | R1/R3 ground truth, grain preservation | Paper is CC BY 4.0; dataset DOI https://doi.org/10.6084/m9.figshare.21803304 (Verified reference, but dataset terms must be confirmed from the record before bundling) | Use for external evaluation first; link, do not bundle until license audit. |
| MVTec AD | Method sanity-check for segmentation/evaluation code | CC BY-NC-SA 4.0, explicitly non-commercial (Verified — https://www.mvtec.com/research-teaching/datasets/mvtec-ad — accessed 2026-11-29) | Research use only; do not distribute inside the GPL-3.0 product. Note it is industrial, not film grain. |
| BSDS500 / BSDS300 | Edge/detail false-positive sanity check | Non-commercial research/educational terms on BSDS300; BSDS500 terms unclear (Unverified — https://www2.eecs.berkeley.edu/Research/Projects/CS/vision/segbench/ — accessed 2026-11-29) | Do not bundle; use only if license audit clears it. |
| Kodak PhotoCD "Lossless True Color" suite | Generic image-processing control set | Commonly described as "released for unrestricted usage" but provenance is informal (Unverified — https://r0k.us/graphics/kodak — accessed 2026-11-29) | Acceptable as a development control; document uncertainty; do not use as colorimetric ground truth (8-bit, PhotoCD-derived). |

**Rule:** every fixture gets a manifest entry with source URL, license text or
license ID, download date, SHA-256, and permitted use (unit / CI / external
evaluation / distribution). Non-commercial or unclear-license sets are never
silently copied into the repository. The license register is owned by
PickleDocs (`docs/licenses/REGISTER.md`); RES-06 only defines what must be
recorded.

### 2.2 Desk-check tier vs hardware-test tier

**Desk-check (runnable now, no scanner):**
- A2 bit-depth, C1 ICC transforms, O1 checksums, O2 metadata parsing, O3
  round-trip, P1/P2 processing performance and memory, L1 mock CI matrix,
  L2 injected statuses.
- R1–R3 using seeded synthetic damage injection and synthetic grain.
- Metric implementation self-tests: ΔE00 against published test vectors, SFR
  math on synthetic edges, registration against known transforms, checksum
  against NIST vectors.
- Pipeline determinism with pinned profiles/models and golden files committed
  to the fixture store.

**Hardware-test tier (requires Epson V550 or another device):**
- A1 real scale/SFR, A3/A4/A5 real DR/noise/uniformity, A6 physical grid
  registration, C2 physical IT8 target, C3 cross-session, F1–F3 physical
  negatives, L1 device discovery, L2 real unplug/cover cases.
- VAL-001/002 vendor comparisons on identical physical material.

**Gate policy:** desk-check tests are mandatory for every PR. Hardware-test
results are mandatory before any claim of "professional quality" or before
profile/model changes are accepted. Missing hardware is reported as
`NOT_RUN (no device)`, never as pass.

---

## 3. Automated test architecture proposal (Rust workspace / CI)

### 3.1 Crate and module layout proposal

- `pickle-qa` owns:
  - `metrics` — pure functions for ΔE00, SNR/rms, SFR, registration residual,
    mask precision/recall/IoU/EMD, PSNR/SSIM/LPIPS wrapper, NPS/grain metrics,
    checksum helpers. No I/O in metric functions.
  - `fixtures` — content-addressed fixture loader, manifest schema, license
    fields, seeded generators for defects/grain/patches.
  - `harness` — test-tier discovery, degraded-mode reporting, report writer
    (JSON + JUnit + Markdown).
  - `hardware_tests` — feature-gated (`hardware-in-loop`) tests behind a
    compile feature and an explicit environment flag.
- Conformance tests are attached to each interface per `ARCHITECTURE.md` §5.6;
  PickleQA owns them, module owners keep implementations free to change behind
  the versioned contract.

### 3.2 CI jobs

| Job | Trigger | Runs | Hardware |
|-----|---------|------|----------|
| `qa-unit` | every PR | metric unit tests, synthetic injection, checksums, ICC parse | none |
| `qa-integration` | every PR | pipeline golden tests, export/import, metadata, performance smoke | none |
| `qa-regression` | nightly + pre-release | golden image metrics vs pinned baselines, seeded defect suite | none (fixtures from LFS/store) |
| `qa-performance` | nightly | P1/P2 on dedicated runner | none for processing; V550 for acquisition stages |
| `qa-hil` | label/manual + nightly on self-hosted runner | A1/A3–A6, C2/C3, F1–F3, L1/L2 device cases | USB-attached V550 or approved device |
| `qa-vendor-compare` | release candidate | VAL-001/002 protocol (§4.2) | same device + physical targets |

Hardware jobs must never be silently skipped: CI marks them `SKIPPED — no
runner` and the integration review sees that status.

### 3.3 Test data versioning and reproducibility

- Large fixtures live in Git LFS or a content-addressed store; the repository
  keeps a small manifest: path, SHA-256, byte size, license ID, source URL,
  acquisition date, and tier.
- Pin in a single `qa-lock` manifest: ICC profile blobs + hashes, IT8 data-file
  hash, ONNX model file hash and version, lcms2 version, OpenCV version, Rust
  toolchain, SANE backend versions, kernel/OS, and RNG seed.
- Golden metric baselines are versioned with the lock manifest. A profile or
  model change requires an explicit new baseline commit with a written reason.
- Reports include manifest hash so any result can be traced to exact inputs.

### 3.4 QA report production and attachment

- Machine report: `qa-report.json` with schema version, environment, tier,
  per-metric value, threshold, threshold label, pass/fail/not-run, fixture
  manifest hash, and limitations text.
- CI report: JUnit XML for gating; Markdown summary for humans (tables of
  metrics, regressions highlighted, `NOT_RUN` entries explicit).
- The Markdown summary is attached to the integration review / PR checklist;
  release candidates also attach signed-off device reports and visual contact
  sheets. A red metric blocks merge unless Boss Pickle records a waiver.
- Reports distinguish `FAIL` (threshold missed), `NOT_RUN` (missing tier), and
  `WAIVED` (explicit approval), so a green CI run cannot hide absent hardware
  evidence.

---

## 4. Restoration methodology and fair vendor comparison

### 4.1 Grain-aware artefact detection (REST-007 support)

1. **Taxonomy.** Distinguish mechanical damage (dust specks, dirt, short/long
   hairs, scratches) from spatially homogeneous grain and from genuine fine
   texture. This follows the categorisation and five-class annotation scheme
   used in the published film-damage study (Verified — https://arxiv.org/html/2302.10004 — accessed 2026-11-29).
   Grain is *not* a defect class.
2. **Ground truth.** Prefer paired clean/damaged synthetic images with exact
   masks; supplement with authentic damaged/expert-restored pairs where
   licensed. Derive authentic masks by difference only as an approximation and
   state the binarisation threshold used.
3. **Confidence policy.** Every mask is a probability map with a pinned
   operating threshold. Threshold is chosen on validation data only; test data
   is evaluated once. This mirrors the train/validation/test discipline of
   public benchmarks (BSDS500 best practice; Unverified for licensing, Verified
   for methodology — https://www2.eecs.berkeley.edu/Research/Projects/CS/vision/grouping/resources — accessed 2026-11-29).
4. **Grain preservation gate.** Restoration is mask-limited: untouched pixels
   must remain bit-identical (or within documented transform rounding). NPS
   and local σ in untouched ROIs must stay within R2 limits. Any pathway that
   globally denoises to improve PSNR is rejected for archival use. Published
   work shows models trained on naïve synthetic damage smooth grain and shift
   colour, and that even expert review is needed to judge realism
   (Verified — https://arxiv.org/html/2302.10004 — accessed 2026-11-29).
5. **IR honesty.** IR-assisted detection is enabled only when RES-02/PickleCore
   provides verified IR capability for that device/film combination. Silver-based
   B&W must decline IR with a recorded reason; AI/traditional pathways remain
   selectable. IR masks are scored with the same R1/R2 metrics, not assumed
   correct because the hardware provides them.
6. **Human sign-off.** Before a model/profile version is accepted, a small
   panel reviews side-by-side crops at 100% and at print magnification for
   grain loss, colour shifts, and hallucinated detail. Panel notes are part of
   the QA report; panel review cannot replace metrics, and metrics cannot
   replace panel review.

### 4.2 Fair comparison with VueScan / SilverFast (VAL-001/002)

**Principle:** compare *observed output under identical conditions*, not
feature lists or marketing statements. Vendor claims are labelled **Marketing
claim** unless independently reproduced here.

Protocol:

1. Same physical negative, same frame, same scanner, same platen position,
   same lamp warm-up, same calibration state, same resolution + bit depth +
   colour mode, same crop, same output format/bit depth/profile embedding, same
   host OS/driver/backend versions. Record all settings and version strings.
2. Run two modes: (a) vendor defaults vs PickleScan defaults; (b) best-effort
   tuned settings for each product with the *same* number of operator attempts
   and a logged tuning log. Never compare vendor defaults to a hand-tuned
   PickleScan pipeline without saying so.
3. Randomize order and blind the evaluator when scoring. Include a no-restoration
   control so each product's restoration effect is isolated.
4. Score the same objective metrics used above: A1/A3–A6 on targets, F1–F3 on
   reference negatives (when available), C2/C3 on IT8 patches, R1–R3 on
   injected/authentic defects, O2/O3 on exports, P1/P2 on the same machine.
5. Report per-metric confidence and limitations. Where a competitor uses
   proprietary processing that cannot be inspected, say so; do not infer
   internal algorithms from output. Do not treat vendor "FADGI compliant" or
   "professional quality" statements as ground truth — FADGI itself states it
   does not review, certify, or endorse commercial products (Verified — https://www.digitizationguidelines.gov/ — accessed 2026-11-29).
6. Publish the report with all settings, raw exports (subject to license), and
   fixture hashes so a third party can reproduce it. A win is stated only for
   the tested device/film/settings combination.

---

## Open questions for Boss Pickle

1. **Threshold authority:** approve, reject, or revise the **Project proposal**
   gates (especially F1 ≤5/≤10 ΔE00, R1 precision/recall/F1, R2 ≤0.05% false
   positives, P2 memory envelope). Which ADR records them?
2. **Conformance target:** should PickleScan aim at FADGI 3-star / ISO 19264-1
   Level B as the declared baseline, with 4-star/Level A as stretch, or avoid
   any conformance claim until a certified target+software program exists?
3. **Budget/fixtures:** authorize purchase of a transmissive IT8/ISO 12641
   target with certificate, a transmissive step wedge/flat field, and a
   calibrated dimensional target; authorize creation of reference negatives on
   named stocks (including the Phoenix profiles marked experimental in
   `implementation_backlog.md` FILM-007).
4. **Hardware access:** confirm when an Epson V550 is attached to a self-hosted
   runner and who may operate it; confirm whether any second scanner is
   available for VAL-004/C3 cross-device work.
5. **Licence audit:** decide whether CC BY-NC-SA and ambiguous-licence datasets
   may be used only externally or not at all; PickleDocs must rule before any
   fixture is bundled.
6. **Panel review:** appoint the human review panel and define sign-off rules
   for grain/colour acceptance (REST-007, FILM-012).
7. **Performance policy:** accept relative regression gates (≤10%) or set
   absolute performance targets after the first V550 baseline.
8. **Vendor comparisons:** approve the blind/two-mode protocol and decide
   whether vendor licenses permit the required export retention.

---

## Environment limitations in this session

- Research-only assignment: no code, no tests, and no repository files other
  than this deliverable were created or modified.
- Host observed: Ubuntu 26.04.1 LTS (codename `resolute`), x86_64 Linux kernel
  `7.0.0-44-generic`; `cargo`, `python3`, `scanimage`, and `sane-find-scanner`
  are present.
- `scanimage -L` returned **"No scanners were identified."** No Epson V550 or
  other scanner was attached, so all hardware-tier benchmarks are `NOT_RUN`
  here. No target, IT8 chart, step wedge, or physical negative was available.
- No Rust workspace build, no image processing, and no metric computation were
  executed in this session; thresholds remain proposals until baselines exist.
- ISO standards are paywalled; public abstracts/previews and CC0 FADGI
  documents were used. FADGI/OpenDICE numeric criteria were read from the
  published criterion configuration file; units and applicability must be
  confirmed against the analysis software before conformance claims.
- ISO web pages returned HTTP 403 to direct fetch in this session; their titles
  and abstracts were confirmed via search results and mirrored previews, with
  access date 2026-11-29.
- No vendor software (VueScan/SilverFast) was installed or exercised; §4.2 is a
  protocol, not a comparison result.

---

## Sources

S1.  
Claim: ISO 19264-1:2021 describes a method for analysing imaging-system quality from a single image of a specified test target, grouping characteristics into tones/noise, colour, details, and geometry.  
Label: Verified  
Source: ISO 19264-1:2021 sample, https://cdn.standards.iteh.ai/samples/79172/9be3ab0638c649009673e3cdd93b7d42/ISO-19264-1-2021.pdf ; official abstract https://www.iso.org/standard/79172.html  
Accessed: 2026-11-29  
Notes: Full standard is paywalled; sample text used. ISO page blocked direct fetch (403); abstract confirmed via indexed result.

S2.  
Claim: ISO 12233:2024 specifies methods for measuring resolution and spatial frequency response of digital cameras.  
Label: Verified  
Source: https://www.iso.org/standard/88626.html (also ISO 12233:2023 at https://www.iso.org/standard/79169.html)  
Accessed: 2026-11-29  
Notes: Title/abstract from indexed ISO page; slanted-edge SFR methodology referenced, not implemented here.

S3.  
Claim: ISO 15739:2023 defines noise, SNR and DSC dynamic range (saturation divided by minimum signal at signal-to-temporal-noise ratio ≥1) and specifies component and visual-noise procedures.  
Label: Verified  
Source: https://www.iso.org/standard/82233.html ; preview https://webstore.ansi.org/preview-pages/ISO/preview_ISO+15739-2023.pdf ; IS&T tools page https://www.imaging.org/IST/IST/Standards/Digital_Camera_Noise_Tools.aspx  
Accessed: 2026-11-29  
Notes: Written for digital still cameras; adapted cautiously to scanners.

S4.  
Claim: ISO/CIE 11664-6:2022 specifies the CIEDE2000 colour-difference formula (ΔE00) for CIELAB inputs.  
Label: Verified  
Source: https://iso.org/standard/82662.html ; sample https://cdn.standards.iteh.ai/samples/82662/49c58f6b77784d8ca867dfc2f7cb2161/ISO-CIE-11664-6-2022.pdf  
Accessed: 2026-11-29  
Notes: Used as the defined ΔE00 method; no implementation verified here.

S5.  
Claim: FADGI 2023 third-edition guidelines map four/three/two star to ISO 19264-1 Levels A/B/C, use L\*a\*b\* values rather than 8-bit counts, and publish per-material numeric criteria; the OpenDICE 2023 criterion file gives four-star values for photographic negatives (reproduction scale 0.01, OECF band 1.5/2.75 depending category, white balance 1.5/2, uniformity 0.01, colour registration 0.33; reflective categories also list mean ΔE 2 and P90 ΔE 4).  
Label: Verified  
Source: https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf ; https://www.digitizationguidelines.gov/guidelines/OpenDICE/Config_materials2023.txt  
Accessed: 2026-11-29  
Notes: Guidelines are CC0 1.0. Criterion file is tool configuration; units/category applicability to be confirmed. FADGI states it does not certify products.

S6.  
Claim: Metamorfoze 2.0 (2025) compares its thresholds with ISO 19264-1 Level A: mean ΔE ≤4 / max ≤10, density 2.3 dynamic range, colour misregistration ≤0.4 px, distortion ≤1.5%.  
Label: Verified  
Source: https://www.metamorfoze.nl/sites/default/files/documents/Preservation%20Imaging%20Guidelines%20English%202.0%2C%20April%202025.pdf ; secondary summary https://photarch.com/method/standards/iso-19264-1  
Accessed: 2026-11-29  
Notes: Orientation only; not a film-negative conformance claim.

S7.  
Claim: ICC.1:2022 (profile version 4.4.0.0) is the current ICC v4 specification; ICC profiles can be embedded in TIFF, JPEG, PNG, DNG and other formats.  
Label: Verified  
Source: https://color.org/icc_specs2 ; https://www.color.org/profile_embedding/ ; https://archive.color.org/files/technotes/ICC-Technote-ProfileEmbedding.pdf  
Accessed: 2026-11-29  
Notes: TIFF ICC tag 34675; DNG `AsShotICCProfile` 50831 / `CurrentICCProfile` 50833.

S8.  
Claim: ISO 12641-1 targets are for input scanner calibration (positive transparency and photographic paper) and ISO 12641-1:2016 was technically identical to IT8.7/1-1993 and IT8.7/2-1993; ISO 12641-2:2019 defines advanced reflective/transmissive targets (>288 patches), D50/2° colorimetry via ISO 13655, and CxF/X-2 data exchange.  
Label: Verified  
Source: https://www.iso.org/standard/84133.html ; https://www.iso.org/standard/68575.html ; previews https://webstore.ansi.org/preview-pages/ISO/preview_ISO+12641-1-2016.pdf and https://webstore.ansi.org/preview-pages/ISO/preview_ISO+12641-2-2019.pdf  
Accessed: 2026-11-29  
Notes: ISO 12641-1:2016 withdrawn, replaced by 2025 edition. Data-file version must be pinned.

S9.  
Claim: SANE Standard API defines typed status codes for device busy, I/O error, cover open, jam, no documents, out of memory, access denied, and unsupported operations.  
Label: Verified  
Source: https://sane-project.gitlab.io/standard/api.html ; intro http://sane-project.org/intro.html  
Accessed: 2026-11-29  
Notes: Used for hardware failure taxonomy; installed `scanimage` version not recorded in this session.

S10.  
Claim: FIPS 180-4 specifies SHA-256 and other hash algorithms for detecting whether messages have changed.  
Label: Verified  
Source: https://csrc.nist.gov/pubs/fips/180-4/upd1/final  
Accessed: 2026-11-29  
Notes: Checksums detect corruption; signing is out of scope.

S11.  
Claim: TIFF is suitable for high-resolution archival still images and supports an InterColorProfile tag (34675); DNG 1.6.0.0 is an extension of TIFF 6.0 with ICC profile tags.  
Label: Verified  
Source: https://www.loc.gov/preservation/digital/formats/fdd/fdd000022 ; https://helpx.adobe.com/content/dam/help/en/photoshop/pdf/dng_spec_1_6_0_0.pdf  
Accessed: 2026-11-29  
Notes: Reader support for private tags is not guaranteed.

S12.  
Claim: A published 2023 study released paired authentic 4K damaged and expert-restored film scans, built a statistical synthetic damage generator, validated it perceptually, and evaluated segmentation with IoU/F1/EMD and restoration with PSNR/SSIM/LPIPS; it reports that naïve synthetic damage causes grain smoothing and colour shifts.  
Label: Verified  
Source: Ivanova, Williamson, Henderson, "Simulating analogue film damage to analyse and improve artefact restoration on high-resolution scans", https://arxiv.org/html/2302.10004 ; datasets via https://doi.org/10.6084/m9.figshare.21803304 and https://doi.org/10.6084/m9.figshare.21815844  
Accessed: 2026-11-29  
Notes: Paper CC BY 4.0; dataset licence to be confirmed from records before bundling. Results are literature, not independently reproduced here.

S13.  
Claim: MVTec AD provides pixel-precise anomaly masks and is licensed CC BY-NC-SA 4.0 (non-commercial).  
Label: Verified  
Source: https://www.mvtec.com/research-teaching/datasets/mvtec-ad  
Accessed: 2026-11-29  
Notes: Industrial defects, not film grain; research/evaluation only.

S14.  
Claim: BSDS300 is offered for non-commercial research/educational use; BSDS500 publishing may not state a clear licence.  
Label: Unverified  
Source: https://www2.eecs.berkeley.edu/Research/Projects/CS/vision/segbench/ ; https://www2.eecs.berkeley.edu/Research/Projects/CS/vision/grouping/resources ; mirror https://github.com/BIDS/BSDS500  
Accessed: 2026-11-29  
Notes: Licence audit required; do not bundle.

S15.  
Claim: The Kodak PhotoCD PCD0992 PNG suite is widely described as released for unrestricted usage but provenance of that permission is informal; images are 8-bit derivatives and unsuitable as colorimetric ground truth.  
Label: Unverified  
Source: https://r0k.us/graphics/kodak  
Accessed: 2026-11-29  
Notes: Development control only.

S16.  
Claim: Selwyn granularity and noise-power spectrum are standard film-grain descriptors, but NPS alone fails to characterise individual grain appearance at high magnification.  
Label: Verified  
Source: Stephenson & Saunders, "Simulating Film Grain using the Noise-Power Spectrum", http://eprints.bournemouth.ac.uk/10547/1/grain.pdf  
Accessed: 2026-11-29  
Notes: Supports the grain-preservation methodology; not an ISO requirement.
