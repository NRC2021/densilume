# Pickle Negatives Studio — Implementation Plan

**Status:** Plan approved for drafting; not yet authorized for implementation.
**Plan owner:** Big Pickle (on behalf of Boss Pickle)
**Date drafted:** 2026-11-29
**Plan mode note:** No implementation may begin until Boss Pickle approves ADR-0005 and ADR-0006 outside plan mode.

---

## 1. Product definition

**Pickle Negatives Studio** is a GTK4/libadwaita desktop application for scanning, converting, comparing, and archiving photographic film negatives on this host. It is a **workflow orchestrator**, not a reimplementation of image-processing algorithms. All colour science, inversion, and dust handling are delegated to five existing, already-trialled open-source tools. The application provides:

1. Scanner acquisition (8-bit only on this V550 path).
2. Negative-to-positive conversion through selectable adapters.
3. Side-by-side comparison and QC.
4. Archival export with manifests.
5. Batch/roll handling.
6. User-guided calibration (film base / Dmin) and look presets.

### SilverFast parity target

**Approved:** workflow parity with documented hardware gaps.

| SilverFast capability | Pickle Negatives Studio | Status |
|---|---|---|
| Scan acquisition, resolution, area, TPU, film type | `epkowa` / `scanimage` wrapper | Feasible |
| 16-bit / 48-bit capture | — | **Verified unavailable on this host** |
| ICE / infrared dust & scratch | Software dust only (Negative Vibes / FilmScanKit defect mask) | No IR channel exposed |
| Negative inversion, film stocks, looks | NegPy, darktable, Negative Vibes, minilab, FilmScanKit | Feasible |
| Colour calibration / ICC profiles | Profile assignment and user-guided Dmin | Partial; to be scoped |
| Batch / roll handling | minilab `develop-roll`, NegPy `--render`, internal queue | Feasible |
| Multi-exposure / HDR | — | Not exposed by this scanner path |
| Archival TIFF + metadata | Original TIFF preserved; JSON manifest + checksums | Feasible |

The GUI must surface these gaps honestly: it must warn when 16-bit or IR features are requested and record the limitation in exports.

---

## 2. Verified environment facts

- Ubuntu 26.04.1 LTS; GNOME/Wayland.
- `gi` bindings present: `Gtk 4.0`, `Adw 1`, `Gio 2.0`, `Gdk 4.0` — GUI shell can be built with system Python + PyGObject; no new system packages required for the shell.
- Scanner: Epson Perfection V550 (`04b8:013b`), direct motherboard USB.
  - `epkowa` 8-bit acquisition works reliably (full-platen 3392×4679 TIFF at 400 dpi verified).
  - `epkowa` 16-bit path fails repeatably (240-byte header, `Epson (unknown model)`).
  - `epsonscan2` has no depth control.
  - `iscan` offers no 48-bit option.
- No passwordless sudo, no pip, no uv, no ImageMagick CLI, no VIPS CLI.
- darktable 5.4.0 snap installed; CLI wrapper broken for exports, but in-snap `darktable-cli` works with explicit core paths.
- Local `FilmScanKit` venv at `/home/river/.venvs/filmscan/` with numpy, scipy, cv2, rawpy, tifffile, onnxruntime.
- Network access to GitHub and flathub is available.
- All converter artifacts currently live in `/tmp/opencode/tools/` and must be persisted before they are lost.

---

## 3. Converter adapters (all five, selectable)

| Adapter | Distribution to persist | Headless entry point | Role in Studio |
|---|---|---|---|
| **NegPy** | `NegPy-0.71.1-x86_64.AppImage` (official) | `--render` | Primary full-frame 16-bit output |
| **darktable** | Installed 5.4 snap + measured-Dmin XMPs | in-snap `darktable-cli` + XMP | Neutral-tone reference, calibration |
| **Negative Vibes** | Official Flatpak + source-built `nv-cli` | `render` (CLI) / `NV_IMPORT_FILES` hook | Scan-aware cropping, software dust |
| **minilab** | `minilab-v0.10.2-linux-x86_64` binary | `develop`, `develop-roll` | Roll handling, looks |
| **FilmScanKit** | Existing venv + project | `python -m filmscan.cli process` | Local clean-room comparison, defect mask |

### Adapter contract

Each adapter implements a uniform black-box interface:

```
convert(input_tiff, options) -> {
    outputs: [file...],
    manifest: {
        tool, version, command, exit_code,
        durations, output_hashes, image_stats
    }
}
```

No adapter may modify the original TIFF. Every adapter must be replaceable without touching the GUI core.

---

## 4. GUI structure

**Shell:** GTK4/libadwaita, Python + PyGObject.

| Pane | Function |
|---|---|
| **Scan** | Device discovery (`scanimage -L`), 8-bit scan launch, area/resolution/TPU/film-type controls, ready-light guidance, explicit 16-bit/IR warnings |
| **Library / Rolls** | Import TIFFs, group into rolls, metadata, originals preserved |
| **Convert** | Adapter selection and options per scan or roll |
| **Compare** | Side-by-side previews, crops, histograms, per-output stats, contact sheet |
| **Export / Archive** | TIFF/JPEG output, ICC assignment, manifest with tool versions, commands, hashes |
| **Queue** | Batch conversion, roll processing, background jobs |
| **Calibration** | Film-base/Dmin measurement helper, look presets |

---

## 5. Implementation phases

### P0 — Governance gate (must happen first, outside plan mode)
- Draft **ADR-0005**: authorise GUI implementation; supersede the no-code portion of ADR-0003 while keeping "reuse existing software" as the core principle.
- Draft **ADR-0006**: define scope, explicitly document the SilverFast gaps (no ICE/IR, no true 16-bit).
- Boss Pickle approves both. **No code before this.**

### P1 — Tool persistence
- Move all converter artifacts out of `/tmp` into `~/.local/opt/pickle-negatives/`.
- Record SHA-256, versions, and provenance for every tool/AppImage/binary/XMP.
- Define the manifest schema.

### P2 — GUI shell
- GTK4/libadwaita window, navigation, settings, logging.
- No conversion functionality yet.

### P3 — Acquisition pane
- `scanimage -L`, device selection, 8-bit scan launch.
- Ready-state and failure-state messaging.
- Explicit warnings when 16-bit or IR options are requested.

### P4 — Converter adapters
- Implement the five adapters with uniform wrappers and QC manifests.

### P5 — Compare and QC
- Side-by-side viewer, histograms, per-output stats, Dmin/film-base helper.

### P6 — Export / archive
- Preserve original TIFF, write chosen positive plus JSON manifest, contact sheet, checksums.

### P7 — Batch / roll mode
- Queue, minilab `develop-roll`, multi-frame handling.

### P8 — Calibration and presets
- User-guided film-base/Dmin, look presets, ICC profile assignment.

### P9 — Packaging and docs
- User-local launcher in `~/.local/bin`, no sudo, no system writes.

---

## 6. Guardrails

- No claim of true 16-bit capture or ICE/IR capability on this V550 path.
- Original scans are never modified.
- Tools remain user-local and swappable; nothing writes to the system.
- No VueScan, no reverse engineering, no proprietary binary analysis.
- Every conversion records tool version, command, exit code, output hash, and image stats.
- All adapter failures are captured in logs and surfaced to the user.

---

## 7. Open items to resolve after plan approval

1. Exact set of must-have SilverFast features Boss Pickle uses daily.
2. Whether colour calibration should stay manual (user-guided Dmin) or grow into ICC profile management.
3. Whether a known reference negative is available for visual calibration.
4. Whether the GUI should default to NegPy + darktable with others as opt-in, despite all five being selectable.

---

## 8. Immediate next actions once out of plan mode

1. Draft ADR-0005 and ADR-0006.
2. Get Boss Pickle approval.
3. Begin P1 tool persistence before `/tmp` is lost.
