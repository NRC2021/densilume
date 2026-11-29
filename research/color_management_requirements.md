# Color Management Requirements (RES-05)

**Owner:** PickleColor  
**Task:** RES-05  
**Date:** 2026-11-29  
**Status:** Submitted for Big Pickle review / Boss Pickle acknowledgment

This document is research and requirements only. It does not authorize implementation, dependency changes, or a final architecture decision. Normative language below is a PickleColor recommendation derived from the labelled claims in §3; Boss Pickle approval is required before Phase 2.

---

## 1. Executive recommendation

PickleColor recommends a **scene-referred, high-precision internal pipeline** with display-referred conversions deferred until final preview/output. The starting pipeline order for Boss Pickle review is:

```text
immutable acquire
  -> linearize / dark-frame and flat-field correction
  -> restoration masks generated from raw or linearized data
  -> PickleFilm inversion
  -> white balance / channel corrections / tone curves / density corrections
     in scene-linear or density domain
  -> ICC transform into the selected working/rendered space
  -> display / output / soft-proof transform
  -> export
```

Critical constraints:

- Never convert to 8-bit before final delivery.
- Never clip scene-referred data for workflow convenience; clip only when encoding a bounded output format.
- Do not apply a positive-transparency IT8 profile directly to color-negative scanner codes.
- Treat the internal working space, inversion/ICC composition, and default rendering intent as decisions requiring validation and Boss Pickle approval.

---

## 2. Claim labels used

Labels follow `pickle-negatives/research/SOURCES.md`:

| Label | Meaning |
|---|---|
| **Verified** | Confirmed from standards, manufacturer/project documentation, observed software behavior, or reproducible testing. |
| **Marketing claim** | Vendor-stated capability without independent confirmation or with ambiguous wording. |
| **Unverified** | Inferred or community-reported; requires testing before design dependence. |
| **Contradicted** | Evidence shows the claim is false or materially limited under the cited conditions. |

---

## 3. Claim register

### C1 — ICC profile classes

Claim: ICC.1:2022 defines ICC profile version 4.4.0.0 and the profile classes `scnr` (input), `mntr` (display), `prtr` (output), `link`, `spac` (color space), `abst` (abstract), and `nmcl` (named color); `spac` profiles may be embedded, while abstract profiles cannot be embedded.  
Label: Verified  
Source: ICC, *ICC.1:2022 — Image technology colour management: Architecture, profile format, and data structure*, https://archive.color.org/specification/ICC.1-2022-05.pdf  
Accessed: 2026-11-29  
Notes: Applies to profile version 4.4.0.0. PickleColor must distinguish input-device profiles from abstract transforms and must not treat an abstract profile as an image-encoding profile.

### C2 — PCS, intents, and image-state ambiguity

Claim: The ICC Profile Connection Space is based on D50 and the CIE 1931 2° standard observer; ICC defines four rendering intents (0 perceptual, 1 media-relative colorimetric, 2 saturation, 3 ICC-absolute colorimetric); ICC v4 PCS colorimetry is picture-referred unless `colorimetricIntentImageStateTag` identifies a scene-referred image state such as `scoe` or `fpce`.  
Label: Verified  
Source: ICC, *ICC.1:2022*, https://archive.color.org/specification/ICC.1-2022-05.pdf  
Accessed: 2026-11-29  
Notes: An ordinary ICC transform must not be assumed to preserve scene-linear radiometry or unbounded scene values.

### C3 — Float versus integer PCS behavior

Claim: ICC v4 DToBx/BToDx tags use `float32Number` and can represent values outside the encoded [0,1] range, while conversion to integer PCS clips per component; AToB tag results are not rounded before use by BToA tags.  
Label: Verified  
Source: ICC, *ICC.1:2022*, https://archive.color.org/specification/ICC.1-2022-05.pdf  
Accessed: 2026-11-29  
Notes: This is the standards basis for retaining float32 internally and deferring clipping to final output encoding.

### C4 — ICC embedding mechanisms

Claim: The ICC embedding technical note defines TIFF tag 34675, JPEG APP2 `ICC_PROFILE` chunks with sequence numbers, and PNG `iCCP` as mechanisms for carrying an embedded ICC profile; the purpose of embedding is to identify the image color space and define conversion into the ICC PCS.  
Label: Verified  
Source: ICC, *Embedding ICC profiles*, https://www.color.org/technotes/ICC-Technote-ProfileEmbedding.pdf  
Accessed: 2026-11-29  
Notes: TIFF profile embedding is per IFD; one profile per IFD.

### C5 — TIFF baseline-reader assumption

Claim: A baseline TIFF reader is required to honor an embedded ICC profile and transform image data accordingly.  
Label: Contradicted  
Source: ICC, *Embedding ICC profiles*, https://www.color.org/technotes/ICC-Technote-ProfileEmbedding.pdf  
Accessed: 2026-11-29  
Notes: The ICC note records that some media-object specifications restrict or do not require conforming readers to support embedded profiles. Embedded profiles are necessary metadata, not a guarantee of reader behavior.

### C6 — PNG color chunk behavior

Claim: PNG 3 supports sample depths from 1 to 16 bits per channel, defines `iCCP` as a compressed embedded ICC profile chunk, defines `sRGB` as carrying an sRGB rendering intent, and specifies color-chunk precedence as `cICP` over `iCCP` over `sRGB` over `cHRM`/`gAMA`.  
Label: Verified  
Source: W3C, *Portable Network Graphics (PNG) Specification, Version 3*, https://www.w3.org/TR/png-3/  
Accessed: 2026-11-29  
Notes: PNG cannot represent more than 16 bits per component; it is therefore an output/preview format for PickleScan, not the internal precision format.

### C7 — Simultaneous PNG `sRGB` and `iCCP`

Claim: PNG files should contain both `sRGB` and `iCCP` chunks as equivalent alternative color declarations.  
Label: Contradicted  
Source: W3C, *PNG 3*, https://www.w3.org/TR/png-3/  
Accessed: 2026-11-29  
Notes: PNG 3 warns against simultaneous use because conflicts and precedence ambiguity can result. PickleColor shall emit one authoritative color declaration.

### C8 — DNG color metadata and scene/output-referred semantics

Claim: DNG 1.7.1.0 requires `ColorMatrix1` for non-monochrome images; `AsShotICCProfile` and `CurrentICCProfile` are intended to work with pre-profile matrices that map linear camera coordinates into an output-referred ICC PCS and may be ignored by readers; `ColorimetricReference` 0 means scene-referred, while 1 and 2 indicate output-referred encodings; `LinearRaw` has photometric interpretation 34892.  
Label: Verified  
Source: Adobe, *Digital Negative (DNG) Specification, Version 1.7.1.0*, https://download.adobe.com/pub/adobe/dng/DNG_Spec_1_7_1_0.pdf  
Accessed: 2026-11-29  
Notes: DNG is useful for preserving raw/scene-linear data plus color metadata, but ICC profile tags in DNG are not a portable guarantee of rendered appearance.

### C9 — ACES as a scene-referred interchange encoding

Claim: SMPTE ST 2065-1:2021 defines ACES as an RGB color encoding for exchange of image data that have not been color-rendered; ACES2065-1 is linear and based on AP0 primaries and the ACES white point.  
Label: Verified  
Source: SMPTE, *ST 2065-1:2021 — Academy Color Encoding Specification (ACES)*, https://pub.smpte.org/doc/st2065-1/20200909-pub/st2065-1-2021.pdf  
Accessed: 2026-11-29  
Notes: ACES2065-1/AP0 is a candidate internal scene-referred working space. Its suitability for film-scanning inversion and scanner gamuts is Unverified pending tests.

### C10 — FADGI color accuracy and white-balance metrics

Claim: FADGI defines color accuracy as ΔE2000 measured against the reference values of the test target, not against the digitized artifact, gives example tiered mean/p90 ΔE00 thresholds of `<5/<10`, `<3.5/<7`, and `<2/<4`, and gives white-balance ΔE(a*b*) thresholds of `<6`, `<4`, and `<2`.  
Label: Verified  
Source: FADGI, *Technical Guidelines for Digitizing Cultural Heritage Materials: Third Edition*, https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf  
Accessed: 2026-11-29  
Notes: These are FADGI example thresholds for the cited edition, not PickleScan product acceptance criteria until Boss Pickle adopts a tier.

### C11 — FADGI bit depth and profiling guidance

Claim: FADGI recommends working in 48-bit RGB or 16-bit grayscale and converting to 8-bit only at the end, recommends targets with at least 100 patches for ICC profiling and session-level ICC profiles, and notes that v2 versus v4 profiles and different CMMs can produce different results.  
Label: Verified  
Source: FADGI, *Technical Guidelines for Digitizing Cultural Heritage Materials: Third Edition*, https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf  
Accessed: 2026-11-29  
Notes: FADGI guidance supports high-bit-depth pipelining and strict profile/CMM version recording.

### C12 — Limits of profiling and film/emulsion specificity

Claim: FADGI states that profiling cannot restore detail lost during capture and that a Kodachrome target/profile cannot correctly profile Ektachrome; profile validity is therefore tied to the measured target, material, and process.  
Label: Verified  
Source: FADGI, *Technical Guidelines for Digitizing Cultural Heritage Materials: Third Edition*, https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf  
Accessed: 2026-11-29  
Notes: This supports per-emulsion, per-batch, and per-session profile discipline; it does not by itself define a color-negative profiling method.

### C13 — IT8 target scope

Claim: ISO 12641-1 defines the layout and colorimetric values of scanner-calibration targets, with one target for positive colour transparency film and one for colour photographic paper; the ISO 12641 series derives from ANSI IT8.7/1 and IT8.7/2.  
Label: Verified  
Source: ISO, *ISO 12641-1:2016 — Graphic technology — Prepress digital data exchange — Colour targets for input scanner calibration — Part 1*, https://www.iso.org/standard/68807.html  
Accessed: 2026-11-29  
Notes: The cited target definitions are for positive transparency and paper originals; they are not color-negative film targets.

### C14 — Argyll IT8 workflow and bit depth

Claim: Argyll `scanin` converts an 8- or 16-bit-per-component TIFF chart image into `.ti3` device values using a chart recognition template and a CIE reference file (often `.q60`), and its documentation states that 16-bit files yield more precise results; `colprof` then creates an ICC profile from the `.ti3` patch values.  
Label: Verified  
Source: Argyll CMS, *scanin documentation*, https://www.argyllcms.com/doc/scanin.html; Argyll CMS, *colprof documentation*, https://www.argyllcms.com/doc/colprof.html  
Accessed: 2026-11-29  
Notes: Patch recognition diagnostics must be inspected before accepting a profile.

### C15 — Argyll profile-quality and PCS tradeoffs

Claim: Argyll documentation states that average errors of 5 or less and maximum errors of 15 or less would normally be expected for profile creation, that `-ua` forces the absolute colorimetric intent for input profiles and avoids clipping above the white point, that `-uc` clips cLUT values above the white point, and that an XYZ PCS cLUT (`-ax`) can improve accuracy for additive devices and avoid Lab clipping but is less robust with sparse or uneven patch sets.  
Label: Verified  
Source: Argyll CMS, *colprof documentation*, https://www.argyllcms.com/doc/colprof.html  
Accessed: 2026-11-29  
Notes: Shaper/matrix profiles are smaller and simpler but cannot support perceptual or saturation intents; cLUT profiles can model nonlinear scanner behavior at the cost of size and validation burden.

### C16 — Density and color-difference standards

Claim: ISO 5-3:2009 specifies spectral conditions and computational procedures for ISO 5 standard densities used in photography and graphic technology, and ISO/CIE 11664-6:2022 specifies the CIEDE2000 colour-difference formula.  
Label: Verified  
Source: ISO, *ISO 5-3:2009*, https://www.iso.org/standard/52915.html; ISO/CIE, *ISO/CIE 11664-6:2022*, https://www.iso.org/standard/82662.html  
Accessed: 2026-11-29  
Notes: PickleColor density readouts and ΔE00 QA reports must record the governing standard and calculation conditions.

### C17 — Little CMS community license

Claim: The Little CMS community C library is distributed under the MIT license, and the Rust `lcms2` wrapper crate version 6.3.0 declares `license = "MIT"`.  
Label: Verified  
Source: Little CMS, *LICENSE*, https://raw.githubusercontent.com/mm2/Little-CMS/master/LICENSE; kornelski, *rust-lcms2 Cargo.toml*, https://raw.githubusercontent.com/kornelski/rust-lcms2/main/Cargo.toml  
Accessed: 2026-11-29  
Notes: License clearance applies to the audited community edition and the pinned crate version only.

### C18 — Little CMS Pro commercial offer

Claim: LittleCMS CMM Pro is a paid subscription product offering private repository access, support, and a commercial license; the vendor also states that the free open-source community edition remains available.  
Label: Verified  
Source: Little CMS, *CMM Pro*, https://www.littlecms.com/color-engine/  
Accessed: 2026-11-29  
Notes: The page also claims Pro is more trustworthy than forks and clones. That comparative reliability claim is marketing unless independently tested.

### C19 — Little CMS Pro reliability claims

Claim: LittleCMS CMM Pro is more reliable and less risky than open-source forks or AI-generated clones.  
Label: Marketing claim  
Source: Little CMS, *CMM Pro*, https://www.littlecms.com/color-engine/  
Accessed: 2026-11-29  
Notes: Vendor assertion without independent comparative test evidence in this research. Do not use it to justify dependency changes.

### C20 — Little CMS soft-proofing and measurement support

Claim: Little CMS provides soft-proofing and gamut-check transform flags, BPC is recommended with relative colorimetric intents, and `cmsCIE2000DeltaE` is available for ΔE2000 calculation.  
Label: Verified  
Source: Little CMS, *LittleCMS2.20 tutorial*, https://raw.githubusercontent.com/mm2/Little-CMS/master/doc/LittleCMS2.20%20tutorial.pdf  
Accessed: 2026-11-29  
Notes: Soft proof shall be non-destructive and performed by creating a proofing transform, not by altering archived image data.

### C21 — Little CMS precision and threading behavior

Claim: Little CMS supports 8-bit, 16-bit, and float formats; warns that storing linear 8-bit data is a bad idea; warns that CLUT-based optimization can posterize linear 16-bit transforms and recommends float or `cmsFLAGS_NOOPTIMIZE`; and documents `cmsFLAGS_NOCACHE` for thread safety.  
Label: Verified  
Source: Little CMS, *LittleCMS2.20 tutorial*, https://raw.githubusercontent.com/mm2/Little-CMS/master/doc/LittleCMS2.20%20tutorial.pdf  
Accessed: 2026-11-29  
Notes: This is the implementation-level basis for float32 internal buffers, no premature 8-bit conversion, explicit optimization flags, and per-thread transform contexts.

### C22 — Rust output-library licenses

Claim: The currently inspected Rust crate manifests declare `image` 0.25.9 as `MIT OR Apache-2.0`, `tiff` 0.11.3 as `MIT`, and `png` 0.18.1 as `MIT OR Apache-2.0`; the FSF lists the Expat/MIT-style license and Apache License 2.0 as GPL-compatible, with Apache-2.0 compatible with GPLv3 but not GPLv2.  
Label: Verified  
Source: image-rs, *image Cargo.toml*, https://raw.githubusercontent.com/image-rs/image/main/Cargo.toml; image-rs, *image-tiff Cargo.toml*, https://raw.githubusercontent.com/image-rs/image-tiff/main/Cargo.toml; image-rs, *image-png Cargo.toml*, https://raw.githubusercontent.com/image-rs/image-png/master/Cargo.toml; FSF, *Various Licenses and Comments about Them*, https://www.gnu.org/licenses/license-list.html  
Accessed: 2026-11-29  
Notes: This is not a transitive-dependency audit. Exact pinned versions, license texts, notices, and all transitive dependencies must be audited before release.

### C23 — Direct positive-target profiling of negatives

Claim: Applying an IT8/Q60 positive-transparency or paper profile directly to orange-masked color-negative scanner codes yields a defensible color transform.  
Label: Unverified  
Source: ISO, *ISO 12641-1:2016*, https://www.iso.org/standard/68807.html; FADGI, *Technical Guidelines for Digitizing Cultural Heritage Materials: Third Edition*, https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf  
Accessed: 2026-11-29  
Notes: The cited standards/guidance define positive-transparency or paper targets and warn against emulsion mismatch. They do not validate direct application to color-negative scanner codes. Requires negative-film-specific testing.

### C24 — Recommended pipeline order

Claim: The defensible starting pipeline is immutable acquisition, linearization and dark/flat-field correction, restoration-mask generation from raw/linearized data, PickleFilm inversion, scene-linear/density-domain color corrections, ICC conversion to the selected working/rendered space, display/output/soft-proof conversion, and export.  
Label: Unverified  
Source: PickleScan RES-05 synthesis derived from ICC, *ICC.1:2022*, https://archive.color.org/specification/ICC.1-2022-05.pdf; FADGI, *Technical Guidelines*, https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf; Argyll CMS, *colprof documentation*, https://www.argyllcms.com/doc/colprof.html; Little CMS, *LittleCMS2.20 tutorial*, https://raw.githubusercontent.com/mm2/Little-CMS/master/doc/LittleCMS2.20%20tutorial.pdf  
Accessed: 2026-11-29  
Notes: Engineering recommendation only. The exact composition of inversion, film-specific transforms, and ICC conversion is unresolved and requires Boss Pickle approval.

---

## 4. ICC support requirements

### 4.1 Profile classes and versions

PickleColor shall:

1. Read and apply ICC profiles conforming to ICC v2, v4, and v4.4, with explicit behavior recorded for each profile version and CMM version.
2. Treat `scnr` as the normal profile class for scanner/input-device profiles and `mntr`/`prtr` as display/output profiles.
3. Support `spac` profiles as color-space definitions where applicable.
4. Support `link` profiles only as explicitly versioned pipeline nodes; they bypass normal source/destination profile semantics.
5. Reject or quarantine `abst` profiles as image-encoding profiles; they may describe transforms but are not image color spaces.
6. Handle `nmcl` profiles conservatively; named-color data must not be silently converted as RGB.

Basis: C1, C2.

### 4.2 Working spaces

PickleColor shall:

1. Use a float32 scene-referred internal working representation.
2. Treat ACES2065-1/AP0 as a candidate internal interchange space, not an approved default.
3. Keep display-referred and output-referred encodings out of the restoration, inversion, white-balance, curve, and density stages.
4. Tag every image buffer with explicit pixel format, color space, and numeric domain; implicit conversions are forbidden.
5. Record the working-space definition, matrix/CLUT coefficients, and version in the pipeline document.

Basis: C2, C9, C21, C24.

### 4.3 Rendering intents

PickleColor shall:

1. Support all four ICC intents: perceptual, media-relative colorimetric, saturation, and ICC-absolute colorimetric.
2. Use **media-relative colorimetric with black-point compensation** as the default output transform unless Boss Pickle approves another default.
3. Use perceptual transforms for controlled out-of-gamut rendering, with before/after comparison available.
4. Use absolute colorimetric transforms for proofing and side-by-side comparison, not as the normal archival export transform.
5. Make saturation intent available but not default for film scanning.
6. Record the selected intent, BPC state, profile hashes, and CMM version in every export.

Basis: C2, C10, C20.

### 4.4 Soft-proofing

PickleColor shall:

1. Implement soft proofing as a non-destructive transform using an output profile plus optional simulation profile.
2. Provide gamut-check overlay driven by the CMM, with no changes to archived pixels.
3. Allow proofing against monitor, printer, and selected film/output profiles.
4. Display the proofing intent, source/destination profiles, and gamut-check state in the UI metadata panel.
5. Test proof results against independent CMM behavior; identical profile bytes do not guarantee identical rendering across CMM versions.

Basis: C2, C10, C20.

### 4.5 16/48-bit interaction

PickleColor shall:

1. Preserve 16 bits per channel from acquisition through inversion and correction; 48-bit RGB is the minimum external high-bit-depth interchange path.
2. Use float32 internally for any operation that can exceed the encoded range, including inversion, channel gains, curves, and ICC transforms.
3. Quantize to 8-bit only for final JPEG, preview PNG, or explicitly requested display outputs.
4. Disable or bypass CMM CLUT optimizations known to posterize linear 16-bit data unless validation shows no visible or measurable loss.
5. Use thread-safe transform contexts for parallel pipeline execution.

Basis: C3, C11, C21.

---

## 5. IT8 and custom scanner profiling requirements

PickleColor shall:

1. Support IT8.7/1 transmissive and IT8.7/2 reflective targets under ISO 12641-1, using the reference file that matches the physical target serial/batch.
2. Acquire target scans at 48-bit RGB with no tone curve, sharpening, white balance, or color edits applied before profile measurement.
3. Use the same scanner settings, lamp warm-up state, resolution, focus, and holder for target and production scans within a session.
4. Inspect chart-recognition diagnostics before accepting a profile; failed recognition invalidates the profile.
5. Record Argyll-style profile diagnostics: mean and maximum patch error, target ID, `.ti3` hash, profile hash, CMM, and generation parameters.
6. Use Argyll's documented `avg <= 5`, `max <= 15` guidance as an initial profile sanity gate, while adopting stricter FADGI metrics only if Boss Pickle selects a FADGI tier.
7. Prefer absolute-intent input profile generation or equivalent handling that avoids clipping above chart white; document any use of clipping options.
8. Evaluate Lab cLUT, XYZ cLUT, and shaper/matrix profile variants per scanner/film/session combination; record the chosen algorithm and rationale.
9. Store session-level profiles and re-profile when control patches drift beyond the approved threshold.
10. Not apply a positive-target profile directly to color-negative scanner codes. Negative film requires inversion first and a separate film/scanner transform validated as a whole system.
11. Version profiles by target serial/batch, target type, scanner ID, firmware, lamp hours if available, operating system, profiling software version, and QC report hash.

Basis: C10, C11, C12, C13, C14, C15, C23.

---

## 6. Pipeline order, clipping, and precision tradeoffs

### 6.1 Required order

The order in §1 is recommended. Stage responsibilities:

| Stage | Requirement | Rationale |
|---|---|---|
| Immutable acquire | Store original bytes, checksum, device/capability snapshot, timestamp, and bit depth. Never overwrite. | Preserves evidence and enables reproducibility. |
| Linearize / dark / flat-field | Convert scanner codes toward linear light in float32; apply dark-frame and flat-field corrections before creative color work. | Avoids baking in device response and illumination nonuniformity. |
| Restoration masks | Generate masks from raw or linearized data; store as non-destructive versioned masks. PickleRestore owns algorithms; PickleColor owns the interface. | Dust/scratch detection should not be confused with color correction. |
| PickleFilm inversion | Convert negative film to scene-linear data using film/emulsion-specific models. | Positive-target profiles do not describe orange-masked negative scanner codes. |
| Color corrections | White balance, channel corrections, tone curves, and density corrections operate in scene-linear or density domain. | Keeps corrections physically meaningful and avoids early gamut clipping. |
| ICC transform | Convert from the characterized scan/film space into the selected working or output-referred space. | Makes colorimetry explicit; must not be assumed scene-referred. |
| Display/output/soft-proof transform | Apply final display, print, or proof profile and selected rendering intent. | Final bounded encoding belongs at the end. |
| Export | Quantize and encode to TIFF/DNG/PNG/JPEG with required metadata. | Format-specific limits are applied only once. |

Basis: C2, C3, C21, C24.

### 6.2 Clipping and precision rules

| Tradeoff | Required behavior |
|---|---|
| Highlight/scene values above chart white | Retain in float32; avoid clipping during input profiling and corrections. |
| Integer PCS conversion | Treat as a clipping boundary; avoid as an internal working representation. |
| Relative colorimetric with BPC | Default for normal output; document gamut compression behavior. |
| Perceptual intent | Optional creative/gamut-mapping transform with explicit approval and comparison. |
| 8-bit linear storage | Prohibited as an intermediate representation. |
| CLUT optimization | Disable or validate per transform; use float32 or `cmsFLAGS_NOOPTIMIZE` where posterization is observed. |
| Lossy JPEG | Final delivery only; never an archival master. |

Basis: C3, C15, C20, C21.

---

## 7. High-bit-depth, white balance, channels, histograms, curves, and density

### 7.1 High-bit-depth requirements

PickleColor shall:

1. Require 16-bit-per-channel input where the hardware and SANE path provide it.
2. Use float32 as the internal computation format for inversion, color correction, ICC transforms, and density calculations.
3. Keep grayscale workflows at 16 bits per sample until final output.
4. Export 16-bit TIFF archival masters where technically supported.
5. Restrict PNG output to at most 16 bits per channel, consistent with PNG 3.
6. Treat 8-bit conversion as a final, explicit, recorded operation.

### 7.2 White balance and channel corrections

PickleColor shall:

1. Estimate white balance from neutral patches or a documented scanner/film reference, not from an arbitrary auto-white-balance heuristic.
2. Apply white-balance and per-channel gains in scene-linear space before ICC output conversion.
3. Expose channel-specific correction controls with recorded parameters and versioned presets.
4. Report residual white-balance error using ΔE(a*b*) and compare against the adopted FADGI tier.
5. Prevent per-channel gain changes from silently clipping other channels; display clipped-channel counts.

### 7.3 Histograms

PickleColor shall:

1. Compute histograms from the float/scene-linear working data, not only from the 8-bit display preview.
2. Provide separate views for raw scanner codes, scene-linear data, density, and final output-referred data.
3. Show over-range and under-range pixel counts explicitly.
4. Use binning appropriate to 16-bit/float data; an 8-bin or 256-bin-only histogram is insufficient for professional QA.

### 7.4 Tone curves

PickleColor shall:

1. Apply curves in scene-linear or density domain unless a specifically approved output-referred creative curve is selected.
2. Store control points, interpolation method, numeric domain, and curve version in the pipeline document.
3. Provide non-destructive before/after previews.
4. Prevent curve edits from permanently discarding out-of-range data.

### 7.5 Density

PickleColor shall:

1. Provide density readouts tied to a documented spectral condition and calculation method under ISO 5-3.
2. Store the measurement condition with any density-based correction or QA report.
3. Use density values for film response analysis and step-table validation, not as an unqualified substitute for colorimetric ICC measurement.
4. Compute ΔE00 QA reports according to ISO/CIE 11664-6:2022 and record the lab/viewing conditions.

Basis for §7: C3, C6, C10, C11, C16, C20, C21.

---

## 8. Cross-session consistency

PickleColor shall:

1. Create or validate a scanner/input profile at the start of each scanning session.
2. Run a control target or control patches at session start and end.
3. Lock scanner settings for a session; any change to resolution, lamp state, holder, focus, or software version invalidates the prior profile claim.
4. Compare control-patch ΔE00 and white-balance ΔE(a*b*) against the adopted threshold; trigger re-profile or investigation when exceeded.
5. Pin profile bytes, profile version, CMM version, and ICC intent in every pipeline document.
6. Store session metadata with checksums so a frame can be reprocessed with the exact profile used at capture.
7. Reprocess the same reference frames across sessions and require visually and metrically equivalent results before approving a workflow change.

Basis: C10, C11, C12, C14, C15.

---

## 9. Output metadata requirements

### 9.1 TIFF

PickleColor shall:

1. Embed the ICC profile in TIFF tag 34675 as `UNDEFINED`, one profile per IFD.
2. Preserve the original acquisition IFD and processing metadata where the chosen TIFF writer supports it.
3. Record scanner ID, capture timestamp, bit depth, resolution, profile hash, pipeline-document hash, and software versions.
4. Not assume baseline TIFF readers honor embedded profiles.
5. Prefer 16-bit samples for archival masters.

### 9.2 DNG

PickleColor shall:

1. Include `ColorMatrix1` for non-monochrome DNG output.
2. Use `AsShotICCProfile`/`CurrentICCProfile` only with the required pre-profile matrices and documented `ColorimetricReference` semantics.
3. Prefer scene-referred `ColorimetricReference = 0` for raw/scene-linear exports.
4. Use `LinearRaw` photometric interpretation 34892 where the data remain linear camera/scanner values.
5. Warn when a DNG consumer may ignore ICC color tags; DNG export is not a guaranteed appearance match.

### 9.3 PNG

PickleColor shall:

1. Use `iCCP` with a profile name, null separator, compression method 0, and zlib-compressed profile.
2. Use the `sRGB` chunk only when the data are truly sRGB-encoded and record its rendering intent.
3. Avoid simultaneous `sRGB` and `iCCP` chunks.
4. Respect `cICP` precedence and avoid conflicting color chunks.
5. Limit PNG to 16-bit-per-channel output.

### 9.4 JPEG

PickleColor shall:

1. Embed ICC profiles using APP2 `ICC_PROFILE` chunks with correct sequence numbering.
2. Use JPEG only as a final 8-bit delivery format.
3. Record quality, subsampling, ICC profile hash, and pipeline-document hash.
4. Never treat JPEG as an archival master.

Basis for §9: C4, C5, C6, C7, C8.

---

## 10. Library and license audit

PickleColor shall:

1. Use the Little CMS community edition under the audited MIT license as the baseline CMM.
2. Use the Rust `lcms2` wrapper only at an audited pinned version; the inspected 6.3.0 manifest is MIT.
3. Not use LittleCMS CMM Pro, private-repository code, or any license-gated feature without Boss Pickle approval and a new audit.
4. Treat vendor reliability comparisons as marketing claims, not evidence.
5. Audit exact pinned versions and transitive dependencies for `lcms2`, `image`, `image-tiff`, and `image-png`, including license texts and attribution requirements.
6. Maintain an SBOM and machine-readable license policy check before release.
7. Preserve the architecture constraint that all core color features are free and not quality-gated.
8. Require Boss Pickle approval for any alternative CMM or dependency.

Basis: C17, C18, C19, C22.

---

## Open questions for Boss Pickle

1. Approve or reject the internal scene-referred wide-gamut working-space policy; if approved, choose ACES2065-1/AP0 versus a custom scanner/film space.
2. Approve the pipeline order in §1, especially restoration-mask generation before inversion and the location of the ICC transform relative to PickleFilm inversion.
3. Approve relative colorimetric with BPC as the default output intent and define when perceptual or absolute intent may be used.
4. Approve target procurement: IT8.7/1 transmissive, IT8.7/2 reflective, ISO 12641-2 advanced targets, and whether multiple film/emulsion-specific targets are in scope.
5. Choose the FADGI-like acceptance tier and whether formal FADGI conformance is a project goal.
6. Decide how to handle color negatives: direct film-specific transform after inversion, or a custom characterization workflow not based on IT8 positive targets.
7. Approve float32 as the internal computation format and 16-bit TIFF as the archival master format.
8. Approve DNG export semantics despite the specification warning that readers may ignore ICC color tags.
9. Approve the library policy: community MIT/Little CMS only, no Pro code, and a release-blocking transitive license audit.
10. Define who owns final color sign-off when metric results and visual judgment disagree.

---

## Validation tests

1. **ICC class/intent test:** Synthetic patches through v2, v4, and v4.4 `scnr`, `mntr`, `prtr`, `spac`, `link`, and `abst` profiles; verify accepted/rejected paths and all four intents.
2. **Float/clipping test:** Feed values above nominal white through inversion, corrections, and ICC transforms; verify no clamp occurs before final encoding.
3. **Precision test:** Compare float32, 16-bit integer, and 8-bit paths on low-contrast ramps; verify no banding or premature 8-bit linear storage.
4. **CLUT optimization test:** Repeat linear 16-bit transforms with optimization enabled and `cmsFLAGS_NOOPTIMIZE`; inspect for posterization.
5. **Soft-proof test:** Proof a wide-gamut source through monitor and printer profiles; verify gamut overlay and that source pixels remain unchanged.
6. **IT8 recognition test:** Scan the same target three times at 48-bit; inspect recognition diagnostics and reject profiles with failed patch identification.
7. **Profile-quality test:** Generate cLUT and shaper/matrix variants; record mean/maximum patch error and ΔE00 against reference values.
8. **Session consistency test:** Scan control patches at session start and end; verify white-balance ΔE(a*b*) and ΔE00 stay within the adopted tier.
9. **Negative-film test:** Demonstrate that a positive IT8 profile is not applied directly to color-negative codes; compare inversion-plus-film-transform results across emulsions.
10. **White-balance/channel test:** Use neutral and colored patches; verify gains are applied in scene-linear space and that no channel clips prematurely.
11. **Histogram/curve/density test:** Verify histograms expose out-of-range float values, curves are non-destructive, and density readouts record ISO 5-3 conditions.
12. **Metadata read-back test:** Embed and read ICC profiles from TIFF, JPEG, PNG, and DNG using independent readers; verify profile hashes and PNG chunk non-conflict.
13. **Threading test:** Run parallel transforms with documented thread-context flags and verify deterministic output.
14. **License audit test:** Generate an SBOM and run pinned-license checks; verify no LittleCMS Pro or unapproved dependency code is present.
15. **Reproducibility test:** Reprocess an archived frame using only the stored pipeline document, profiles, and pinned tool versions; require byte-identical or documented-equivalent results.

---

## Sources

- PickleScan, *Research Source Policy*, `pickle-negatives/research/SOURCES.md` (claim-label format used throughout).
- PickleScan, *Proposed Technical Architecture*, `pickle-negatives/ARCHITECTURE.md`.
- PickleScan, *Agent 03 — PickleColor*, `pickle-negatives/AGENTS/03-picklecolor.md`.
- ICC, *ICC.1:2022 — Image technology colour management: Architecture, profile format, and data structure*, https://archive.color.org/specification/ICC.1-2022-05.pdf (accessed 2026-11-29).
- ICC, *Embedding ICC profiles*, https://www.color.org/technotes/ICC-Technote-ProfileEmbedding.pdf (accessed 2026-11-29).
- W3C, *Portable Network Graphics (PNG) Specification, Version 3*, https://www.w3.org/TR/png-3/ (accessed 2026-11-29).
- Adobe, *Digital Negative (DNG) Specification, Version 1.7.1.0*, https://download.adobe.com/pub/adobe/dng/DNG_Spec_1_7_1_0.pdf (accessed 2026-11-29).
- Adobe Systems, *TIFF 6.0 Specification* (libtiff mirror), https://download.osgeo.org/libtiff/doc/TIFF6.pdf (accessed 2026-11-29).
- FADGI, *Technical Guidelines for Digitizing Cultural Heritage Materials: Third Edition*, https://www.digitizationguidelines.gov/guidelines/FADGITechnicalGuidelinesforDigitizingCulturalHeritageMaterials_ThirdEdition_05092023.pdf (accessed 2026-11-29).
- ISO, *ISO 12641-1:2016 — Colour targets for input scanner calibration*, https://www.iso.org/standard/68807.html (accessed 2026-11-29).
- ISO, *ISO 5-3:2009 — Density measurements — Part 3: Spectral conditions*, https://www.iso.org/standard/52915.html (accessed 2026-11-29).
- ISO/CIE, *ISO/CIE 11664-6:2022 — CIEDE2000 colour-difference formula*, https://www.iso.org/standard/82662.html (accessed 2026-11-29).
- SMPTE, *ST 2065-1:2021 — Academy Color Encoding Specification (ACES)*, https://pub.smpte.org/doc/st2065-1/20200909-pub/st2065-1-2021.pdf (accessed 2026-11-29).
- Argyll CMS, *scanin documentation*, https://www.argyllcms.com/doc/scanin.html (accessed 2026-11-29).
- Argyll CMS, *colprof documentation*, https://www.argyllcms.com/doc/colprof.html (accessed 2026-11-29).
- Little CMS, *LittleCMS2.20 tutorial*, https://raw.githubusercontent.com/mm2/Little-CMS/master/doc/LittleCMS2.20%20tutorial.pdf (accessed 2026-11-29).
- Little CMS, *LICENSE*, https://raw.githubusercontent.com/mm2/Little-CMS/master/LICENSE (accessed 2026-11-29).
- Little CMS, *CMM Pro product page*, https://www.littlecms.com/color-engine/ (accessed 2026-11-29).
- kornelski, *rust-lcms2 Cargo.toml*, https://raw.githubusercontent.com/kornelski/rust-lcms2/main/Cargo.toml (accessed 2026-11-29).
- image-rs, *image Cargo.toml*, https://raw.githubusercontent.com/image-rs/image/main/Cargo.toml (accessed 2026-11-29).
- image-rs, *image-tiff Cargo.toml*, https://raw.githubusercontent.com/image-rs/image-tiff/main/Cargo.toml (accessed 2026-11-29).
- image-rs, *image-png Cargo.toml*, https://raw.githubusercontent.com/image-rs/image-png/master/Cargo.toml (accessed 2026-11-29).
- Free Software Foundation, *Various Licenses and Comments about Them*, https://www.gnu.org/licenses/license-list.html (accessed 2026-11-29).
