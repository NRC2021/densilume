# ADR-0006 — Product Scope and SilverFast Parity Limits

**Status:** APPROVED by Boss Pickle — 2026-11-29  
**Date:** 2026-11-29  
**Deciders:** Boss Pickle (authority), Big Pickle (preparer)  
**Related:** ADR-0005 (implementation authorization)

## Context

Boss Pickle wants Pickle Negatives Studio to cover "everything I can do in
SilverFast." Hardware and software verification on this host has established
firm limits that the GUI must respect and communicate honestly.

## Decision

The product targets **workflow parity** with SilverFast, using five existing
converter tools as selectable adapters. The following gaps are verified
limitations, not feature omissions:

| SilverFast capability | Pickle Negatives Studio | Reason |
|---|---|---|
| Scan acquisition, resolution, area, TPU, film type | Yes, via `epkowa`/`scanimage` | Verified working at 8-bit |
| 16-bit / 48-bit capture | **Not available** | `epkowa` 16-bit transfer fails repeatably; `epsonscan2` has no depth control; `iscan` offers no 48-bit option. Verified limitation, closed as BLK-002. |
| ICE / infrared dust & scratch | **Software dust only** | No IR channel is exposed by SANE or `iscan` on this device path. Negative Vibes and FilmScanKit provide software-based dust handling. |
| Multi-exposure / HDR | **Not available** | Not exposed by this scanner path. |

The GUI must warn the user when 16-bit or IR features are requested and must
record the limitation in export manifests. The application must not claim
capabilities the hardware path cannot deliver.

## Adapter set

All five tools are selectable adapters with a uniform contract:

| Adapter | Role |
|---|---|
| NegPy (0.71.1 AppImage) | Primary full-frame 16-bit output |
| darktable `negadoctor` (5.4 snap) | Neutral-tone reference; measured-Dmin XMP |
| Negative Vibes (`nv-cli`) | Scan-aware cropping; software dust |
| minilab (v0.10.2) | Roll handling; film looks |
| FilmScanKit (local venv) | Clean-room comparison; defect mask |

## Consequences

Positive: honest user-facing expectations; focus on what works. Negative:
users expecting ICE or true 16-bit capture will be disappointed; the GUI must
make this clear up-front rather than after a failed scan.

---

## Appendix — 2026-11-29 owner feature round outcome

Recorded by Boss Pickle after live verification on the real V550
(film on the flatbed, 2026-11-29). The round itself was authorized
as ADR-0007 (issues #32–#36, PRs #37–#41; release 1.0.1). This
appendix records how the decision table above fared.

**(a) 16-bit capture — re-test skipped by owner decision.** The plan
allowed one careful 16-bit re-test; the owner chose to skip it
(decision recorded 2026-11-29). The verified capture limitation
above **stands as final**: capture is 8-bit on this path. Deeper
output files (16/48/64-bit) are upconversions performed after the
scan (`studio/depth.py`, issue #32), honestly labeled in the UI and
in each converted file's ImageDescription.

**(b) Infrared / ICE — probe confirms the row.** A live probe of
the epkowa option list (`scanimage --help`, 2026-11-29) found no
infrared/ICE option anywhere. Hardware Digital ICE is unreachable
on this driver path; the ICE row above stands. Per the owner's
instruction it is skipped and parked as a future feature, blocked
on a driver path that exposes the IR channel (see
`backlog/implementation_backlog.md`, OFR-001).

**(c) Multi-exposure/HDR row — superseded per ADR-0007.** "Not
available" is superseded by software-emulated multi-pass: a second
pass captured at a shifted brightness, auto-aligned (cv2
`findTransformECC`, EUCLIDEAN — translation AND rotation — via the
sanctioned filmscan venv) and merged into one 8-bit TIFF
(`studio/hdr.py`, issue #34). True analog exposure control is not
claimed; the merge report records whether the passes genuinely
differ.

**(d) Live verification numbers (2026-11-29, real V550, film on
the flatbed):**

- Preview scan: 18.9 s, real DPI 400×400 (read back from the TIFF,
  not assumed), 1696×3743 px, ~19 MB.
- Frame scan (36×24 mm window at 400 dpi): 16.4 s, valid TIFF.
- Multi-pass capture (passes at brightness 0 and −40): both passes
  captured (32.8 s); ECC alignment found genuine mechanical drift
  — dx −0.43 px, dy −0.02 px, rotation ≈ −0.006° — and corrected
  it; `rms_between_passes` = 33.6, proving the brightness-shifted
  pass genuinely carries different captured data (real information
  to merge, not a LUT remap).
- 48-bit RGB conversion of the merged file: bits per sample
  [16, 16, 16] verified by readback; input file unchanged.
- Frame detection on the owner's current physical setup: the loaded
  strip reads as one large region at default thresholds (a small
  sliver at tighter thresholds — 2 regions); individual
  35 mm-style frames did not resolve cleanly at the 400 dpi
  preview. Detection needs visible inter-frame gaps — adjust the
  strip placement so the gaps between frames are visible. The
  preview window can still scan any detected region; sensitivity
  controls are parked (OFR-002).
- GUI smoke and installed-launcher regression: both exit 124 (app
  stays up), zero GLib-GIO-CRITICAL. Tests: 229 green under system
  `python3 -m unittest discover`; venv pytest 165 passed /
  64 skipped (GUI tests skip there by design).

**Related:** ADR-0007 (owner feature round), ADR-0005
(implementation authorization).
