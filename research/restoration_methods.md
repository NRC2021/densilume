# PickleScan — Restoration Methods Research (RES-04)

**Owner:** PickleRestore  
**Task:** RES-04  
**Date:** 2026-11-29  
**Status:** Submitted for Big Pickle review / Boss Pickle acknowledgment  
**Scope:** Desk research only. No code was written, no scanner was available, and no repository file other than this deliverable was created or modified. Nothing here authorizes implementation or changes `ARCHITECTURE.md`.

**Claim policy.** All external capability claims follow `research/SOURCES.md` and carry one of **Verified**, **Marketing claim**, **Unverified**, or **Contradicted**, with source URL and access date `2026-11-29`. “Project proposal” and “Design consequence” text below are recommendations derived from the claim register, not independent evidence and not approved gates.

---

## 1. Executive findings

This document evaluates three restoration pathways for `pickle-restore`: infrared-assisted, AI-only, and traditional deterministic. The claim register in the following sections is the evidence base; the executive points below are maps to that register, not standalone claims.

| Area | Evidence | Design consequence |
|------|----------|--------------------|
| IR-assisted | C1–C7 support a real vendor-side IR/ICE mechanism, with explicit film-type and quality limits | Gate by device capability, backend path, film type, and physical test; never infer SANE support from IR hardware |
| B&W limitation | C8–C12 contradict IR use on conventional silver-based B&W; dye-based chromogenic B&W is a separate case | Default-deny IR for silver B&W; expose reason and fall back to AI/traditional |
| AI-only | C13–C16 show promising mask-first pipelines but grain/colour fidelity and runtime risks | Use confidence masks, mask-limited edits, pinned models, and grain-preservation gates |
| Traditional | C17–C20 support deterministic scratch detection, temporal filtering, and inpainting baselines | Keep deterministic tools as auditable defaults and comparison controls |
| QA | C13, C15, C21 show metrics can be misleading if grain is treated as noise | Score masks, reconstruction, grain preservation, colour stability, and human review separately |
| Licensing/portability | C22–C31 | Prefer audited permissive components; isolate optional/runtime-specific pieces; record model provenance |

No architecture decision is made here. Boss Pickle approval remains required before implementation.

---

## 2. Pathway 1 — Infrared-assisted restoration

### 2.1 Evidence register

C1.  
Claim: Epson markets DIGITAL ICE on the Perfection V550 as using hardware and software to detect and remove dust and scratches, and describes a four-channel lamp with a fault-detection channel for colour film and slides.  
Label: Marketing claim  
Source: Epson Australia, *Perfection V550 Photo* back-catalogue page, https://www.epson.com.au/back-catalogue/product.asp?globalcode=B11B210401&id=PerfectionV550Photo  
Accessed: 2026-11-29  
Notes: Vendor wording is non-quantitative. It does not establish a usable IR channel through SANE or measured restoration quality.

C2.  
Claim: Epson support documentation limits DIGITAL ICE to colour negatives, colour positives/slides except Kodachrome, and chromogenic monochrome negative film; monochrome positives are not supported; Kodachrome is excluded/not recommended; Dust Removal cannot be combined with DIGITAL ICE; and scans may show distortion, blur, or softness and use more system resources.  
Label: Verified  
Source: Epson support documentation, *Scanning Special* https://files.support.epson.com/htmldocs/pr449p/pr449pug/projs_3.htm ; *Digital ICE* task page https://files.support.epson.com/docid/cpd4/cpd41530/source/scanners/source/scanning_software/tasks/scanning_special_digital_ice.html  
Accessed: 2026-11-29  
Notes: Manufacturer documentation. Applies to Epson Scan-style workflows, not to a generic SANE IR API. The V550-specific PDF guide was not fetchable in this session; these alternate Epson pages were used instead.

C3.  
Claim: The SANE backend list marks Epson Perfection V550 USB ID `0x04b8/0x013b` as `Unsupported` in the in-tree path, with the comment that it is supported by the `epkowa` backend plus a non-free interpreter.  
Label: Verified  
Source: SANE, *Backends (Drivers)* / supported devices list, http://sane-project.org/lists/sane-backends-cvs.html  
Accessed: 2026-11-29  
Notes: Verified as SANE’s published classification. It is not a local `scanimage -A` result.

C4.  
Claim: The SANE standard defines `SANE_FRAME_GRAY`, `SANE_FRAME_RGB`, and red/green/blue frame types, but no standard infrared frame type.  
Label: Verified  
Source: SANE Standard v1.06, *Image Data Format*, http://www.sane-project.org/html/doc008.html  
Accessed: 2026-11-29  
Notes: Negative evidence at API level. A backend could still use a private option or second greyscale pass; that requires device-specific proof.

C5.  
Claim: The Epson V550 plus SANE can deliver a usable IR defect mask for restoration.  
Label: Unverified  
Source: SANE backend list http://sane-project.org/lists/sane-backends-cvs.html ; SANE standard frame formats http://www.sane-project.org/html/doc008.html ; Epson V550 product page https://www.epson.com.au/back-catalogue/product.asp?globalcode=B11B210401&id=PerfectionV550Photo  
Accessed: 2026-11-29  
Notes: No V550-specific SANE option dump, IR capture, source inspection, or reproducible test was found. Treat as unavailable until hardware verification proves otherwise.

C6.  
Claim: Kodak states that DIGITAL ICE does not soften, blur, or alter the original image.  
Label: Marketing claim  
Source: Kodak, *DIGITAL ICE Technology* archived product page https://web.archive.org/web/20110107163528/motion.kodak.com/US/en/motion/Products/Lab_And_Post_Production/dice.htm ; Kodak archived technical article https://web.archive.org/web/20110713163239/http://www.motion.kodak.com/US/en/motion/Hub/Itp/dIce.htm  
Accessed: 2026-11-29  
Notes: Vendor wording. Not independently reproduced here; the technical Kodak article also describes thresholds and manual intervention for severe defects.

C7.  
Claim: Kodak’s technical article describes DIGITAL ICE as comparing visible and infrared information, thresholding the IR signal to identify defects, accounting for cyan dye IR leakage, producing a tri-level defect matte, and requiring manual intervention for severe defects.  
Label: Verified  
Source: Kodak, archived *DIGITAL ICE* technical article, https://web.archive.org/web/20110713163239/http://www.motion.kodak.com/US/en/motion/Hub/Itp/dIce.htm  
Accessed: 2026-11-29  
Notes: Describes vendor method, not an open implementation. Shows IR cleanup is a mask/matte process rather than a universally clean “repair”.

### 2.2 Design consequence — IR-assisted pathway

The IR-assisted pathway should be modeled as a **conditional source of defect evidence**, not as an always-available scanner feature.

1. **Capability gate.** Enable only when a versioned device capability record says the exact device/backend/plugin combination has a tested IR path. `Advertised` or `Unknown` is insufficient.
2. **Film-type gate.** Require an explicit film class. Colour negative and colour slide may be candidates; chromogenic B&W may be a candidate only after testing; conventional silver-based B&W must be rejected by default; Kodachrome must remain a manual/uncertain case.
3. **Mask output.** IR evidence should produce a defect probability/matte and confidence map, not an irreversible edited image. The matte must be reviewable and editable.
4. **Visible/IR comparison.** Use the IR signal only where physical evidence supports it. Do not assume a scanner with an IR LED or a vendor ICE label exposes an IR channel to the application.
5. **SANE posture.** Given C3–C5, the initial Linux path must not promise IR cleanup. If a private backend option is discovered on hardware, store the exact option string, backend version, plugin version, and test result.
6. **Quality honesty.** C2 and C7 indicate possible softness and manual intervention. The UI should expose before/after crops at 100% and allow the operator to veto or refine the IR mask.

---

## 3. Critical black-and-white / IR limitation

### 3.1 Evidence register

C8.  
Claim: SilverFast documentation states that infrared-based tools including iSRD, ICE, FARE, and MagicTouch cannot be used on conventional black-and-white film because of its silver/silver-halide layer, offers SRDx as a software-based fallback, and warns that dense dark areas of Kodachrome can be problematic.  
Label: Verified  
Source: SilverFast, *iSRD / Dust & Scratch Removal with Infrared Channel*, https://www.silverfast.com/about-silverfast-why-scanning-basics-of-scanning/why-silverfast/silverfast-feature-highlights/isrd-dust-scratches-removal-eliminate-defects-with-infrared-channel/  
Accessed: 2026-11-29  
Notes: Vendor technical documentation. SRDx is a proprietary product feature; this is a lead, not an implementation instruction.

C9.  
Claim: A technical preservation source states that black-and-white negatives contain metallic silver and therefore cannot be pre-scanned with infrared for defect detection in the same way as dye-based colour film.  
Label: Verified  
Source: IS&T / TDPF article, https://library.imaging.org/tdpf/articles/5/1/art00013  
Accessed: 2026-11-29  
Notes: Supports the physical limitation; do not generalize to chromogenic dye-based monochrome film.

C10.  
Claim: IR-assisted defect detection works reliably on conventional silver-based black-and-white film.  
Label: Contradicted  
Source: SilverFast https://www.silverfast.com/about-silverfast-why-scanning-basics-of-scanning/why-silverfast/silverfast-feature-highlights/isrd-dust-scratches-removal-eliminate-defects-with-infrared-channel/ ; IS&T/TDPF https://library.imaging.org/tdpf/articles/5/1/art00013 ; Ruefenacht et al. http://ivmp.unsw.edu.au/~dominicr/Publications/ruefenacht_icip_2013.pdf  
Accessed: 2026-11-29  
Notes: Direct conflict with the cited physical/vendor evidence. This rejection applies to conventional silver-based B&W, not necessarily to chromogenic C-41 monochrome negatives.

C11.  
Claim: Kodachrome is universally supported by IR/DIGITAL ICE cleanup.  
Label: Contradicted  
Source: Epson support documentation https://files.support.epson.com/htmldocs/pr449p/pr449pug/projs_3.htm ; Kodak archived DIGITAL ICE page https://web.archive.org/web/20110107163528/motion.kodak.com/US/en/motion/Products/Lab_And_Post_Production/dice.htm ; VueScan V550 vendor page https://www.hamrick.com/vuescan/epson_perfection_v550.html  
Accessed: 2026-11-29  
Notes: Epson/Kodak exclude or caution; VueScan makes a contrary vendor claim without conditions. Treat as unresolved and require physical testing.

C12.  
Claim: Research on infrared dark-field scanning reports that silver grains are not transparent in the near-infrared and suggests cross-polarized dark-field illumination as an alternative imaging approach.  
Label: Verified  
Source: Ruefenacht et al., ICIP 2013, http://ivmp.unsw.edu.au/~dominicr/Publications/ruefenacht_icip_2013.pdf  
Accessed: 2026-11-29  
Notes: Research lead only. It does not authorize a PickleRestore acquisition design; any hardware change belongs to PickleCore/Boss Pickle review.

### 3.2 Design consequence — B&W gate

1. **Auto-classify conservatively.** Derive a preliminary film class from operator selection, visible-base inspection, and metadata. If the result is uncertain, use `Unknown` rather than guessing.
2. **Default-deny IR for silver B&W.** Set `ir_allowed = false` for conventional silver-based B&W and log the reason in the pipeline document.
3. **Allow dye-based exceptions.** Chromogenic monochrome negative film may be treated as a separate candidate class because C2 distinguishes it from conventional B&W.
4. **Provide fallback.** When IR is denied, recommend AI-only or traditional deterministic pathways. A software-only defect detector similar in intent to SRDx is a research lead, not an approved feature.
5. **Expose the reason.** The UI must say why IR is unavailable, e.g. “silver-based B&W: IR would misread silver as defects”, rather than silently disabling controls.

---

## 4. Pathway 2 — AI-only restoration

### 4.1 Evidence register

C13.  
Claim: A published 2023 study used paired 4K scans and expert restorations, built a synthetic damage model with perceptual validation, trained/evaluated segmentation plus inpainting pipelines, and reported LaMa as the best tested inpainter with PSNR 39.6, SSIM 0.991, and LPIPS 0.042.  
Label: Verified  
Source: Ivanova, Williamson, and Henderson, *Simulating analogue film damage to analyse and improve artefact restoration on high-resolution scans*, https://arxiv.org/html/2302.10004v1  
Accessed: 2026-11-29  
Notes: Literature result, not independently reproduced here. Metrics depend on that paper’s data and protocol; do not treat them as PickleScan acceptance thresholds.

C14.  
Claim: The same study reports RePaint taking more than 12 minutes per `256×256` patch on a Tesla P100, approximately 40 hours for one 4K image.  
Label: Verified  
Source: Ivanova et al., https://arxiv.org/html/2302.10004v1  
Accessed: 2026-11-29  
Notes: Strong runtime warning for interactive or batch use. Hardware, precision, and implementation details must be recorded before any performance claim.

C15.  
Claim: The study reports that grain and colour fidelity are ill-defined, that there is no consensus metric for a “good” restoration, that prior models can over-smooth grain or shift colour, that BOPB removes film grain/alters colour, and that LaMa, RePaint, and Stable Diffusion require supplied defect masks.  
Label: Verified  
Source: Ivanova et al., https://arxiv.org/html/2302.10004v1  
Accessed: 2026-11-29  
Notes: This is the central AI-only risk: a visually cleaner image can be a poorer archival restoration.

C16.  
Claim: The community project Spotless-Film combines U-Net dust detection with LaMa inpainting.  
Label: Unverified  
Source: Spotless-Film GitHub repository, https://github.com/yahyarahhawi/Spotless-Film  
Accessed: 2026-11-29  
Notes: Useful implementation lead only. No reproduced quality, licence, or maintenance audit was completed here.

### 4.2 Design consequence — AI-only pathway

1. **Two-stage, mask-first design.** Prefer `defect detection → confidence map → operator review/refinement → mask-limited reconstruction`. Do not run a global generative pass over the whole frame by default.
2. **Preserve untouched pixels.** Pixels outside the final mask must remain bit-identical to the pre-restore image, apart from documented colour-transform rounding.
3. **Grain is signal.** Any model that improves PSNR by removing grain is unsuitable for archival restoration. Grain-preservation metrics and human review must outrank pixel-error improvements.
4. **Model provenance.** Record model ID, weights hash, licence, inference runtime version, execution provider, precision, and pinned preprocessing/postprocessing parameters in the pipeline document.
5. **Runtime policy.** C14 makes interactive diffusion-style restoration impractical for this baseline. LaMa-class masked inpainting or traditional inpainting should be the default candidates; slower models require explicit opt-in and batch mode.
6. **Uncertainty handling.** Expose per-mask confidence. Low-confidence defects should be marked for human review, not silently repaired.
7. **Community code.** C16 may inform experiments, but no code or model from that repository should be vendored before licence, provenance, and quality review.

---

## 5. Pathway 3 — Traditional deterministic restoration

### 5.1 Evidence register

C17.  
Claim: Newson et al. describe a robust line-scratch detection method using `a contrario` reasoning and local statistics rather than relying solely on fixed-threshold edge detection.  
Label: Verified  
Source: Newson et al., *Robust line scratch detection in degraded sequences*, DOI https://doi.org/10.1109/TIP.2014.2300824  
Accessed: 2026-11-29  
Notes: Research basis for deterministic linear-defect detection; not an implementation recipe copied here.

C18.  
Claim: Published temporal-filtering work addresses scratch and defect reduction in film sequences by exploiting information across frames.  
Label: Verified  
Source: HAL open archive paper, https://hal.science/hal-00927487v1/document  
Accessed: 2026-11-29  
Notes: Applicability depends on stable multi-frame registration and sequence availability; flatbed strip scanning may not provide equivalent temporal redundancy.

C19.  
Claim: OpenCV documentation describes Telea and Navier–Stokes inpainting algorithms for filling selected image regions.  
Label: Verified  
Source: OpenCV, *Image Inpainting*, https://docs.opencv.org/4.x/df/df3d/tutorial_py_inpainting.html  
Accessed: 2026-11-29  
Notes: Deterministic, inspectable baseline candidates. Suitability for grain-bearing film must be measured, not assumed.

C20.  
Claim: Published scratch-detection literature identifies caveats with Hough-transform-based scratch detection, including sensitivity to false line responses in complex degraded imagery.  
Label: Verified  
Source: Rousseau/Gousseau et al., scratch-detection paper, https://perso.telecom-paristech.fr/gousseau/Scratches.pdf  
Accessed: 2026-11-29  
Notes: Supports using Hough methods only with local-statistical validation and human review.

### 5.2 Design consequence — traditional pathway

1. **Deterministic defaults.** Provide reproducible detection tools based on local statistics, morphological operations, and validated line detection; expose all parameters in the DAG.
2. **Sequence-aware option.** Temporal filtering may be offered when multiple registered frames exist, but must be disabled when registration confidence is low.
3. **Inpainting baseline.** Telea and Navier–Stokes are useful auditable baselines for masked reconstruction and for comparing AI models.
4. **Manual tools.** Brush/line/polygon mask creation, mask erasure, confidence overrides, and side-by-side comparison are part of the pathway, not afterthoughts.
5. **No hidden global filtering.** Denoise/sharpen operations must be explicit nodes with named parameters; the restoration pathway must never silently change unrelated pixels.

---

## 6. Non-destructive pipeline proposal

This section proposes a design consistent with the project’s stated non-destructive architecture. It is not an approved implementation plan and does not change shared types.

### 6.1 Proposed node shape

```text
Immutable AcquiredFrame
  └─ FilmClassHint / CapabilitySnapshot
      └─ DefectEvidenceSource
          ├─ IRMatte        [gated by device + film + test]
          ├─ AIMask         [model ID + weights hash + confidence]
          ├─ ClassicMask    [deterministic params + library version]
          └─ ManualMask     [operator strokes + timestamp]
              └─ MaskFusion / ConfidenceMap
                  └─ MaskedReconstruction
                      ├─ Telea / Navier-Stokes
                      └─ Pinned ONNX model
                          └─ GrainPreservationGuard
                              └─ BeforeAfterReport / Export
```

### 6.2 Invariants

1. `AcquiredFrame` bytes are immutable and checksummed; restoration never writes into the acquisition original.
2. Every restoration result is reproducible from input frame + ordered nodes + pinned parameter/model/library versions.
3. Defect masks and confidence maps are first-class outputs, saved with the project and exportable for QA.
4. All edits are mask-limited; outside the final mask, pixels remain unchanged except for explicitly declared colour-management nodes.
5. Automatic recommendations are advisory. A human can reject, refine, or disable any automatic node.
6. Model and library versions are pinned; changing a hash creates a new pipeline node version and a new QA baseline.
7. Caches may accelerate execution but are never part of the reproducibility contract; a cache miss must produce the same result.
8. Before/after comparison must support full frame, crop at 100%, and print-magnification views.

### 6.3 Recommended operation metadata

Each `RestoreDefects` node should record at minimum:

- pathway: `IR` | `AI` | `Classic` | `Manual` | `Hybrid`;
- evidence source and confidence policy;
- mask hash and mask generation parameters;
- reconstruction algorithm and version;
- model ID, weights hash, licence ID, runtime, execution provider, precision;
- library versions, e.g. OpenCV/lcms2/ONNX Runtime;
- film class and reason for IR allow/deny;
- deterministic replay hash of the node output.

---

## 7. QA metrics and experiments

### 7.1 Metric register

C21.  
Claim: Published perceptual-image-quality work warns that PSNR and SSIM do not adequately capture texture perception and can penalize intentionally added film grain; texture-aware or perceptual evaluation is recommended.  
Label: Verified  
Source: arXiv 2402.00622 / ACM DOI, https://arxiv.org/pdf/2402.00622v1 ; https://doi.org/10.1145/3638036.3640805  
Accessed: 2026-11-29  
Notes: Supports separating reconstruction error from grain preservation; do not use PSNR/SSIM alone as restoration acceptance gates.

### 7.2 Proposed scorecard

The following are **project proposals**, not approved thresholds and not evidence claims. They should be calibrated against real baselines by PickleQA.

| Area | Metric | Proposed use |
|------|--------|--------------|
| Detection | precision, recall, F1, IoU, PR curve | Score defect masks against synthetic ground truth and approximate authentic masks |
| Long defects | earth-mover’s distance or equivalent | Compare thin scratch localization where IoU is unstable |
| False positives | masked pixels on clean/grain-only controls; detail-ROI overlap | Detect removal of grain or genuine fine detail |
| Reconstruction | PSNR, SSIM, LPIPS on synthetic clean/damaged pairs | Compare inpainting methods; always include no-restoration control |
| Colour | ΔE00 outside masks | Detect global colour shifts caused by AI or vendor processing |
| Grain | NPS/local σ in untouched ROIs; grain patch review | Detect smoothing that pixel metrics may reward |
| Determinism | output hash on replay with pinned versions | Verify DAG reproducibility |
| Performance | median/P95 latency, peak RSS, CPU/GPU provider | Compare IR/AI/traditional pathways on fixed hardware |
| Human review | blind 100% crops and print magnification | Catch hallucinated detail and taste-dependent errors |

### 7.3 Experiment design

1. **Synthetic damage suite.** Seed a generator that injects dust specks, hairs, short scratches, and long scratches with exact masks into clean scans. Score every pathway on the same inputs.
2. **Clean-grain control.** Run every pathway on defect-free grain-bearing frames. Any nonzero mask or pixel change outside declared colour transforms is a false-positive event.
3. **Detail control.** Include fine textures, edges, and known genuine detail ROIs. Measure mask overlap and operator review.
4. **Authentic pairs.** Where licensed, use damaged/expert-restored 4K pairs. Treat expert restorations as human reference, not physical truth; derive approximate masks by documented thresholding.
5. **IR matrix.** Test colour negative, colour slide, chromogenic B&W, Kodachrome, and silver B&W with IR on/off, using identical settings. Record mask quality, softness, and false positives.
6. **AI model matrix.** Compare no restoration, traditional inpainting, LaMa-class masked inpainting, and any slower diffusion model on the same masks. Record runtime separately per CPU/GPU provider.
7. **Vendor comparison.** Compare against Epson/VueScan/SilverFast only under identical hardware, film, settings, and blind scoring. Vendor claims are not ground truth.
8. **Replay test.** Export a pipeline document, reopen it, rerun it on the same immutable frame, and require an identical output hash.
9. **Human panel.** Blind panel review must include grain, colour, and hallucination questions; metrics cannot replace it.

---

## 8. Licensing and portability register

### 8.1 Evidence register

C22.  
Claim: ONNX Runtime is licensed under the MIT License.  
Label: Verified  
Source: Microsoft, ONNX Runtime LICENSE, https://github.com/microsoft/onnxruntime/blob/main/LICENSE  
Accessed: 2026-11-29  
Notes: Favourable for GPL-3.0-compatible distribution subject to full dependency audit.

C23.  
Claim: The ONNX project specification/repository is licensed under Apache-2.0.  
Label: Verified  
Source: ONNX, LICENSE, https://github.com/onnx/onnx/blob/main/LICENSE  
Accessed: 2026-11-29  
Notes: Relevant to format/spec tooling; does not itself license third-party model weights.

C24.  
Claim: OpenCV 4.5.0 and later are Apache-2.0; versions up to 4.4 use a BSD-style licence.  
Label: Verified  
Source: OpenCV, *License*, https://opencv.org/license/  
Accessed: 2026-11-29  
Notes: Pin the OpenCV version in the dependency audit; do not mix version assumptions.

C25.  
Claim: GNU’s licence list states Apache-2.0 is compatible with GPLv3 but not GPLv2.  
Label: Verified  
Source: GNU, *Various Licenses and Comments about Them*, https://www.gnu.org/licenses/license-list.html  
Accessed: 2026-11-29  
Notes: Supports preferring Apache-2.0/MIT-compatible components for a GPLv3 project; final compatibility decision belongs to Boss Pickle/licence audit.

C26.  
Claim: The LaMa repository is licensed Apache-2.0 and attributes Samsung Research.  
Label: Verified  
Source: LaMa LICENSE, https://raw.githubusercontent.com/advimman/lama/main/LICENSE  
Accessed: 2026-11-29  
Notes: Code licence only; model weights and training data provenance still require separate audit.

C27.  
Claim: The Hugging Face `big-lama` model card declares `apache-2.0` licence.  
Label: Verified  
Source: Hugging Face, `big-lama` README, https://huggingface.co/smartywu/big-lama/raw/main/README.md  
Accessed: 2026-11-29  
Notes: Model-card declaration, not an independent legal opinion; record exact revision/hash.

C28.  
Claim: Restormer is distributed under an Academic Public License limited to non-commercial use.  
Label: Verified  
Source: Restormer LICENSE.md, https://github.com/henryliangt/restormer/blob/main/LICENSE.md  
Accessed: 2026-11-29  
Notes: Unsuitable for professional/commercial GPL distribution without replacement or explicit permission.

C29.  
Claim: ONNX Runtime documents execution providers including the default CPU provider plus GPU and edge-oriented providers.  
Label: Verified  
Source: ONNX Runtime, *Execution Providers*, https://onnxruntime.ai/docs/execution-providers  
Accessed: 2026-11-29  
Notes: Supports a portable CPU fallback with optional accelerated providers; exact platform support must be tested per target OS.

C30.  
Claim: The `ort` Rust binding documentation describes using ONNX Runtime for inference and documents supported platforms.  
Label: Verified  
Source: `ort` documentation, https://ort.pyke.io/  
Accessed: 2026-11-29  
Notes: Candidate Rust binding only; API stability, feature flags, and runtime packaging need a separate implementation review.

C31.  
Claim: Recent model-licensing research notes that software licences such as GPL/Apache do not clearly bound model and dataset rights, and that model workflows need provenance and licence audits.  
Label: Verified  
Source: arXiv 2412.11483v2, https://arxiv.org/html/2412.11483v2  
Accessed: 2026-11-29  
Notes: Do not infer model/dataset permission from repository code licence alone.

### 8.2 Design consequence — licensing and portability

1. **Preferred stack.** ONNX Runtime (MIT) plus a pinned ONNX model with audited weights, optional GPU providers, and guaranteed CPU fallback.
2. **Avoid by default.** Restormer-class non-commercial academic licences for professional distribution.
3. **Pin everything.** Runtime version, execution provider, model revision, weights hash, OpenCV version, and licence ID go into the pipeline record.
4. **Audit models separately.** Code licence, weights licence, training-data terms, and dataset terms are four different questions.
5. **Portability boundary.** Keep ONNX inference behind a `pickle-restore` adapter with CPU fallback; OS/GPU-specific providers are optional capabilities, not core requirements.
6. **No licence gating.** Do not introduce license-gated processing quality; if a model cannot be redistributed, use it only for external evaluation or replace it.

---

## 9. Risk summary and decision gates

| Risk | Evidence | Mitigation |
|------|----------|------------|
| IR feature over-promised on SANE | C3–C5 | Hide IR until tested; capability evidence levels and versioned snapshots |
| Silver B&W damaged by IR logic | C8–C12 | Default-deny; film-class gate; visible reason; AI/traditional fallback |
| AI removes grain/colour | C15, C21 | Mask-limited edits, grain metrics, ΔE00 outside masks, human panel |
| AI runtime unacceptable | C14 | Prefer mask-first LaMa/classic baseline; batch-only slow models |
| Vendor claims mistaken for ground truth | C1, C6, C11 | Blind, same-settings comparisons; no-restoration control |
| Licence contamination | C26–C31 | Separate code/weights/data audit; avoid non-commercial models |

Boss Pickle decision gates: approve the three-pathway structure, B&W default-deny rule, QA proposal, model/runtime licence posture, and any change to shared types or acquisition interfaces before implementation.

---

## Open questions for Boss Pickle

1. Approve the three selectable pathways — IR-assisted, AI-only, traditional deterministic — as the `pickle-restore` baseline?
2. Approve default-deny IR for conventional silver-based B&W, with chromogenic monochrome negative treated as a separate candidate class?
3. Approve the rule that IR/ICE controls remain hidden until a device/backend/film combination passes a recorded physical test?
4. Choose the initial AI default: no model, deterministic-only; an audited LaMa-class ONNX model; or a staged rollout with external evaluation only?
5. Approve mask-limited editing as a hard invariant, including bit-identical pixels outside the final mask?
6. Approve the proposed QA scorecard as provisional, and assign PickleQA to calibrate thresholds against real scans?
7. Decide whether Restormer-class non-commercial models may be used only for external research or not at all?
8. Decide who owns the model/dataset provenance register and which ADR records the licence posture?
9. Approve a human review panel and sign-off rules for grain, colour, and hallucinated detail?
10. Authorize the physical IR matrix and vendor comparison tests, including film samples and scanner time?

---

## Required experiments

1. **EXP-R1 — SANE IR capability probe.** Capture full `scanimage -A` / backend option dumps for V550 through every available backend, record versions, and search for IR/ICE/private options.
2. **EXP-R2 — Film-class IR matrix.** Scan colour negative, colour slide, chromogenic B&W, Kodachrome if obtainable, and silver B&W with IR/ICE on and off under identical settings; compare masks, softness, and false positives.
3. **EXP-R3 — Synthetic damage benchmark.** Generate seeded dust/hair/scratch overlays with exact masks; score IR, AI, and traditional pathways on precision/recall/F1/IoU/PR curves.
4. **EXP-R4 — Grain and detail control.** Run all pathways on clean grain-bearing frames and fine-detail ROIs; require zero unintended edits outside masks and measure NPS/local σ change.
5. **EXP-R5 — Inpainting comparison.** Compare no restoration, Telea, Navier–Stokes, and audited LaMa-class masked inpainting on the same masks; report PSNR/SSIM/LPIPS, ΔE00 outside masks, and human panel results.
6. **EXP-R6 — Runtime profile.** Measure median/P95 latency and peak RSS per 4K frame on CPU and each approved execution provider; verify the CPU fallback path.
7. **EXP-R7 — Deterministic replay.** Export and reopen a pipeline document containing IR/AI/traditional/manual nodes; rerun and require identical output hashes.
8. **EXP-R8 — Vendor comparison.** Blind, same-settings comparison with Epson Scan, VueScan, and SilverFast where licences permit retaining exports; include a no-restoration control.
9. **EXP-R9 — Licence/provenance audit.** For every candidate model, record code licence, weights licence, dataset terms, exact revision/hash, and permitted use; reject non-commercial assets for distribution.
10. **EXP-R10 — Human panel calibration.** Build a blinded crop set covering grain smoothing, colour shift, hallucinated detail, and true defect removal; use results to set sensory acceptance criteria.

---

## Sources

All URLs below were accessed `2026-11-29`.

1. Epson, *Perfection V550 Photo* — https://www.epson.com.au/back-catalogue/product.asp?globalcode=B11B210401&id=PerfectionV550Photo
2. Epson, *Scanning Special / Digital ICE support documentation* — https://files.support.epson.com/htmldocs/pr449p/pr449pug/projs_3.htm
3. Epson, *Digital ICE scanning task* — https://files.support.epson.com/docid/cpd4/cpd41530/source/scanners/source/scanning_software/tasks/scanning_special_digital_ice.html
4. SANE, *Backends (Drivers) / supported devices* — http://sane-project.org/lists/sane-backends-cvs.html
5. SANE Standard v1.06, *Image Data Format* — http://www.sane-project.org/html/doc008.html
6. Kodak, *DIGITAL ICE Technology* archived product page — https://web.archive.org/web/20110107163528/motion.kodak.com/US/en/motion/Products/Lab_And_Post_Production/dice.htm
7. Kodak, archived *DIGITAL ICE* technical article — https://web.archive.org/web/20110713163239/http://www.motion.kodak.com/US/en/motion/Hub/Itp/dIce.htm
8. SilverFast, *iSRD / Dust & Scratch Removal with Infrared Channel* — https://www.silverfast.com/about-silverfast-why-scanning-basics-of-scanning/why-silverfast/silverfast-feature-highlights/isrd-dust-scratches-removal-eliminate-defects-with-infrared-channel/
9. IS&T / TDPF, technical article on black-and-white film and infrared scanning — https://library.imaging.org/tdpf/articles/5/1/art00013
10. Ruefenacht et al., ICIP 2013, infrared dark-field scanning of silver-based film — http://ivmp.unsw.edu.au/~dominicr/Publications/ruefenacht_icip_2013.pdf
11. VueScan, *Epson Perfection V550 Technical Information* — https://www.hamrick.com/vuescan/epson_perfection_v550.html
12. Ivanova, Williamson, and Henderson, *Simulating analogue film damage to analyse and improve artefact restoration on high-resolution scans* — https://arxiv.org/html/2302.10004v1
13. Spotless-Film community repository — https://github.com/yahyarahhawi/Spotless-Film
14. Newson et al., *Robust line scratch detection in degraded sequences* — https://doi.org/10.1109/TIP.2014.2300824
15. HAL, temporal filtering for film defect removal — https://hal.science/hal-00927487v1/document
16. OpenCV, *Image Inpainting* — https://docs.opencv.org/4.x/df/df3d/tutorial_py_inpainting.html
17. Rousseau/Gousseau et al., scratch-detection paper — https://perso.telecom-paristech.fr/gousseau/Scratches.pdf
18. Perceptual image-quality / film-grain metric paper — https://arxiv.org/pdf/2402.00622v1 ; https://doi.org/10.1145/3638036.3640805
19. Microsoft, ONNX Runtime LICENSE — https://github.com/microsoft/onnxruntime/blob/main/LICENSE
20. ONNX, LICENSE — https://github.com/onnx/onnx/blob/main/LICENSE
21. OpenCV, *License* — https://opencv.org/license/
22. GNU, *Various Licenses and Comments about Them* — https://www.gnu.org/licenses/license-list.html
23. LaMa, LICENSE — https://raw.githubusercontent.com/advimman/lama/main/LICENSE
24. Hugging Face, `big-lama` README — https://huggingface.co/smartywu/big-lama/raw/main/README.md
25. Restormer, LICENSE.md — https://github.com/henryliangt/restormer/blob/main/LICENSE.md
26. ONNX Runtime, *Execution Providers* — https://onnxruntime.ai/docs/execution-providers
27. `ort` Rust binding documentation — https://ort.pyke.io/
28. arXiv 2412.11483v2, model licensing / provenance discussion — https://arxiv.org/html/2412.11483v2
