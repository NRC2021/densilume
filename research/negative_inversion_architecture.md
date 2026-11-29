# RES-03 — Negative Inversion Architecture (Color Negatives, B&W Negatives, Positives)

**Owner:** PickleFilm  
**Task:** RES-03 (BLG-004 / FILM-001..012 input)  
**Date:** 2026-11-29  
**Status:** Submitted for Big Pickle review / Boss Pickle acknowledgment  

**Scope:** Research only. No code, no interface specification, no modification of
`ARCHITECTURE.md`, `TASK_BOARD.md`, or other agents' deliverables. This document
recommends an architecture for Phase 3 and identifies decisions reserved to Boss
Pickle. Where PickleColor or PickleRestore are mentioned, only interaction
points are named; their internals are deliberately not defined here.

**Claim-label discipline:** All substantive sourced claims carry the labels
defined in `research/SOURCES.md` (**Verified**, **Marketing claim**,
**Unverified**, **Contradicted**) with source and access date. Design proposals
are marked *Proposal* and are not presented as established behavior. Source
IDs `[S1]..[S13]` resolve in the **Sources** section at the end.

---

## 1. Executive recommendation (Proposal)

Adopt a **profile-driven, density-domain inversion with a constrained cross-talk
matrix and smooth monotone tone curves**, producing an explicit **linear,
scene-referred** intermediate before any display-referred/ICC rendering. Do not
make per-channel "255 − value" inversion the default engine; retain it only as a
diagnostic/fallback for neutral silver B&W and for unmasked stocks with measured
evidence.

```
AcquiredFrame (immutable, high-bit, encoded)
  → decode to linear transmittance-like signal
  → per-channel optical density
  → subtract film base / mask / fog estimate (profile + rebate analysis)
  → inverse per-channel characteristic curve → relative log scene exposure
  → 3×3 cross-talk correction (density/log domain) + regularized offsets
  → scene-referred working RGB / XYZ (float, explicit color space)
  → exposure/contrast/rendering controls (PickleFilm parameters)
  → hand off to PickleColor for ICC/display output
  → apply PickleRestore masks in acquired-frame coordinates
```

This is closest to documented industrial practice (Agfa's patented scanner
pipeline [S5], Kodak's PhotoCD-style film/scanner transform and inverse
characteristic curve [S4]) while remaining implementable with a Rust core and
versioned profiles.

---

## 2. Physics and math of color-negative inversion

### 2.1 Density, transmission, logarithms

For a film sample and scanner channel `c`:

```
T(λ)  = transmitted flux / incident flux
O(λ)  = 1 / T(λ)
D(λ)  = log10 O(λ) = −log10 T(λ)
```

A scanner does not measure monochromatic `T(λ)`; it measures a band integral:

```
s_c = dark_c + k_c ∫ E(λ) · R_c(λ) · T(λ) dλ
```

where `E` is the illuminant and `R_c` the combined filter/sensor response. After
dark/flat-field correction and removal of the scanner's encoding gamma,
`t_c = (s_c − dark_c)/(flat_c − dark_c)` is a transmittance-like quantity and
`D_c = −log10(clamp(t_c, ε, 1))` is a scanner-specific density estimate. Because
`E` and `R_c` differ between devices and lab scanners, a density is only
reproducible when geometry and spectral conditions are specified.

```
Claim: Photographic density is defined as log10(opacity) = −log10(transmittance);
       D-min is base plus fog (base plus stain in color film).
Label: Verified
Source: Eastman Kodak Company, "Basic Photographic Sensitometry Workbook", H-740,
        https://www.kodak.com/content/products-brochures/Film/Basic-Photographic-Sensitometry-Workbook.pdf [S1]
Accessed: 2026-11-29
Notes: Workbook pp. 7, 14. Defines the logarithmic scale and D-min/D-max.
```

```
Claim: A density value is fully defined only by specifying both geometric and
       spectral measurement conditions; scanner RGB integrals are not
       automatically standard densitometer densities.
Label: Verified
Source: ISO, "ISO 5-3:1984 Photography — Density measurements — Part 3: Spectral
        conditions", https://i7.antpedia.com/standard/files/pdfs_ora/20230331/ISO%205-3-1984.pdf [S3];
        ISO 5-2:2009 title/scope, https://www.iso.org/standard/52914.html [S3]
Accessed: 2026-11-29
Notes: ISO 5-3 introduction explicitly requires geometry + spectral conditions;
       ISO site returned 403 on full fetch; title/scope confirmed from catalog.
```

```
Claim: Film scanning functions like microdensitometry: local R/G/B dye amount is
       quantified as transmittance or density; scanner spectral sensitivity may
       resemble Status M, print-paper response, or other sensitivities.
Label: Verified
Source: A. F. Sowinski, L. A. Buitano, S. G. Link, G. L. House (Eastman Kodak),
        "Film Capture for Digitization", IS&T Silver Halide Technology 2000,
        https://imaging.org/common/uploaded%20files/pdfs/Papers/2000/AGX-0-244/3310.pdf [S4]
Accessed: 2026-11-29
Notes: Paper pp. 8–9; motivates device/film-specific calibration.
```

### 2.2 Orange mask, film base and colored couplers

Color negative film has three sensitized layers forming yellow, magenta and cyan
dye images. Ideal dyes would absorb only in their own band; real dyes have
**unwanted absorptions** in adjacent bands. Manufacturers incorporate **colored
couplers** (residual mask dyes) into the layers; after processing these remain in
the D-min region and make an unexposed color negative appear orange. The mask is
a deliberate correction for print reproduction, not an accidental stain and not
simply "the plastic base".

```
Claim: Colored couplers remaining at D-min provide automatic masking that
       compensates unwanted dye absorption when a color negative is printed;
       this is why color negative camera films look orange.
Label: Verified
Source: Eastman Kodak Company, "Basic Sensitometry and Characteristics of Film",
        archived Kodak publication,
        https://125px.com/docs/motionpicture/kodak_guides/US_plugins_acrobat_en_motion_newsletters_filmEss_06_Characteristics_of_Film.pdf [S2]
Accessed: 2026-11-29
Notes: Section "Spectral Dye Density", pp. 58–59 of the PDF. Original Kodak URL
       is no longer live; archived copy used.
```

```
Claim: In a color negative, the three densitometer curves are spaced apart
       because of the orange mask; the mask is incorporated to compensate dye
       characteristics and improve print quality.
Label: Verified
Source: Eastman Kodak Company, "Basic Photographic Sensitometry Workbook", H-740,
        https://www.kodak.com/content/products-brochures/Film/Basic-Photographic-Sensitometry-Workbook.pdf [S1]
Accessed: 2026-11-29
Notes: Workbook p. 14 and answer to question 83, p. 22.
```

In a first-order layer model, densities add:

```
D(λ) ≈ D_base(λ) + Σ_i D_i(λ)           (i = yellow, magenta, cyan dye records)
D_min,c = D_base,c + D_stain,c + D_mask,c
d_c     = D_c − D_min,c                 (mask/base-corrected density)
```

The subtraction vector `D_min,c` is film-, process-, ageing- and
scanner-dependent. The Agfa patent explicitly measures fog/base density on the
unexposed inter-frame area and vertically shifts generic characteristic curves
per batch [S5]. Negative Lab Pro's documented workflow likewise samples the
film border once per stock/roll and warns that including/excluding the border
changes the analysis [S8]; that is documented software behavior, not a physical
law.

```
Claim: Characteristic curves vary by film batch even for the same film type
       (speed fluctuations, ageing, processing); batch compensation can be
       derived from measured fog density on the unexposed film area.
Label: Verified
Source: Frank Deschuytere & Chris Tuijn (Agfa-Gevaert), US6160643A,
        "Color negative scanning and transforming into colors of original",
        https://patents.google.com/patent/US6160643A/en [S5]
Accessed: 2026-11-29
Notes: Patent description, paragraphs on batch variation and fog-density shifting.
```

### 2.3 Characteristic curve and channel cross-talk

For each record, negative density grows with log exposure:

```
D_c ≈ D_min,c + γ_c · log H_c + toe/shoulder terms
log H_c ≈ f_c⁻¹(D_c − D_min,c)
```

Kodak reports negative slopes around 0.45–0.65, with printing paper slope above
1.0 [S1]; the compressed negative latitude is intentional. The inverse curve is
therefore a monotone, S-shaped function, not a constant gain.

Cross-talk arises from at least two mechanisms: (a) imperfect dyes whose
unwanted absorptions are integrated by the scanner's bands; and (b) interlayer
interimage effects deliberately built into the film for optical printing.
Kodak's PhotoCD-style pipeline explicitly removes this cross-talk before mapping
density back to exposure through an inverse characteristic curve [S4]. The Agfa
patent models residual color shifts as additive in `log(L)` space and applies a
3×3 matrix plus offset [S5].

```
Claim: A color negative is not a mathematical negative of the scene; correction
       requires a nonlinear transform, and color shifts are approximated as a
       linear 3×3 transformation in log-luminance space.
Label: Verified
Source: Agfa-Gevaert, US6160643A, https://patents.google.com/patent/US6160643A/en [S5]
Accessed: 2026-11-29
Notes: Patent definitions and "colour shifts ... linear and additive in the
       log(LV)-space"; nonlinear cross-terms allowed if needed.
```

```
Claim: Cross-talk correction must remove both unwanted dye absorption and
       interlayer interimage effects before inverse film-characteristic mapping
       to exposure-representative signals.
Label: Verified
Source: Sowinski et al. (Kodak), "Film Capture for Digitization" [S4],
        https://imaging.org/common/uploaded%20files/pdfs/Papers/2000/AGX-0-244/3310.pdf
Accessed: 2026-11-29
Notes: PhotoCD pipeline description, p. 9 of the paper.
```

### 2.4 Why simple per-channel inversion is insufficient (Verified engineering conclusion)

1. Channel signals are **mixtures** of dye records; subtracting `D_min` per
   channel does not unmix them [S2][S4][S5].
2. The mask is **colored and stock-specific**; a fixed RGB "white balance" cannot
   be identical for Portra, Gold, Fujifilm 200, XP2 Super or unmasked Phoenix
   [S1][S2][S9].
3. The film curve has a **toe, straight line and shoulder**; a linear or single-gamma
   inversion compresses/clips shadows or highlights [S1][S5].
4. Scanner illuminant/filter/sensor response changes the band integrals; a
   profile tied only to a brand name is under-specified [S3][S4][S5].
5. Batch, processing and ageing shift curves; rebate/base analysis is needed for
   reproducibility [S5].
6. High-gain color correction in **linear** space amplifies grain/noise [S4].

```
Claim: Pure per-channel curve inversion is insufficient for professional color
       negative conversion because it leaves cross-talk and stock/base shifts
       uncorrected.
Label: Verified
Source: Combined primary sources [S2], [S4], [S5]; URLs and access dates above.
Accessed: 2026-11-29
Notes: Conclusion drawn directly from the cited descriptions of masking,
       cross-talk removal and batch-dependent characteristic curves.
```

---

## 3. Comparison of inversion architecture options

| Option | Mechanism | Professional-quality potential | Reproducibility | High-bit-depth behavior | Complexity | Recommended role |
|---|---|---|---|---|---|---|
| **A. Per-channel curve inversion** | `D_c → f_c⁻¹(D_c − Dmin_c)` with 1D LUTs | Adequate for neutral B&W and *unmasked* stocks with measured curves; weak for masked color negatives | Good if curves/profile pinned | Good in 16/32-bit; watch monotone/quantization steps | Low | Fallback/diagnostic; B&W silver path |
| **B. Matrix + tone curves** (recommended default) | Base/mask subtraction → inverse curves → regularized 3×3 matrix in log/density space → tone curves | Strong; matches documented industrial pipelines [S4][S5] | Very good; all coefficients versioned | Very good; smooth curves avoid posterization [S5] | Medium | Default color-negative engine |
| **C. Density-based color modeling** | Explicit dye absorption/mask/interimage model, possibly fitted from densitometry or multispectral scans | Highest theoretical accuracy; unresolved metamerism for RGB-only scans | Good if model + measurement protocol pinned | Good; math is density-domain | High–very high | Research/long-term advanced path; reference for validating B |
| **D. Reference-scan 3D LUT** | Fit scanner RGB → scene-referred XYZ/RGB from IT8/step-wedge exposures on the actual film, using the actual scanner | Excellent **for that film/scanner/illuminant/batch combination** | Brittle if any condition changes; must store full conditions | Fine with float LUT + tetrahedral interpolation; LUT size/memory cost | Medium–high | Used for "validated" profiles and lab-grade presets; not a universal stock profile |
| **E. ICC / IT8-assisted** | IT8.7/1 or /2 scanner characterization, ICC PCS Lab/XYZ, DeviceLink/lcms2 for rendering | Strong color management and interoperability, but an ICC profile alone does **not** invert a negative | Excellent if profile versions pinned | lcms2 supports high-bit transforms; wrong pipeline order can destroy scene-referred data | Medium | PickleColor responsibility; PickleFilm hands off a scene-referred buffer |

Tradeoff notes (Proposal):

- Option B is the best quality/complexity point for Phase 3 because its
  coefficients have documented precedent [S5] and it degrades gracefully when no
  reference scan exists.
- Option D should be the **promotion path** from `experimental`/`provisional` to
  `validated`, not the default for every user-supplied profile.
- Option E must be coordinated with PickleColor: ICC transforms connect color
  encodings [S6]; they are not a substitute for mask removal or the inverse film
  curve. Negative Lab Pro's documentation that RAW DNG profiles let it act on
  linear XYZ data and control mask neutralization is documented software
  behavior [S8], not proof that any ICC profile alone performs inversion.
- IT8 target standards are for input-scanner calibration: IT8.7/1 transmission,
  IT8.7/2 reflection [S7]. The Agfa patent itself uses an IT8.7/2 reflective
  target photographed through the film to characterize film+scanner [S5].

```
Claim: ICC.1:2022 defines a profile format for connecting color encodings;
       DeviceLink/PCS transforms are color-space transforms, not film-density
       inversion.
Label: Verified
Source: International Color Consortium, "ICC Specifications" and ICC.1:2022,
        https://www.color.org/icc_specs2 , https://media.color.org/icc1-2022.pdf [S6]
Accessed: 2026-11-29
Notes: ICC page states the specification defines profiles connecting color
       encodings and lists current version 4.4.
```

---

## 4. Concrete pipeline design compatible with PickleScan

### 4.1 Inputs (Proposal)

| Input | Required content | Notes |
|---|---|---|
| `AcquiredFrame` | Immutable acquired bytes, bit depth, pixel format, encoding gamma/transfer, illuminant/color-filter metadata if known, capability snapshot | From `pickle-acquire`; no silent 8-bit reduction (ARCHITECTURE §1, backlog ACQ-006/007) |
| Film profile | Versioned `FilmProfile` per §7; selected by user metadata or explicit choice | Never auto-select from brand resemblance alone |
| Base/rebate analysis | Per-channel D-min/base estimate, sampled region, confidence, exclusion of edge printing/sprocket areas | Feeds `D_min,c`; can be overridden with recorded reason |
| Calibration/reference data (optional) | Flat/clear-beam field, IT8.7/1 or /2 target scan, step wedge, densitometer readings | Required before a profile is marked `validated` |
| Restoration masks (optional) | Non-destructive masks in acquired-frame coordinates from PickleRestore | Applied late; see §4.4 |

### 4.2 Stages and intermediate representation (Proposal)

All stages are pure functions: `(input, typed parameters) → output + diagnostics`.
Internal working precision is **f32 minimum, f64 for curve fitting**; original
bytes are never overwritten.

| Stage | Operation | Representation at output | Key parameters |
|---|---|---|---|
| S0 Decode | Validate encoding; linearize scanner gamma; dark/flat correction | Linear transmittance-like RGB, explicit source color space | `transfer_function`, `flat_field_id`, `clip_epsilon` |
| S1 Base analysis | Robust statistics on rebate/leader/blank region (± profile prior) | `D_min` vector per channel + confidence | `sample_regions`, `percentile`, `outlier_mask`, `profile_prior_weight` |
| S2 Density | `D_c = −log10(clamp(t_c, ε, 1))` | Scanner-channel optical density, float | `epsilon`, `reference_white` |
| S3 Mask/base removal | `d_c = D_c − D_min,c`; optional low-order illumination field only | Mask-corrected density, float | `base_mode`, `illumination_order`, `mask_model` |
| S4 Characteristic inversion | Monotone smooth spline per channel, clamped to measured domain | Relative log scene exposure `e_c` (scene-referred, unbounded except physical domain) | `curve_id`, knots, interpolation, `domain`, `batch_shift` |
| S5 Cross-talk | `ℓ = M · e + b`; optional bounded nonlinear cross-terms for experimental stocks | Scene-referred log exposure → linear working RGB/XYZ (e.g. CIE XYZ or linear Rec.2020; PickleColor to confirm) | 3×3 `M`, offset `b`, regularization, iteration count |
| S6 Render controls | Exposure, contrast, shadow/highlight rolloff, optional print-like tone style | Scene-referred linear working space with applied creative tone parameters | versioned named preset + numeric parameters |
| S7 Detail/grain | Optional grain-aware high-pass/sharpening; defaults conservative | Scene-referred working image, high bit depth | `detail_amount`, grain threshold/PSD basis |
| S8 Handoff/export | To PickleColor for ICC/display transform; to PickleArchive for TIFF/DNG export | Display-referred output **only** at final export; embedded profile + metadata | `output_encoding`, `rendering_intent`, ICC profile IDs |

**Critical representation rule (Proposal):** scene-referred data exists from S5
through S7. Display-referred/ICC processing belongs after inversion; applying an
output ICC transform to the raw negative before mask removal would bake in a
positive-image assumption. This ordering must be confirmed in the
`color`/`film-processing` interface specs by Boss Pickle and PickleColor
(ARCHITECTURE §8; backlog COLOR-001, FILM-001).

### 4.3 Parameter and reproducibility requirements (Proposal)

Every applied inversion is a `ProcessingNode` containing:

- `film_profile_id`, `film_profile_version`, profile content checksum;
- `engine_version` and pinned dependency/library versions;
- scan capability snapshot ID and flat-field/calibration IDs;
- all numeric parameters above, including user overrides;
- source of `D_min` (profile prior vs measured rebate vs manual) and confidence;
- reference to any referenced target scans by checksum;
- restoration mask IDs and their provenance;
- output color space/encoding declaration.

No hidden per-image auto-correction: any auto-estimate is written into the node
as an explicit parameter with confidence and can be reproduced from stored data.
This follows the project rule "no hidden per-image heuristics that break
reproducibility" (`AGENTS/02-picklefilm.md`).

### 4.4 Outputs (Proposal)

1. Rendered image: 16-bit integer or 32-bit float TIFF/DNG where supported,
   embedded ICC profile, explicit color space.
2. Optional scene-referred intermediate for archive/reprocessing.
3. `PipelineDocument` node with full parameter snapshot.
4. Diagnostics sidecar: density histograms, `D_min` estimate + confidence,
   curve domain violations, clipping counts, cross-talk matrix condition number,
   grain metric before/after, profile validation status.

### 4.5 Interaction boundaries (names only; no module definitions)

- **PickleColor:** PickleFilm requests/consumes explicit color-space conversion
  and ICC/IT8 services (S0 transfer-function information, S5 working-space
  definition, S8 display transform). PickleFilm does not implement ICC engines,
  generic white balance, or display tone curves owned by PickleColor. Density
  primitives may be shared if PickleColor exposes them in `spec/`.
- **PickleRestore:** PickleFilm consumes non-destructive masks keyed to the
  immutable acquired frame and applies them after S5/S7, with provenance stored
  in the node. PickleFilm may emit density-domain confidence maps as an input to
  defect detection, but mask generation remains PickleRestore's responsibility.
  IR-assisted pathways must be capability-gated (ARCHITECTURE §7; RES-02/RES-04).

---

## 5. B&W negative processing

### 5.1 Why it differs

Conventional silver-based B&W negatives form a neutral-density image from
metallic silver particles; there are no cyan/magenta/yellow dye records and no
colored coupler mask. D-min is base plus fog, and density still follows
`D = log10(opacity)` with a negative characteristic curve (density rises with
exposure) [S1][S2]. The scanner's three RGB channels should agree after
calibration; residual differences diagnose scanner/light-source problems rather
than scene color.

```
Claim: Microscopic B&W images consist of metallic silver particles in gelatin;
       subjective graininess is quantified as rms density fluctuation
       (granularity), commonly measured at net density 1.0 above base.
Label: Verified
Source: Eastman Kodak Company, "Basic Sensitometry and Characteristics of Film" [S2],
        https://125px.com/docs/motionpicture/kodak_guides/US_plugins_acrobat_en_motion_newsletters_filmEss_06_Characteristics_of_Film.pdf
Accessed: 2026-11-29
Notes: Section "Graininess and Granularity", pp. 54–55.
```

Design consequences (Proposal):

- Use a **single neutral inverse curve** (optionally per-channel only to correct
  measured scanner response) plus a print-like gamma/contrast control; no orange
  mask subtraction vector, no cross-talk matrix by default.
- Estimate base/fog from rebate, but note edge printing and developer fog; keep
  confidence and allow manual override.
- Do not apply color-negative "auto-warm" logic; Negative Lab Pro's B&W guidance
  explicitly says no white balance is needed and recommends a B&W color model
  with a linear+gamma tone starting point [S8] (documented software behavior).
- Developer variation (pyro/staining, toning, intense dilution) may make the
  image non-neutral; treat measured per-channel deviation as a profile option,
  not an assumed property of "B&W".
- **Chromogenic B&W** (e.g. ILFORD XP2 Super) is a different case: it is C-41
  processed with a dye-based negative image [S12]. Route it through the
  color-negative-like path with a neutral rendering target, not the silver-B&W
  path. Epson lists chromogenic monochrome negative film, but not conventional
  silver B&W, as supported by its DIGITAL ICE implementation [S11].

```
Claim: ILFORD XP2 Super is a C41-processed black-and-white film forming a dye-
       based negative image.
Label: Verified
Source: ILFORD PHOTO, "XP2 Super" product data / product brochure,
        https://www.ilfordphoto.com/amfile/file/download/file/1737/product/2259/ ,
        https://www.ilfordphoto.com/wp/wp-content/uploads/2017/05/Ilford-Product-Brochure-LOW-RES-WEB-1.pdf [S12]
Accessed: 2026-11-29
Notes: Manufacturer product page snippet and brochure p. 8; direct PDF fetch of
       the product data sheet returned 403, brochure text verified.
```

```
Claim: Epson's documented DIGITAL ICE original types include color negative,
       color positive/slides (except Kodachrome) and chromogenic monochrome
       negative film; conventional silver B&W is not listed.
Label: Verified
Source: Epson, "DIGITAL ICE Technology Specifications" (Perfection V800/V850
        documentation),
        https://files.support.epson.com/docid/cpd4/cpd41530/source/scanners/source/scanning_software/reference/digital_ice_spex_film.html [S11]
Accessed: 2026-11-29
Notes: Device/documentation-specific; do not generalize to all scanners.
```

### 5.2 Grain preservation in B&W

Silver grain is the image carrier, not sensor noise. Defaults should preserve
high-frequency density fluctuations: no denoise before S4, grain-aware masking
before sharpening, and QA comparison of rms granularity/PSD before and after.
Kodak notes graininess is more obvious in shadows/underexposed areas [S2];
avoid tone curves that crush the toe where grain structure is most visible.

---

## 6. Slide / positive transparency processing

Reversal film is already a positive in density: highly exposed scene areas have
**low** density and dark areas have **high** density. Its characteristic curve is
a mirror of the negative curve; the dye-forming couplers are colorless and there
is no orange printing mask [S1][S2]. Therefore:

- Do **not** subtract a colored mask vector or use a negative inverse curve.
- Use a monotone **decreasing** mapping from scanner density to scene/display
  luminance, with transparency-appropriate geometry/spectral conditions [S3].
- Base D-min and D-max are still measured; base/tint and illuminant must be in
  the profile. Daylight vs tungsten balance and filtration are film-specific
  [S2].
- Positives have less exposure latitude than negatives; aggressive highlight
  shoulder recovery cannot recreate clipped slide information [S1][S5].
- ICE/IR support must be checked per device and per stock; Epson excludes
  Kodachrome in its documented list [S11].

```
Claim: Reversal-film characteristic curves are mirror images of negative curves;
       color reversal films have no orange mask and their couplers are colorless.
Label: Verified
Source: Kodak "Basic Photographic Sensitometry Workbook" [S1] and
        "Basic Sensitometry and Characteristics of Film" [S2] (URLs above)
Accessed: 2026-11-29
```

```
Claim: Color negative film has a wide density range (~0–4 D) and compressed
       scene brightness range compared with slide film.
Label: Verified
Source: Agfa-Gevaert US6160643A [S5], https://patents.google.com/patent/US6160643A/en
Accessed: 2026-11-29
```

---

## 7. Film profile data model (Proposal for FILM-006)

`FilmProfile` should be a versioned, content-addressed document (schema owned via
Boss Pickle/`pickle-types` process; content curated by PickleFilm/PickleArchive).
Minimum fields:

| Group | Fields |
|---|---|
| Identity | `profile_id` (UUID), `schema_version`, `profile_version`, `created/updated`, `manufacturer`, `film_name`, `brand_line`, `format` (135/120/sheet), `process` (C-41/E-6/B&W/ECN-2/C-41 chromogenic), `emulsion_generation` / emulsion code / date-code range, `known_aliases`, `identity_status` (`confirmed`/`unknown`/`contradicted`), `identity_evidence[]` |
| Base / mask | `base_material`, `base_tint`, `antihalation`, `mask_class` (`masked`/`unmasked`/`unknown`), per-channel `D_min` vector + measurement conditions, spectral transmission if available |
| Inversion | `film_family` (`color_negative`/`bw_silver`/`bw_chromogenic`/`reversal`/`unmasked_color_negative`), per-channel monotone curves (knots + interpolation + domain), slope/gamma, `batch_shift_method`, 3×3 `M` and offset `b`, optional cross-term coefficients, highlight/shadow rolloff defaults, rendering intent |
| Calibration conditions | Scanner/adapter model, firmware, illuminant/CRI/spectral data, filters, acquisition mode, flat-field/target IDs, IT8 target type and reference-data checksum, software/library versions |
| Reference scans | List of `{file_checksum, provenance, capture conditions, exposure bracket, processing lab/date, target, license}` |
| Validation | `status` (`experimental`/`provisional`/`validated`/`deprecated`), confidence, test report IDs, metrics, known limitations, reviewer/approver |
| Attribution | Contributor name/contact/ORCID if available, contribution date, license, changelog, supersedes/superseded-by |

### 7.1 Identity rule: branding is not emulsion identity

Profiles must **never** be created or aliased solely because two products share a
brand, a speed, a market name, or a similar datasheet. `identity_status` must be
`unknown` until evidence is recorded.

```
Claim: HARMAN states Phoenix II is a completely new emulsion with very little in
       common with its predecessor, and that the original Phoenix evolved with
       each coating even though the formulation did not change.
Label: Verified
Source: HARMAN Photo, "FAQ's", https://harmanphoto.co.uk/faq [S9]
Accessed: 2026-11-29
Notes: Manufacturer FAQ, Phoenix II and original Phoenix sections.
```

```
Claim: The claim that an identical brand/name implies an identical emulsion
       across generations is false for the documented HARMAN Phoenix family.
Label: Contradicted
Source: HARMAN Photo, "FAQ's", https://harmanphoto.co.uk/faq [S9]
Accessed: 2026-11-29
Notes: See preceding claim; direct manufacturer statement.
```

### 7.2 Kodak / Fujifilm consumer-film identity — mandatory investigation before FILM-008/009

Newer consumer color negatives sold under Kodak and Fujifilm branding are
explicitly in scope for this uncertainty. DPReview reported that Fujifilm's 200
datasheet curves closely matched Kodak Gold 200 and asked Fujifilm directly;
Fujifilm replied that it "works with a pool of valued partners" without
confirming white-label identity [S10]. Community/blog comparisons of Fujifilm
200/400 against Gold 200/UltraMax 400 cite similar datasheets, "Made in USA"
boxes, DX codes and informal blind tests, but also report regional differences
and curves that are similar **but not identical** [S10][S13].

```
Claim: A Fujifilm representative stated that Fujifilm works with a pool of
       partners in production, without confirming that Fujifilm 200 is Kodak
       Gold 200.
Label: Verified
Source: DPReview, "Film Friday: Is the 'new' Fujifilm 200 film just rebranded
        Kodak Gold 200?", https://www.dpreview.com/news/3862442918/is-the-new-fujifilm-200-film-just-rebranded-kodak-gold-200-is-sure-looks-like-it [S10]
Accessed: 2026-11-29
Notes: Verified as a quotation/response, not as emulsion identity.
```

```
Claim: Fujifilm-branded 200/400 consumer negatives are exactly the same
       emulsions as Kodak Gold 200 / UltraMax 400 (and conversely, that newer
       Kodak consumer films marketed in relation to Fujifilm products are exact
       Fujifilm emulsions).
Label: Unverified
Source: Community comparisons and blog reports summarized in [S10] and [S13]
        (e.g. https://www.35mmc.com/11/07/2023/fujifilm-400-made-in-the-usa-vs-kodak-ultramax-400-the-same-or-different/ )
Accessed: 2026-11-29
Notes: Datasheet resemblance, country-of-origin marks, rebate DX codes and
       informal visual comparisons are leads only. Regional products differ;
       do not alias or share inversion profiles across brands.
```

**Required investigation before creating any such profile (Proposal):**

1. Obtain current manufacturer datasheets for the exact market/date-code and
   compare characteristic, spectral-sensitivity and spectral-dye-density curves
   numerically, not by eyeball.
2. Record country of manufacture, DX code, rebate edge markings and lot/date
   code from actual rolls.
3. Run controlled sensitometric reference exposures on both candidate stocks
   with identical illumination, processing and scanning (PickleQA + PickleFilm).
4. Record findings in `identity_evidence[]`; keep `identity_status = unknown` if
   any link is inferential.
5. Create separate profiles. A shared "family preset" may reuse *structure*,
   never a `validated` identity claim.

---

## 8. Modern / unusual emulsions and experimental profiles

```
Claim: HARMAN describes Phoenix 200 as an experimental ISO 200 C-41 color
       negative with high contrast and strong visible grain, with possible
       coating anomalies, no masking dyes and limited antihalation; processed
       negatives often have a magenta/purple tint; HARMAN says it does not have
       an orange mask and recommends scanning as a positive then inverting.
Label: Verified
Source: HARMAN Photo, "HARMAN Phoenix 200 Technical Information" (Nov 2023),
        https://cdn.shopify.com/s/files/1/0660/2299/8229/files/Phoenix-Technical-Data-Sheet.pdf?v=1701708867 [S9];
        https://harmanphoto.co.uk/faq [S9]
Accessed: 2026-11-29
Notes: Manufacturer technical sheet pp. 1, 4–6; FAQ scanning guidance.
```

```
Claim: HARMAN Phoenix 125 is marketed as retaining characteristics of the
       original Phoenix with a new ISO 125 speed, but the manufacturer does not
       state that inversion parameters are interchangeable with Phoenix 200.
Label: Verified
Source: HARMAN Photo, "HARMAN Phoenix 125 35mm" product page and 2026 data sheet,
        https://harmanphoto.co.uk/harman-phoenix-125-35mm ,
        https://harmanphoto.co.uk/amfile/file/download/file/1973/product/2284 [S9]
Accessed: 2026-11-29
Notes: Wording is "retains the same characteristics"; treat as a separate profile.
```

Handling rules (Proposal):

- `mask_class = unmasked` for Phoenix 200/125; default mask-subtraction vector is
  **zero/near-zero with measured base only**. A standard orange-mask profile
  applied to these films will produce strong color casts.
- Expect high contrast, strong grain, halation and occasional coating anomalies;
  do not let auto-analysis interpret halation/coating defects as global color
  balance [S9].
- Each named product/emulsion generation gets its own profile ID. Do not copy
  Phoenix 200 parameters to Phoenix 125, Phoenix II, HARMAN RED or future
  coatings without reference scans.
- Mark such profiles `experimental`: prominent badge in UI/preview; no silent
  batch auto-apply; conservative default curves; reference scans and known
  limitations mandatory; explicit contributor attribution and changelog.
- Promotion criteria: `provisional` after one independently reproduced reference
  set; `validated` only after multi-roll/multi-scanner evidence recorded with
  checksums and QA metrics (FILM-007 acceptance criterion).

```
Claim: Treating community-reported Phoenix scanning settings as equivalent to a
       calibrated inversion profile is not justified without reference scans.
Label: Unverified
Source: HARMAN technical sheet explicitly calls its scanner settings "starting
        points" and "guidance only" [S9]
Accessed: 2026-11-29
Notes: Design caution, not a statement that the settings are wrong.
```

---

## 9. Grain preservation strategy and avoiding over-smoothing (Proposal unless labeled)

1. **Preserve before cleaning:** no denoise, grain reduction or aggressive ICC
   gamut compression before S5. Scanner-side IR/grain options must be recorded
   in the capability snapshot and disabled by default unless verified usable for
   the stock [S11]; Epson also warns that DIGITAL ICE can soften images [S11].
2. **Work in density/log space:** cross-talk matrices applied in linear space
   with large coefficients amplify graininess; Kodak identifies this explicitly
   as a cost of high-accuracy color correction [S4]. Prefer regularized matrices
   in density/log space and bound condition number.
3. **Smooth, monotone curves:** Agfa reports piecewise-linear fits can create
   sharp salients and posterisation, and recommends smooth/behaved curves or
   least-squares spline approximations [S5]. Enforce monotonicity, limited knot
   count, continuous first derivative, and domain clamping with explicit
   diagnostics.
4. **Measure grain in density domain:** use Kodak's rms granularity concept
   (density fluctuation standard deviation at net D≈1.0) plus high-frequency
   PSD/edge-energy comparisons on resolved neutral patches before/after inversion
   [S2]. Pixel-space variance alone is not comparable between negative and
   positive images.
5. **Detail controls are optional and mask-aware:** sharpening/high-pass uses a
   grain-aware mask and conservative default; user can select a "gritty" style,
   but it is a named, versioned preset, never a hidden default.
6. **Bit depth:** keep f32/f64 internally and 16-bit+ on export; avoid 8-bit
   intermediate LUTs. Agfa links 8-bit log transformations and histogram gaps to
   posterisation [S5].
7. **QA reporting:** diagnostics sidecar records granularity ratio, PSD
   retention, clipping counts and any smoothing applied, so PickleQA can block
   regressions (FILM-012).

```
Claim: Linear-space processing with high color-correction matrix coefficients
       increases channel mixing and image noise/graininess.
Label: Verified
Source: Sowinski et al. (Kodak), "Film Capture for Digitization" [S4],
        https://imaging.org/common/uploaded%20files/pdfs/Papers/2000/AGX-0-244/3310.pdf
Accessed: 2026-11-29
Notes: Section "Obstacles to Colorimetric Recording with AgX".
```

```
Claim: Irregular tone curves and low-bit-depth log transforms can cause
       posterisation; smooth spline/least-squares approximations and adequate
       bit depth are preferred.
Label: Verified
Source: Agfa-Gevaert US6160643A [S5], https://patents.google.com/patent/US6160643A/en
Accessed: 2026-11-29
Notes: Patent discussion of tone curves, posterisation and spline fitting.
```

---

## Open questions for Boss Pickle

1. Approve Option B (density-domain base removal + inverse curves + 3×3 matrix)
   as the Phase 3 default, with Option D reserved for validated profiles?
2. Rule on pipeline order: inversion → scene-referred working space →
   PickleColor ICC/rendering → export. Confirm against PickleColor's RES-05 and
   the eventual `color` interface spec (ARCHITECTURE §8; COLOR-001).
3. Who owns `FilmProfile` schema fields in `pickle-types`: Boss Pickle approves,
   PickleFilm proposes, PickleArchive stores? Confirm change-control path.
4. What evidence threshold promotes a profile from `experimental` →
   `provisional` → `validated`, and who supplies IT8/step-wedge reference scans
   and densitometry?
5. How should experimental profiles be surfaced in GTK4 UI and batch exports
   without implying professional-grade accuracy?
6. What is the policy for unresolved Kodak/Fujifilm (and other OEM) emulsion
   identity: separate profiles only, or also a clearly-labeled "family preset"?
7. Is a future spectral/multispectral capture path (Option C) in scope for
   research/innovation backlog, given hardware and cost constraints?
8. How should PickleRestore masks be keyed and versioned when inversion changes
   image geometry/coordinate interpretation? (Interface names only; no module
   definitions here.)
9. Licensing/attribution policy for community-contributed profiles and reference
   scans under GPL-3.0 project constraints.

---

## Validation experiments needed

All experiments are proposals to be specified with PickleQA; they are not
authorization to implement.

1. **Reference sensitometry:** expose IT8.7/1 transmission and/or IT8.7/2
   reflection targets plus a neutral step wedge on each candidate stock at
   multiple brackets; process under recorded lab conditions; scan at native
   16/48-bit with locked exposure and known flat field [S5][S7].
2. **Model comparison:** on the same scans, compare (A) naive per-channel
   inversion, (B) recommended matrix+tone curves, (D) reference-scan LUT, and
   (E) pipeline with/without ICC handoff. Metrics: ΔE00 on color patches,
   neutral-axis error, D-min error, shadow/highlight detail retention, clipping
   counts, reproducibility across sessions.
3. **Batch/process variation:** two or more batches of the same stock, different
   development labs, test fog/base-shift compensation [S5].
4. **Grain metrics:** rms granularity at net D≈1.0 and high-frequency PSD before
   and after inversion, including Phoenix 200/125, HP5 Plus, FP4 Plus, Delta,
   XP2 Super and slide samples; blind visual review for over-smoothing [S2][S4].
5. **Unmasked-film test:** explicit failure demonstration of a masked-film
   profile applied to Phoenix, and success criteria for `mask_class=unmasked`.
6. **B&W pathways:** silver B&W vs chromogenic B&W with ICE on/off where the
   device supports it; verify IR pathway gating [S11].
7. **Slide pathway:** density-to-luminance mapping on daylight and tungsten
   reversal stocks; verify no orange-mask subtraction and no false auto-warm.
8. **Bit-depth stress:** 8-bit vs 16-bit/float processing of low-contrast and
   high-density regions to quantify posterization risk [S5].
9. **Emulsion identity study for Kodak/Fujifilm consumer films:** numeric
   datasheet-curve comparison, DX/rebate/country-of-origin records and controlled
   paired exposures before FILM-008/FILM-009 profiles are created [S10][S13].
10. **Cross-scanner transfer:** Epson V550 plus at least one lab scanner; test
    whether profile parameters transfer or require scanner-specific matrices
    [S4][S5].

---

## Sources

All sources accessed **2026-11-29** unless noted. Claim labels are attached at
the point of use above.

- **[S1]** Eastman Kodak Company, *Basic Photographic Sensitometry Workbook*, H-740. Density definition (`D = log10 O`), D-min/base+fog, orange-mask question/answer, negative/reversal curve comparison, negative slope ~0.45–0.65. https://www.kodak.com/content/products-brochures/Film/Basic-Photographic-Sensitometry-Workbook.pdf
- **[S2]** Eastman Kodak Company, *Basic Sensitometry and Characteristics of Film*. Colored couplers/automatic masking; unwanted dye absorption; colorless couplers in reversal films; graininess vs granularity and rms granularity. Archived Kodak publication: https://125px.com/docs/motionpicture/kodak_guides/US_plugins_acrobat_en_motion_newsletters_filmEss_06_Characteristics_of_Film.pdf (Kodak resource index: https://www.kodak.com/en/motion/page/filmmaker-resources/ )
- **[S3]** ISO, *ISO 5-3:1984 — Photography — Density measurements — Part 3: Spectral conditions* (text PDF: https://i7.antpedia.com/standard/files/pdfs_ora/20230331/ISO%205-3-1984.pdf ) and *ISO 5-2:2009 — Geometric conditions for transmittance density* (catalog: https://www.iso.org/standard/52914.html ; full fetch returned 403).
- **[S4]** A. F. Sowinski, L. A. Buitano, S. G. Link, G. L. House (Eastman Kodak), *Film Capture for Digitization*, International Symposium on Silver Halide Technology, IS&T, 2000. Scanner as microdensitometry, PhotoCD cross-talk removal, inverse characteristic curve, noise amplification in linear color correction. https://imaging.org/common/uploaded%20files/pdfs/Papers/2000/AGX-0-244/3310.pdf
- **[S5]** F. Deschuytere & C. Tuijn (Agfa-Gevaert NV), *US6160643A — Color negative scanning and transforming into colors of original*, published 2000-12-12, expired. LUT/tone-curve construction, log-space 3×3 color matrix, IT8.7/2 reference target, batch/fog compensation, spline fitting and posterisation. https://patents.google.com/patent/US6160643A/en . Cites R. W. G. Hunt, *The Reproduction of Colour*, chapters 12 and 15, as background textbook reference (Wiley publisher page: https://www.wiley.com/en-us/The+Reproduction+of+Colour%2C+6th+Edition-p-9780470024256 ; textbook chapters not independently re-read for this deliverable).
- **[S6]** International Color Consortium, *ICC Specifications* and *Specification ICC.1:2022 (profile version 4.4.0.0)*. ICC profiles connect color encodings; v4 first choice, iccMAX for spectral/modified PCS needs. https://www.color.org/icc_specs2 ; https://media.color.org/icc1-2022.pdf
- **[S7]** ANSI, *IT8.7/1-1993 (R1999) Color Transmission Target for Input Scanner Calibration* (https://webstore.ansi.org/standards/npes/ansiit81993r1999 ) and *IT8.7/2-1993 Color Reflection Target for Input Scanner Calibration* (https://webstore.ansi.org/standards/npes/ansiit81993 ).
- **[S8]** Negative Lab Pro, *Scanning Guide*, *Getting Started* and *B+W Negatives* (documented software behavior, not scientific validation): RAW DNG/linear XYZ mask handling, film-border sampling, color models, B&W workflow, sharpening/grain options. https://negativelabpro.com/guide/scanning ; https://negativelabpro.com/guide/basics ; https://negativelabpro.com/guide/blackwhite
- **[S9]** HARMAN Photo, *HARMAN Phoenix 200 Technical Information* (Nov 2023, 6 pp.), https://cdn.shopify.com/s/files/1/0660/2299/8229/files/Phoenix-Technical-Data-Sheet.pdf?v=1701708867 ; *FAQ's* (Phoenix II new emulsion, coating evolution, experimental status), https://harmanphoto.co.uk/faq ; *HARMAN Phoenix 125 35mm* product page, https://harmanphoto.co.uk/harman-phoenix-125-35mm ; Phoenix 125 2026 data sheet, https://harmanphoto.co.uk/amfile/file/download/file/1973/product/2284
- **[S10]** DPReview, *Film Friday: Is the 'new' Fujifilm 200 film just rebranded Kodak Gold 200?*, 2022-01-14. Reports datasheet-curve similarity and quotes Fujifilm's "pool of valued partners" response without an identity confirmation. https://www.dpreview.com/news/3862442918/is-the-new-fujifilm-200-film-just-rebranded-kodak-gold-200-is-sure-looks-like-it
- **[S11]** Epson, *DIGITAL ICE Technology Specifications* and *Removing Dust and Scratch Marks Using DIGITAL ICE Technology* (V800/V850 documentation). Supported original types and warning that scans may appear softer/distorted. https://files.support.epson.com/docid/cpd4/cpd41530/source/scanners/source/scanning_software/reference/digital_ice_spex_film.html ; https://files.support.epson.com/docid/cpd4/cpd41530/source/scanners/source/scanning_software/tasks/scanning_special_digital_ice.html
- **[S12]** ILFORD PHOTO, *XP2 Super* product information and *Ilford Product Brochure* (p. 8): C41-processed B&W film; dye-based negative image noted in manufacturer product-page snippet. https://www.ilfordphoto.com/amfile/file/download/file/1737/product/2259/ ; https://www.ilfordphoto.com/wp/wp-content/uploads/2017/05/Ilford-Product-Brochure-LOW-RES-WEB-1.pdf
- **[S13]** Community/blog comparison reports (Unverified leads only): 35mmc, *Fujifilm 400 (made in the USA) vs. Kodak UltraMax 400*, https://www.35mmc.com/11/07/2023/fujifilm-400-made-in-the-usa-vs-kodak-ultramax-400-the-same-or-different/ ; Robin Ferand, *Comparing Fuji 400 (Made in USA) to Kodak Ultramax*, https://www.robinferand.com/blog/comparing-fuji-400-made-in-usa-to-kodak-ultramax-are-they-really-the-same . Used solely to justify identity investigation, not to assert emulsion equality.
