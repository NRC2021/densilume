# Epson Perfection V550 — SANE / Acquisition Compatibility Research (RES-02)

- **Owner:** PickleCore
- **Task:** RES-02
- **Date:** 2026-11-29
- **Status:** Submitted for Big Pickle review / Boss Pickle acknowledgment
- **Scope:** Desk research only. No physical V550, no scanner host, and no SANE runtime were available in this environment. Nothing here authorizes implementation.

---

## 1. Executive summary

- The V550 is a 6400 dpi flatbed with a built-in transparency unit (TPU), 48-bit colour / 16-bit greyscale paths, and **an IR LED in the hardware**. The IR hardware fact is documented in the official user guide, not inferred from marketing.
- `DIGITAL ICE` is a real Epson Scan feature on this model, but its supported originals are explicitly limited: colour negative, colour positive/slides **except Kodachrome**, and chromogenic (dye-based) monochrome negative. Conventional silver-based B&W is not supported.
- **Critical finding:** a usable IR channel / ICE result is *not* established for SANE. The SANE standard has no IR frame type, the in-tree `epson2` backend marks the V550 `Unsupported`, and the working path is the external `epkowa` backend plus a **DFSG non-free Epson interpreter/plugin**. No V550-specific SANE option list, source inspection, or user report provided evidence of an exposed IR/ICE control. Treat SANE IR as unavailable until proven on hardware.
- High-bit-depth capability is also uncertain in practice: `epkowa` exposes `--depth 8|16` on sibling scanners, but community evidence shows 16-bit transparency capture was broken in stock `iscan` and required an unofficial patch. This is a sibling-model warning, **not** a V550 test result.
- Recommended acquisition strategy: SANE `epkowa` as the initial Linux transport behind a portable adapter, with capability snapshots captured at runtime and per-device/per-backend quirks keyed by USB ID + backend + versions. Do not promise IR restoration in the UI.

---

## 2. Hardware facts (claim-labelled)

Claim: The V550 uses an Epson MatrixCCD / colour CCD line sensor with 6400 dpi optical (main-scan) resolution; 9600 dpi sub-scan via Micro Step and 12800 dpi are maximum hardware/interpolated figures, not native optical resolution.
Label: Verified
Source: Epson, *Perfection V550 Photo Product Specifications*, https://files.support.epson.com/docid/cpd3/cpd39602.pdf ; Epson, *Perfection V550 Photo User's Guide*, https://files.support.epson.com/docid/cpd3/cpd39283.pdf
Accessed: 2026-11-29
Notes: Spec sheet says "Optical Resolution 6400 dpi with Epson MatrixCCD", "Maximum Hardware Resolution 6400 x 9600 dpi with Micro Step Drive", "Maximum Interpolated Resolution 12,800 dpi". User guide says "Photoelectric device: Color CCD line sensor", "6400 dpi (main scan)", "9600 dpi with Micro Step (sub scan)", "Output resolution 50 to 6400, 9600, and 12800 dpi".

Claim: Colour image data is 48-bit internal/external (16 bits per channel); greyscale is 16-bit internal/external.
Label: Verified
Source: Epson, product specifications PDF (above); Epson, user guide PDF (above)
Accessed: 2026-11-29
Notes: Spec sheet: "Color Scan Mode (bit depth) 48-bit internal/external", "Grayscale Scan Mode (bit depth) 16-bit internal/external". User guide: "Image data 16 bits per pixel per color internal/external". This is a vendor specification; no end-to-end high-bit-depth capture was observed.

Claim: The scanner has a built-in Transparency Unit supporting 35 mm strips (12 frames), 35 mm slides (4), and medium-format film up to 6 x 22 cm; maximum flatbed area is 216 x 297 mm (8.5 x 11.7 in) and TPU read area is 2.7 x 9.5 in.
Label: Verified
Source: Epson, product specifications PDF; Epson, user guide PDF
Accessed: 2026-11-29
Notes: Spec sheet "Transparency Unit: 35mm film –12 negatives/4 slides; Medium-format film (up to 6 x 22 cm)", "Maximum Read Area 8.5 x 11.7, TPU 2.7 x 9.5". User guide "Document size ... Transparencies: 35 mm film strip: 12 frames at a time; 35 mm slides: up to 4 slides at a time; 6 cm medium format film: up to 22 cm".

Claim: Optical density is 3.4 Dmax.
Label: Verified
Source: Epson, product specifications PDF
Accessed: 2026-11-29
Notes: Vendor-published specification; not independently measured here.

Claim: The light source is "White LED, IR LED".
Label: Verified
Source: Epson, *Perfection V550 Photo User's Guide*, "General Specifications", https://files.support.epson.com/docid/cpd3/cpd39283.pdf
Accessed: 2026-11-29
Notes: Direct quote from the official user guide. This is the strongest evidence that IR illumination hardware exists. It does **not** by itself prove an IR channel is exposed to SANE.

Claim: The scanner has one Hi-Speed USB 2.0 port; no FireWire or network interface is documented.
Label: Verified
Source: Epson, product specifications PDF; Epson, user guide PDF
Accessed: 2026-11-29
Notes: Spec sheet "Connectivity: Hi-Speed USB 2.0"; user guide "Interface: One Hi-Speed USB port". USB IDs from SANE/VueScan: vendor `04b8`, product `013b` (see §4).

Claim: Epson's documented OS support is Windows 8 / 7 / Vista / XP / XP x64 and Mac OS X 10.5.x–10.8.x.
Label: Verified
Source: Epson, product specifications PDF; Epson, user guide PDF
Accessed: 2026-11-29
Notes: "Verified" means the document states this; it is a historical vendor claim, not evidence of support on modern Windows 11 / macOS. No official Linux support claim appears in these two documents.

Claim: "DIGITAL ICE technology removes the appearance of dust and scratches on film."
Label: Marketing claim
Source: Epson, product specifications PDF
Accessed: 2026-11-29
Notes: Verbatim vendor wording ("removes the appearance of") is intentionally non-quantitative. The user guide describes the setting and limitations; measured efficacy was not tested here.

Claim: Epson Scan's DIGITAL ICE setting exists on the V550, cannot be selected together with Dust Removal, its effects do not appear in Preview, and scans with it may appear softer.
Label: Verified
Source: Epson, *Perfection V550 Photo User's Guide*, pp. 77–78, https://files.support.epson.com/docid/cpd3/cpd39283.pdf
Accessed: 2026-11-29
Notes: Direct quotes: "It cannot be used with the Dust Removal option. The effects of DIGITAL ICE Technology will not appear in the Preview of the image."; "Images scanned with DIGITAL ICE Technology may appear softer than your original images." These are Epson Scan (vendor software) behaviours, not SANE behaviours.

---

## 3. Critical question: usable IR channel / digital dust–scratch removal?

Three separate questions must not be conflated.

### 3.1 Does the scanner have IR hardware?

**Yes — Verified.** The official user guide lists the light source as "White LED, IR LED" (source and access date above). VueScan's V550 support page also lists "Infrared lamp: Yes" and states the scanner scans "with visible light in the first pass and with infrared light in the second pass" (https://www.hamrick.com/vuescan/epson_perfection_v550.html, accessed 2026-11-29) — third-party corroboration, but the Epson manual is primary.

Epson's general DIGITAL ICE technology bulletin explains the mechanism: "With DIGITAL ICE for Film, an additional infrared channel collects the defect information for correction" and describes scanning an infrared-light image and comparing it with the visible image (Epson Product Support Bulletin PSB.2004.09.001, https://files.support.epson.com/pdf/pr48pr/pr48prps.pdf, accessed 2026-11-29). That bulletin is about Epson DIGITAL ICE generally (written around the Perfection 4870 era), not a V550-specific protocol document.

### 3.2 Is a vendor-side ICE feature present?

**Yes, in Epson Scan — Verified from the V550 manual.** Supported originals are explicitly listed as:

- "Color negative film"
- "Color positive film and slides (except for Kodachrome)"
- "Chromogenic monochrome negative film"

Source: Epson V550 User's Guide, "DIGITAL ICE Technology Specifications", pp. 78–79, https://files.support.epson.com/docid/cpd3/cpd39283.pdf, accessed 2026-11-29. The manual also lists higher internal DIGITAL ICE resolutions (up to 12800 dpi in its resource table) and notes these "are higher than the resolutions you can select in Epson Scan".

The Epson bulletin adds a physical explanation and hard limit: "DIGITAL ICE for Film does not support conventional black and white negative film because the silver retained in the film scatters the IR light which causes an inaccurate record of defects found during the scanning process", and "Kodachrome color transparency film is not recommended ... film dyes attenuate the IR light in ways that are substantially different than all other film" (same bulletin URL, accessed 2026-11-29). Chromogenic (dye-based) B&W is supported there too.

**Film-type conclusion:** IR-based cleanup is physically plausible and vendor-supported for colour negative, colour slide (with Kodachrome caution), and chromogenic B&W. It is explicitly **not** suitable for conventional silver-based B&W. Any PickleRestore "IR-assisted" pathway must be gated by film type and must not silently run on silver B&W.

### 3.3 Does SANE expose an IR channel or ICE control?

**No positive evidence found. Treat as unavailable for design purposes.**

- The SANE standard defines only `SANE_FRAME_GRAY`, `SANE_FRAME_RGB`, `SANE_FRAME_RED`, `SANE_FRAME_GREEN`, `SANE_FRAME_BLUE` frame types; valid sample depths are 1, 8, or 16 bits. There is no IR frame type. Source: SANE Standard v1.06, "Image Data Format", http://www.sane-project.org/html/doc008.html and http://sane-project.org/sane.pdf, accessed 2026-11-29. Label: **Verified** (negative evidence at API level).
- The `epkowa` backend manpage documents mode, depth, resolution, brightness, sharpness, gamma, colour correction, preview, geometry, source, etc., but no IR/ICE option. Source: https://man.linuxreviews.org/man5/sane-epkowa.5.html, accessed 2026-11-29. Label: **Unverified** as a V550-specific negative; it is a documented option set, not a captured V550 option dump.
- A detailed `scanimage -A` dump for the sibling V600 through `epkowa:interpreter` shows `--depth 8|16`, `--source Flatbed|Transparency Unit`, `--film-type`, `--focus-position`, resolution/gamma/geometry options, and no IR/ICE option. Source: Arch Linux forum, https://bbs.archlinux.org/viewtopic.php?id=244017, accessed 2026-11-29. Label: **Unverified** for V550 (sibling inference only).
- The in-tree `epson2` backend lists V550 as `Unsupported`; the external `epkowa` path requires a non-free plugin. See §4. Label: **Verified** from SANE's device lists.

A backend *could* in principle expose IR as a second `SANE_FRAME_GRAY` pass via a private vendor option, but no source, manpage, option dump, or user report demonstrated this for the V550. **Contradicted** is reserved for the claim "the SANE API itself has a standard IR channel"; that claim is false. The claim "V550 + SANE can deliver a usable IR mask" is **Unverified** and should be assumed false until physical testing proves otherwise.

### 3.4 Conflicting evidence on Kodachrome

Epson says Kodachrome is excluded/not recommended for DIGITAL ICE (above). VueScan says "Infrared cleaning works well with all types of color negative and color slide film, including Kodachrome" (https://www.hamrick.com/vuescan/epson_perfection_v550.html, accessed 2026-11-29). These are in direct conflict. Labels: Epson statement **Verified** as vendor documentation; VueScan statement **Marketing claim / Unverified** (vendor of a third-party application, no test conditions given). Do not build a Kodachrome IR profile on either claim alone; this is a required physical test.

---

## 4. SANE integration status and limitations

### 4.1 Backend support matrix

| Path | Status | Evidence |
|---|---|---|
| `epson2` (in-tree, sane-backends 1.4.0) | **Unsupported** for V550 (`0x04b8/0x013b`); SANE comment: "supported by the epkowa backend plus non-free interpreter" | SANE backends list, http://www.sane-project.org/sane-backends.html and http://www.sane-project.org/sane-mfgs.html, accessed 2026-11-29. **Verified** |
| `epkowa` (external, iscan 2.30.4 / iscan-data 1.39.1) | **`Good`** for V550, "requires DFSG non-free iscan-plugin-perfection-v550" | SANE external backends list, http://www.sane-project.org/lists/sane-backends-external.html, accessed 2026-11-29. **Verified** as SANE's classification; not a local test |
| `genesys` | V550 is **not** in the backend's documented known-working list; do not assume GL-chip support from sibling models | `sane-genesys(5)`, http://www.sane-project.org/man/sane-genesys.5.html, accessed 2026-11-29. **Verified** as absence from documented list |
| Epson Scan 2 / TWAIN on Linux | Modern reports are inconsistent; one 2025 Mint user got film scanning only after installing an old `iscan-perfection-v550` bundle plus new drivers, while XSane still offered flatbed only | Linux Mint forum, https://forums.linuxmint.com/viewtopic.php?t=456289, accessed 2026-11-29. **Unverified** community report |

A practical Linux stack today is therefore `sane-backends` + `iscan`/`epkowa` + the non-free V550 plugin. The plugin/interpreter is explicitly not DFSG-free; this has GPL-3.0 distribution consequences that must go to Boss Pickle / license audit (PickleCore boundary: record the constraint, do not decide licensing policy).

### 4.2 Options plausibly available via `epkowa`

The `epkowa` manpage documents: `--mode Binary|Gray|Color`, `--brightness`, `--sharpness`, `--gamma-correction` and per-channel gamma tables, `--color-correction` and `--cct-1..9` coefficients, `--resolution`, `--preview`, `-l/-t/-x/-y` geometry (mm), `--quick-format`, `--source`, `--auto-eject`, `--speed`, `--mirror`, `--dropout`, `--halftoning`, `--auto-area-segmentation` (https://man.linuxreviews.org/man5/sane-epkowa.5.html, accessed 2026-11-29). A sibling V600 option dump additionally shows `--depth 8|16`, `--contrast`, `--x-resolution`/`--y-resolution`, `--film-type Positive Film|Negative Film`, `--focus-position`, `--wait-for-button`, `--zoom`, `--scan-area`, and `--calibrate` (inactive on that device) (https://bbs.archlinux.org/viewtopic.php?id=244017, accessed 2026-11-29).

**Labels:** generic option set **Verified** from manpage; V550-specific availability of `--depth`, `--film-type`, `--focus-position`, `--calibrate`, and exact resolution lists **Unverified**. No documented per-channel exposure/gain control was found; brightness/contrast/gamma are not equivalent to raw exposure/gain.

### 4.3 Bit depth and "raw" data

- SANE can carry 16-bit samples (`--depth 16` → 48-bit RGB) per the standard and sibling reports. **Unverified** for V550 on current distro/driver versions.
- Known sibling failure: V600 transparency scans at `--depth 16` produced garbage and left the scanner stuck; source inspection showed `dip_obj.c` contained `require (8 == buf->ctx.depth)` with a TODO for 16-bit support. An unofficial patch fixed it; a V370 case initially worked only to 600 dpi until a broader patch. Source: https://bbs.archlinux.org/viewtopic.php?id=244017, accessed 2026-11-29. **Unverified** as V550 behaviour, but a strong risk flag for any 48-bit TPU path.
- "RAW" in the professional scanning sense (unprocessed sensor values) is **not** a SANE standard capability. SANE delivers frames with defined pixel formats and depths; no raw sensor mode or IR plane was found for this device. **Verified** at API level; **Unverified** for any device-specific escape hatch.
- Marketing pages claiming "high-bit-depth (48-bit)" for VueScan on this scanner (https://www.hamrick.com/vuescan/epson_perfection_v550.html, accessed 2026-11-29) are **Marketing claims** unless independently tested; VueScan is proprietary and not a SANE backend path.

### 4.4 Other known limitations

- In-tree `epson2` fallback may default to an unrecognized function level and not expose all functions (`sane-epson2(5)`, http://www.sane-project.org/man/sane-epson2.5.html, accessed 2026-11-29). Do not treat "scanner appears in `scanimage -L`" as proof of full TPU/IR capability.
- Real-world driver churn: 2025 reports show new Epson Scan 2 packages not recognising the V550 or not exposing film in XSane; an old plugin bundle was needed. **Unverified** community evidence, but a concrete test matrix item.
- Scan size at high resolution is large: a sibling V370 report produced ~3.2 GB TIFF at 2400 dpi/48-bit over roughly an hour (same Arch thread). **Unverified** for V550; capacity and streaming design must account for it.

---

## 5. Capability detection strategy

### 5.1 Auto-detectable at runtime (SANE-level facts)

From a probe at adapter startup, with provenance recorded:

- Backend name and version (`scanimage -V`, `dll.conf`, loaded backend), e.g. `epkowa` vs `epson2` vs `genesys`.
- Device name, vendor/product ID (`04b8/013b`), serial if exposed, connection type (USB / interpreter).
- Option inventory and **constraints** from `scanimage --help -d <dev>` / `sane_control_option(... GET)`: modes, depths, resolution lists or ranges, geometry maxima, `source` values, `film-type`, `focus-position`, preview, `calibrate`, and which options are inactive/disabled.
- Frame format and depth actually returned by `sane_read` (`SANE_FRAME_RGB`, depth 8/16, byte order per SANE standard).
- OS/distro/kernel, libusb/SANE package versions, plugin version, and whether the interpreter path is present.

### 5.2 Not safely auto-detectable (require profile or test)

- Presence/usability of an IR channel or ICE mask (no SANE standard representation; absence of an option is suggestive but not proof).
- Optical vs interpolated resolution and true Dmax.
- Emulsion-specific IR suitability (silver B&W, Kodachrome, chromogenic B&W).
- Film holder geometry, focus position correctness, calibration quality, and whether 16-bit data is real or padded/upsampled from 8-bit.
- Future behaviour after driver/plugin upgrades — capability caches must be versioned and invalidatable.

### 5.3 Proposed device capability model (proposal only; not implemented)

A versioned `DeviceCapabilitySnapshot` attached to discovery results and to each immutable `AcquiredFrame` (aligns with ARCHITECTURE.md §4 `AcquiredFrame`) should contain:

- `schema_version`, `captured_at`, `device`: vendor/product ID, model string, serial, backend ID, backend version, driver/plugin/interpreter version, OS/distro/kernel.
- `options`: map of option ID → `{type, unit, value_constraints, default, supported, active, depends_on}`.
- `capture_envelope`: sources (flatbed/TPU/ADF), modes, depths, resolution list/range, max scan area mm, frame format/depth observed.
- `features`: `flatbed`, `tpu`, `ir_channel`, `ice`, `calibration`, `multi_pass`, `raw_sensor_access`, each with an evidence level: `Unknown | Advertised | Detected | Tested | Rejected` and a source/test ID.
- `quirks`: keyed by `(vendor_id, product_id, backend_id, backend_version, plugin_version)` rather than model name alone; e.g. `no_ir_exposed`, `depth16_tpu_unverified`, `xsane_flatbed_only_report`.
- `provenance`: URLs/test report IDs and access/test dates for advertised facts.

Runtime rule: expose a UI/processing feature only when its evidence level is `Detected` or `Tested` **and** required options are active; show `Advertised` features as disabled with an explanation. Cache snapshots but invalidate on backend/plugin/device changes. Every scan stores the exact settings used plus the snapshot ID, so a later processing run can reproduce acquisition conditions.

---

## 6. Risks, evidence quality, and required physical verification

**Primary risk: everything above is desk research.** No V550 was available; no `scanimage -A` output, no IR capture, no 16-bit TIFF, and no calibration run were produced in this environment. Statements about V550 SANE options are inferences from documentation and sibling devices unless explicitly labelled Verified for the V550.

Physical test plan (to be executed by PickleCore on real hardware and recorded with exact versions):

1. **Environment baseline:** Ubuntu LTS version, kernel, `sane-backends` version, `iscan`/`iscan-data` versions, exact `iscan-plugin-perfection-v550` package/version and license, USB IDs from `lsusb`, firmware if readable. Run `sane-find-scanner`, `scanimage -L`, `scanimage --help -d <dev>`, `scanimage -A -d <dev>` for `epkowa` and, separately, `epson2`/`genesys`; capture full logs.
2. **Preview and geometry:** flatbed preview; TPU preview with 35 mm strip, mounted slide, and medium-format holder; verify frame alignment, source values, max `-l/-t/-x/-y`, `--film-type`, `--focus-position`, and whether preview shows ICE effects (manual says it will not).
3. **Full resolution:** flatbed at 6400 dpi main / 9600 sub; film at vendor-recommended resolutions; test 12800 dpi and determine whether it is interpolated; compare against a known resolution target.
4. **High-bit-depth:** 8-bit vs 16-bit (`--depth 8|16`) on flatbed and TPU; inspect TIFF bits-per-sample, histogram continuity, noise floor, and compare with an Epson Scan capture on Windows if available. Confirm no garbage data, hangs, stuck scanner, or silent 8-bit upconversion.
5. **IR / ICE:** look for any IR/ICE option in the real option dump; if absent, test Epson Scan (Windows) ICE on/off and VueScan Infrared Clean on/off with identical film; compare masks. If IR can be captured as a second pass, test colour negative, chromogenic B&W, Kodachrome (if available), and conventional silver B&W; check registration and false defect masks. Record whether IR data is accessible through SANE at all.
6. **Calibration:** lamp stabilisation, white/black calibration, calibration file location/expiry, `--calibrate` if exposed, and before/after uniformity on a flat target.
7. **Multi-pass / batch:** repeated scans of the same frame for noise/registration stability; batch film-holder scanning; failure recovery after aborts.
8. **Failure cases:** missing/non-free plugin, permissions/libusb rules, unplug/replug, unsupported depth/resolution combinations, large file streaming (>3 GB), Epson Scan 2 misdetection, XSane flatbed-only behaviour, 32-bit vs 64-bit driver builds, modern glibc issues reported for sibling `iscan` builds.

Evidence that would change conclusions: a real V550 option dump exposing IR/ICE; a successful clean 48-bit TPU capture at 6400 dpi; a reproducible two-pass IR mask through SANE; vendor documentation specifically confirming or denying a SANE IR path; or a confirmed failure of the `epkowa` plugin on the target Ubuntu version.

---

## 7. Broad compatibility notes for future scanners

- **Epson:** backends are fragmented: in-tree `epson2` (good for V700/V750/V800/V850 per SANE lists), `epsonds` for newer ESC/I-2 devices, external `epkowa`/`iscan` with non-free plugins for many Perfection models, and `utsushi`/ESCI devices. Never infer V550 behaviour from V600/V700/V800 support.
- **Canon:** `pixma` covers many modern flatbeds/ADFs; `genesys` covers many LiDE models; legacy `canon`/`canon630u` exist. SANE's device list marks Canon CanoScan 9000F / 9000F Mark II as `Complete` with "Full TPU support (negatives, slides and infrared) up to 9600DPI" (http://www.sane-project.org/sane-backends.html, accessed 2026-11-29). That is model-specific evidence, not a blanket Canon-IR claim.
- **Nikon:** `coolscan`, `coolscan2`, `coolscan3` cover legacy Coolscan film scanners; some SANE entries mention infrared transparency modes for dedicated models. ICE licensing/implementation is device- and vendor-specific; do not assume a generic IR API.
- **Plustek:** `plustek`/`plustek_pp` for flatbeds and some film scanners; `genesys` for OpticBook-class devices. SANE lists OpticFilm 7200i/7500i/7600i with infrared transparency modes (same SANE backends list, accessed 2026-11-29) — again model-specific.
- **Microtek:** `microtek`/`microtek2` with varied statuses; some SANE entries mention TPU at 24/48 bits. Treat each model as a new capability probe.
- **Cross-platform:** SANE's own supported-platform table lists Linux/BSD/macOS X 10.3.2-era ports and has no Windows row (http://www.sane-project.org/sane-support.html, accessed 2026-11-29). Windows/macOS normally expose scanners through WIA/TWAIN/Image Capture/eSCL or vendor drivers. VueScan documents Windows/macOS/Linux support for the V550 but requires Epson drivers and is proprietary (https://www.hamrick.com/vuescan/epson_perfection_v550.html, accessed 2026-11-29). The portable Rust core must therefore talk to an abstract acquisition adapter, with OS-specific backends and capability intersections; no UI or processing module may depend on SANE-only options. Non-free `epkowa` components must remain isolated/optional pending GPL-3.0 license review.

---

## Open questions for Boss Pickle

1. Accept `epkowa` + non-free Epson plugin as the initial Linux path despite GPL-3.0 distribution concerns, or require a free backend/device-specific reverse-engineered path?
2. Approve the capability evidence levels (`Unknown / Advertised / Detected / Tested / Rejected`) and the rule that IR/ICE features stay hidden until `Tested`?
3. Approve gating all IR-assisted restoration by film type, with silver-based B&W explicitly rejected by default?
4. Fund/assign physical verification: acquire or borrow a V550 plus colour neg, slide, chromogenic B&W, Kodachrome (if obtainable), and silver B&W samples; define who records versioned test reports?
5. Decide whether high-bit-depth acquisition is a Phase-2 requirement even if only reachable via patched `iscan` or proprietary VueScan, and whether that conflicts with "all core features free".
6. Confirm that capability snapshots are an approved extension to `pickle-types`/`AcquiredFrame` (PickleCore can only propose changes to shared types).

## Required physical verification tests

1. Full SANE option dump (`scanimage -A`) for V550 via `epkowa`, with exact package/plugin versions.
2. Flatbed and TPU preview + full-resolution scans, including 6400/9600/12800 dpi behaviour and scan-area limits.
3. 8-bit vs 16-bit acquisition on flatbed and TPU; verify real 48-bit data and no scanner lockups.
4. IR/ICE availability: option search, Epson Scan on/off comparison, VueScan Infrared Clean comparison, and two-pass IR capture if possible.
5. Film-type matrix: colour negative, colour slide, Kodachrome, chromogenic B&W, conventional silver B&W — record defect-mask quality and false positives.
6. Calibration and uniformity checks; multi-pass repeatability; batch film-holder scans.
7. Failure cases: missing plugin, permissions, unsupported combinations, unplug/replug, large-file handling, modern distro/glibc compatibility.

## Sources

All accessed 2026-11-29.

1. Epson, *Perfection V550 Photo Product Specifications* — https://files.support.epson.com/docid/cpd3/cpd39602.pdf
2. Epson, *Perfection V550 Photo User's Guide* — https://files.support.epson.com/docid/cpd3/cpd39283.pdf
3. Epson Product Support Bulletin PSB.2004.09.001, *DIGITAL ICE Technology* (general Epson mechanism/limitations; not V550-specific) — https://files.support.epson.com/pdf/pr48pr/pr48prps.pdf
4. SANE, *Backends (Drivers)* / *Supported Devices* (sane-backends 1.4.0) — http://www.sane-project.org/sane-backends.html ; http://www.sane-project.org/sane-mfgs.html
5. SANE, *External Backends* (`epkowa` / iscan 2.30.4) — http://www.sane-project.org/lists/sane-backends-external.html
6. SANE, `sane-epson2(5)` — http://www.sane-project.org/man/sane-epson2.5.html
7. SANE, `sane-genesys(5)` — http://www.sane-project.org/man/sane-genesys.5.html
8. `sane-epkowa(5)` manpage — https://man.linuxreviews.org/man5/sane-epkowa.5.html
9. SANE Standard v1.06, *Image Data Format* — http://www.sane-project.org/html/doc008.html ; http://sane-project.org/sane.pdf
10. SANE, *Supported Platforms* — http://www.sane-project.org/sane-support.html
11. VueScan, *Epson Perfection V550 Technical Information* (third-party vendor claims) — https://www.hamrick.com/vuescan/epson_perfection_v550.html
12. Arch Linux forum, *[solved] Scanner V600 doesn't scan in 16bpc mode* (sibling evidence, community) — https://bbs.archlinux.org/viewtopic.php?id=244017
13. Linux Mint forum, *[Solved] Epson V550 Photo on Linux Mint 22.1 Cinnamon* (community report) — https://forums.linuxmint.com/viewtopic.php?t=456289
14. Epson, Linux support portal — https://epson.com/support/linux-support-for-epson-products

## Hardware verification (2026-11-29, live session)

**Verified — local observations.** The V550 is now physically connected and
detected, but a real acquisition has not yet succeeded.

| Check | Command / source | Result |
|---|---|---|
| USB presence | `lsusb` | `Bus 001 Device 029: ID 04b8:013b Seiko Epson Corp. EPSON Scanner` |
| SANE discovery | `scanimage -L` | `epkowa:interpreter:001:029` reported as *Epson Perfection V550 Photo*; `epsonscan2:EPSON Scanner::esci2:usb:ES00EB:315` reported as flatbed |
| Low-level probe | `sane-find-scanner` | `found possible USB scanner (vendor=0x04b8, product=0x013b)` |
| Versions | `scanimage --version`, `dpkg -l` | sane-backends 1.2.1-debian; libsane 1.4.0-1ubuntu1; iscan 2.30.4-2; `iscan-plugin-perfection-v550` 1.0.1-1 |
| `epkowa` options | `scanimage -d … -A` | `--mode Binary|Gray|Color`; `--depth 8|16`; `--resolution 400|800|1600|3200dpi`; advanced x/y up to 6400dpi; `--source Flatbed|Transparency Unit`; `--film-type Positive Film|Negative Film`; area `-l/-t/-x/-y`; gamma/CCT/brightness/contrast controls. **No IR/ICE/infrared option exposed.** |
| `epsonscan2` options | `scanimage -d … -A` | `--mode Color|Grayscale|Monochrome`; `--source Flatbed` only; `--resolution 50..12800dpi`; area controls; **no depth or IR option**. |
| TPU option test | `scanimage -d epkowa… --source 'Transparency Unit' --film-type 'Negative Film' -n` | Accepted without error; `film-type` becomes usable once TPU source is selected. |
| Acquisition attempt | `scanimage … --mode Color --depth 16 --resolution 400 … --format=tiff -o …` | Failed: `scanimage: open of device epkowa:interpreter:001:029 failed: Error during device I/O` (exit 1). 8-bit and `epsonscan2` attempts failed the same way. |
| USB debug | `SANE_DEBUG_SANEI_USB=255 …` | Bulk write of two bytes `1B 03` repeatedly fails with `Operation timed out`; device then re-enumerates as `Epson (unknown model)` in `scanimage -L`. |

**Interpretation:** capability detection is verified, and the *option* for
16-bit acquisition exists through the non-free `epkowa` plugin. Real 48-bit data
is **not yet proven**. SANE exposes no infrared/ICE control on this device path,
so IR-assisted restoration remains unavailable until a different transport is
found or the hardware is tested through another application. The immediate
blocker is a USB bulk-write timeout, not a permissions error: the USB node is
`crw-rw-rw-` and `sanei_usb_open` succeeds before the timeout. Power-cycling the
scanner, closing the lid, and retrying is the next physical verification step.

**Follow-up retry after device re-enumeration:** `scanimage -L` then reported
`epkowa:interpreter:001:030` as *Epson Perfection V550 Photo* (the USB index
changed from `029` to `030`). Using that device name, a 16-bit Color scan at
400 dpi reached `scanimage: scanning image of size 392x472 pixels at 48
bits/pixel` and `scanimage: acquiring RGB frame`, but exited 1 and left only a
240-byte TIFF header. A second attempt failed at open with `Error during device
I/O`; `scanimage -L` then reported the device as `Epson (unknown model)`. An
8-bit retry with a larger buffer failed at open as well.

**Interpretation update:** the 16-bit option is accepted and the backend does
begin a 48-bits/pixel RGB acquisition, so high-bit-depth is *Detected* but not
*Tested*. The device becomes unresponsive after a failed attempt and needs
another clean power cycle before further tests. This is a hardware/transport
stability issue, not permission-related.

**After user power cycle (2026-11-29):** the scanner disappeared from USB
entirely. `lsusb` shows no Seiko Epson device, `sane-find-scanner` finds no
scanner, and `scanimage -L` reports "No scanners were identified" even after a
short wait. No acquisition was attempted because there was no device to open.
The intermittent nature is consistent with the earlier bulk-write timeouts and
the device reverting to `Epson (unknown model)`; physical cable/power or the
scanner's own state needs checking before more software tests.

**Second clean power cycle (2026-11-29):** with the scanner back at USB device
`030` and a solid green power light, `scanimage -L` again identified *Epson
Perfection V550 Photo* through `epkowa`. A 16-bit Color scan at 400 dpi again
reached `scanning image of size 392x472 pixels at 48 bits/pixel` and
`acquiring RGB frame`, then exited 1 with only a 240-byte TIFF header. The
device immediately reverted to `Epson (unknown model)`; USB debug again showed
`1B 03` bulk-write timeouts. This is now a repeatable failure pattern, not a
one-off.

**Interpretation:** acquisition start and the 48-bit/pixel path are real, but
data transfer never completes. The user confirmed this attempt used a **direct
motherboard USB port**, so an external hub is not the cause. That leaves the
cable, the scanner's own state/firmware, or the `epkowa`/plugin path. A fresh
power cycle followed by an **8-bit** scan is the next discriminator: if 8-bit
completes, the fault is specific to the 16-bit path rather than the transport.
If 8-bit also fails, test Epson's own `iscan` GUI to separate SANE from the
hardware. No proprietary binary analysis is involved in either.

**USB topology correction (2026-11-29):** the user confirmed the V550 is
connected **directly to a motherboard USB port**, not through a hub. The hub
hypothesis is therefore rejected. With the scanner's ready light blinking
rather than solid, `lsusb` still shows `04b8:013b` but `scanimage -L` reports
`epkowa:interpreter:001:030` as `Epson (unknown model)` — the post-failure
state where the plugin cannot interrogate the device. No scan was attempted in
this state. A blinking light while idle is treated as "not ready"; the next
test requires a power cycle and a solid green light.

**8-bit vs 16-bit isolation (2026-11-29):** after a fresh power cycle with a
solid green light, device `epkowa:interpreter:001:040` completed an 8-bit Color
scan at 400 dpi: `scanimage: scanning image of size 392x472 pixels at 24
bits/pixel`, `read 555072 bytes in total`, exit 0, producing a valid 543 KiB
TIFF. Immediately afterwards, a 16-bit scan over the same area again reported
`48 bits/pixel`, began RGB acquisition, exited 1, and left only a 240-byte TIFF
header; the device reverted to `Epson (unknown model)`.

**Conclusion:** the scanner, USB path, SANE transport and 8-bit acquisition are
working. The failure is isolated to the `epkowa` 16-bit/high-bit-depth path.
This is consistent with the earlier sibling-model community report that 16-bit
TPU capture was broken and required an unofficial patch. `epsonscan2` exposes no
depth option, so it cannot provide an alternate 16-bit route. Next diagnostic:
test 16-bit in Epson's `iscan` GUI; if that also fails, record high-bit-depth as
a verified device/backend limitation for this setup and use 8-bit for the first
real scan.

**First successful real scan (2026-11-29):** after another power cycle, device
`epkowa:interpreter:001:041` completed a full-platen 8-bit Color scan at 400 dpi
over 215.9 × 297.18 mm. Result: `3392x4679 pixels at 24 bits/pixel`, `read
47613504 bytes in total`, exit 0, valid 46 MiB TIFF at
`/tmp/opencode/pickle_negatives_first_real_scan.tiff`. Luma statistics
(mean 74.29, stddev 50.08, range 5–255) confirm non-blank content. `scanimage
-L` still identified the V550 correctly after the scan, unlike after every
16-bit attempt. This confirms reliable 8-bit acquisition and isolates the
16-bit path as the sole observed failure.

**Epson `iscan` GUI test (2026-11-29):** the user saved
`/home/river/Downloads/Test.tiff`, 648,432 bytes, 368 × 584 px, 400 dpi,
PhotometricInterpretation RGB. TIFF `BitsPerSample` is `(8, 8, 8)` — i.e.
**24-bit RGB, not 48-bit**. Luma mean 46.03, stddev 67.53, range 0–255 confirms
real content. So `iscan` can acquire successfully in 8-bit mode, but this file
does not test the 16-bit path. The user confirmed that `iscan` showed **no
48-bit / 16-bit-per-channel option** in this setup.

**High-bit-depth limitation — verified.** Taken together: `epkowa` accepts
`--depth 16` and begins a 48-bits/pixel acquisition but fails transfer
repeatably; `epsonscan2` exposes no depth control; and `iscan` offers no 48-bit
setting in this installation. Therefore only 8-bit/24-bit colour capture is
available on this host, and real work must use 8-bit TIFFs. This does not
contradict Epson's 48-bit hardware specification; it records what the installed
software stack can actually deliver here.

**Not performed:** VueScan was not installed or used. No proprietary binary was
analysed. No application code was written.
