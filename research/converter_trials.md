# Existing converter trials on the V550 8-bit scan (2026-11-29)

**Scope:** black-box/user-level trials of existing software only. Input is the
verified full-platen 8-bit TIFF at
`/tmp/opencode/pickle_negatives_first_real_scan.tiff` (3392 × 4679, 24-bit RGB,
400 dpi, 47,613,504 bytes). No scanner access, no VueScan, no reverse
engineering, no application code, no sudo, no pip.

**Claim labels:** *Verified* = observed on this host in this session.
*Reported* = upstream documentation claim, not locally verified.

## Environment constraints (Verified)

- Ubuntu 26.04.1 LTS; `flatpak` 1.16.6 with `flathub` remote at user scope;
  `snap` 2.78; rustc/cargo 1.100.1; curl/wget; network access to GitHub (200)
  and flathub.org (307).
- No `pip`, `pip3`, `python3 -m pip`, `ensurepip`, `uv`, `pipx`, `go`, `node`,
  `npm`, ImageMagick CLI, VIPS CLI, `tiffinfo` or `exiftool`.
- `sudo -n true` fails: no passwordless sudo.
- System `python3` 3.14.4 has PIL 12.1.1 but no numpy/scipy/cv2/rawpy.
  A pre-existing venv at `/home/river/.venvs/filmscan/` has PIL 13.0.0,
  numpy 2.5.5, scipy 1.18.1, cv2 5.1.0, rawpy 0.28.0, imageio 2.38.2,
  tifffile and onnxruntime.
- A pre-existing local project at `/home/river/Applications/FilmScanKit/`
  implements "Negative film correction — Log-density inversion with
  orange-mask removal (NegPy / negadoctor approach)" and runs via that venv.
- darktable 5.4.0 rev 394 is installed as a snap; a local
  `/home/river/.local/bin/scan-film.sh` says to develop TIFFs in darktable with
  the `negadoctor` module.

## TRL-02 — minilab

**Upstream (Reported):** `vdmkenny/minilab`, MPL-2.0,
https://github.com/vdmkenny/minilab , https://vdmkenny.github.io/minilab/ .
Latest release observed: v0.10.2 (published 2026-11-28). Official Linux
x86_64 prebuilt archive is provided; no AppImage or Flatpak is published.
Build from source requires Zig 0.17.

**Verified — install and run.** A user-local prebuilt was downloaded from the
official release and ran without sudo or pip:

```
curl -L -o /tmp/opencode/tools/minilab/minilab-v0.10.2-linux-x86_64.tar.gz \
  https://github.com/vdmkenny/minilab/releases/download/v0.10.2/minilab-v0.10.2-linux-x86_64.tar.gz
tar -xzf /tmp/opencode/tools/minilab/minilab-v0.10.2-linux-x86_64.tar.gz -C /tmp/opencode/tools/minilab
/tmp/opencode/tools/minilab/minilab-v0.10.2-linux-x86_64/minilab --version
# minilab 0.10.2
```

`ldd` showed only common system libraries; no missing dependency. The `looks`
subcommand listed many built-in looks. No GUI was launched.

**Verified — development attempt.** The `develop` subcommand was run on the
8-bit TIFF:

```
minilab develop /tmp/opencode/pickle_negatives_first_real_scan.tiff \
  /tmp/opencode/tools/minilab/output.tif --film colour
```

Warnings:

- `has 8 bits per sample: it's probably not linear, and will develop with the wrong contrast`
- `no frame found (NoFrame); using all of the scan`

Exit was successful and `/tmp/opencode/tools/minilab/output.tif` was written:
45 MiB, TIFF little-endian, RGB, 3392 × 4679. Luma statistics changed from
mean 74.29 / stddev 50.08 / range 5–255 (input) to mean 102.78 / stddev 85.08 /
range 0–236 (output), so the tool did transform the image. Preview:
`/tmp/opencode/tools/minilab/output_preview.jpg` (159 KiB).

**Interpretation.** minilab is installable and runnable here, but this input is
not its preferred format: it expects linear/16-bit scanner data and automatic
35 mm frame detection did not fire. Treat the output as an experimental
black-box conversion, not a quality reference. No pixel-level evaluation of
colour accuracy has been performed.

## TRL-03 — NegPy (upstream AppImage) and local FilmScanKit

**Upstream (Reported):** `marcinz606/NegPy` (formerly DarkroomPy),
https://github.com/marcinz606/NegPy . Latest release observed: **0.71.1**
(published 2026-11-26). A Linux x86_64 AppImage is published; no install is
needed. Source dependencies include Python ≥3.13, rawpy, tifffile, numpy,
onnxruntime, PyQt6/QtCharts, wgpu and a Rust `negpy-core`.

**Verified — install and run.** The official AppImage was downloaded,
SHA256-verified against release metadata, extracted, and run headlessly with
`QT_QPA_PLATFORM=offscreen` and a CPU-backend override. No sudo, pip, scanner or
GUI session was used:

```
curl -fL -o NegPy-0.71.1-x86_64.AppImage \
  https://github.com/marcinz606/NegPy/releases/download/0.71.1/NegPy-0.71.1-x86_64.AppImage
chmod +x NegPy-0.71.1-x86_64.AppImage
./NegPy-0.71.1-x86_64.AppImage --appimage-extract
NEGPY_USER_DIR=/tmp/opencode/tools/negpy/userdir QT_QPA_PLATFORM=offscreen \
  ./squashfs-root/AppRun --render /tmp/opencode/pickle_negatives_first_real_scan.tiff \
  --format jpeg --quality 92 --color-space srgb --long-edge 1600 \
  --output-dir /tmp/opencode/tools/negpy/out-preview
NEGPY_USER_DIR=/tmp/opencode/tools/negpy/userdir QT_QPA_PLATFORM=offscreen \
  ./squashfs-root/AppRun --render /tmp/opencode/pickle_negatives_first_real_scan.tiff \
  --format tiff --bit-depth 16 --color-space srgb --original-size \
  --output-dir /tmp/opencode/tools/negpy/out-full
```

Both `--render` runs exited 0. `--render` is documented as headless: it writes
positives and exits without opening a window. No `.negpy` sidecar was created
beside the source TIFF.

Outputs:

- `/tmp/opencode/tools/negpy/out-full/pickle_negatives_first_real_scan.tiff` —
  74 MiB, TIFF `uint16` RGB, 3392 × 4679, Deflate compression.
- `/tmp/opencode/tools/negpy/out-preview/pickle_negatives_first_real_scan.jpg` —
  369 KiB, JPEG RGB, 1159 × 1600.
- `/tmp/opencode/tools/negpy/negpy-full-preview.jpg` — PIL-downscaled preview.
- Logs: `render-preview.log`, `render-full.log`, `userdir/negpy.log`.

**Verified — local FilmScanKit alternative.** The existing
`/home/river/Applications/FilmScanKit/` project was run through its venv from
its own directory (running from elsewhere gives `ModuleNotFoundError: filmscan`):

```
cd /home/river/Applications/FilmScanKit
/home/river/.venvs/filmscan/bin/python -m filmscan.cli process \
  /tmp/opencode/pickle_negatives_first_real_scan.tiff \
  --out /tmp/opencode/tools/negpy/filmscan-out \
  --negative --film color_negative --layout none
```

Exit 0. Outputs: `filmscan-out/frame-001.tiff` (91 MiB, `uint16` RGB,
3384 × 4671 — 4 px padding is trimmed on each edge),
`filmscan-out/defect-mask.png` (78 KiB, 8-bit grayscale), and
`filmscan-preview.jpg` (427 KiB, 1159 × 1600). Log: `filmscan-process.log`.

FilmScanKit describes itself as a clean-room, simplified implementation of the
NegPy / negadoctor log-density inversion approach, not upstream NegPy.

**Verified — numerical readback.** Mean RGB values via PIL:

| Image | Size | Mean RGB |
|---|---|---|
| Input 8-bit TIFF | 3392 × 4679 | [73.13, 74.23, 77.78] |
| NegPy full TIFF (`uint16`) | 3392 × 4679 | [105.94, 108.18, 110.04] |
| FilmScanKit TIFF (`uint16`) | 3384 × 4671 | [154.97, 151.21, 151.43] |
| FilmScanKit defect mask | 3392 × 4679 | [2.66] grayscale |

**Interpretation.** Upstream NegPy is the authoritative converter here: it is
runnable headlessly with no installation and preserves the full frame and
16-bit output depth. FilmScanKit is a useful local comparison but is simpler
and trims a few pixels. Neither result has been visually or colorimetrically
validated against a known reference negative; these are black-box capability
trials only.

## TRL-04 — darktable `negadoctor`

**Documented route (Reported):** darktable-cli supports
`darktable-cli <input> [<xmp>] <output> [--core <darktable options>]`
(https://docs.darktable.org/usermanual/5.6/en/special-topics/program-invocation/darktable-cli/);
`negadoctor` is the colour-negative inversion module
(https://docs.darktable.org/usermanual/5.6/en/module-reference/processing-modules/negadoctor/).

**Verified — snap CLI defect and workaround.** `darktable 5.4.0` is installed
as a snap. `snap run darktable.cli --version` reports `darktable 5.4.0`, but the
snap's CLI wrapper injects GUI/core options before the positional arguments, so
real exports print usage and exit 1. Running the snap's own `darktable-cli`
binary from inside `snap run --shell darktable.cli` with explicit
`--core --datadir/--moduledir/--configdir/--cachedir` paths works. The strict
snap cannot see `/tmp/opencode`, so the source TIFF was staged briefly under
`/home/river/dt-negative-trial/` and that directory was removed afterwards.
`--verbose` must be placed before `--core`.

Working command shape:

```
snap run --shell darktable.cli <<'EOF'
/snap/darktable/current/usr/bin/darktable-cli \
  /home/river/dt-negative-trial/src/full.tiff \
  /home/river/dt-negative-trial/src/full.xmp \
  /home/river/dt-negative-trial/out/full_color.jpg \
  --verbose --core \
  --datadir /snap/darktable/current/usr/share/darktable \
  --moduledir /snap/darktable/current/usr/lib/x86_64-linux-gnu/darktable \
  --configdir /home/river/dt-negative-trial/config \
  --cachedir /home/river/dt-negative-trial/cache \
  --library :memory: \
  --conf write_sidecar_files=never \
  --conf plugins/imageio/format/jpeg/quality=95 \
  --disable-opencl
exit
EOF
```

Two XMP history stacks were built from darktable's own 5.4 preset blobs in
`/home/river/snap/darktable/394/data.db`:

- `negadoctor_color.xmp` — built-in colour-film preset (Dmin `1.13, 0.49, 0.27`).
- `negadoctor_color_base.xmp` — same preset, but Dmin measured from a uniform
  unexposed film-base strip in this scan (approximately x=424..848; linear
  mean `0.210516, 0.231777, 0.264252`).

Both exports exited 0 and logged `● negadoctor` with `exported to ...`.

**Verified — outputs and statistics.**

| Image | Size | Mean RGB | Median RGB |
|---|---|---|---|
| Source 8-bit TIFF | 3392 × 4679 | [73.13, 74.23, 77.78] | [40, 39, 40] |
| Built-in preset `full_color.jpg` | 3392 × 4679 | [204.47, 142.41, 113.04] | [234, 202, 179] |
| Measured-Dmin `full_color_base.jpg` | 3392 × 4679 | [105.96, 113.88, 116.21] | [167, 179, 182] |

Artifacts under `/tmp/opencode/tools/darktable/`: `full_color.jpg` (4.5 MiB),
`full_color_base.jpg` (3.7 MiB), `preview_compare.jpg`,
`preview_compare_3panel.jpg`, the XMP files, and export logs. The built-in
preset has a strong warm/orange cast (channel spread about 91 levels); the
measured-Dmin version is much more neutral (spread about 10 levels) and is the
recommended starting point, though still somewhat dark and cool.

**Interpretation.** darktable `negadoctor` is usable non-interactively here,
but only with the in-snap CLI workaround. For production, prefer a darktable
build whose CLI wrapper does not inject GUI-only options. No visual or
colorimetric reference evaluation was performed; these are capability trials.

## TRL-01 — Negative Vibes

**Official distribution (Reported):** `cschalle/negative-vibes`,
https://github.com/cschalle/negative-vibes . Latest release observed: tag
`latest`, built from commit `9f89f41` on 2026-11-17. The only asset is a rolling
`negative-vibes.flatpak` bundle (7,987,032 bytes, SHA-256
`09594b65b4035b9b6e61d40887041fbc022c53b832b5358577d832f0efcc1a17`). The app
is **not** on Flathub (`flatpak search` found no match; `remote-info` returned
"Can't find ref"), and no AppImage asset exists.

**Verified — install.** The official Flatpak bundle was downloaded, SHA-256
verified, and installed at user scope:

```
flatpak install --user --assumeyes --noninteractive \
  /tmp/opencode/tools/negative-vibes/negative-vibes.flatpak
```

Installed app: `io.github.cschalle.NegativeVibes`, version
`0.1.0+42.9f89f41`, runtime `org.gnome.Platform/x86_64/49`. No sudo or pip.

**Verified — CLI build.** The Flatpak contains only the GUI; `nv-cli` is not
bundled. The official source was shallow-cloned at commit `9f89f41` and built
with host cargo 1.100.1. The upstream `build.rs` could not find `libsane.so`
because it only searches unversioned paths, so a user-local symlink
`/tmp/opencode/tools/negative-vibes/lib/libsane.so` →
`/usr/lib/x86_64-linux-gnu/libsane.so.1` and a matching pkg-config file were
used as build shims:

```
PKG_CONFIG_PATH=/tmp/opencode/tools/negative-vibes/pkgconfig \
RUSTFLAGS="-L native=/tmp/opencode/tools/negative-vibes/lib" \
CARGO_TARGET_DIR=/tmp/opencode/tools/negative-vibes/target \
cargo build --locked --release -p nv-cli
```

Exit 0. Binary: `/tmp/opencode/tools/negative-vibes/target/release/nv-cli`
(3,444,608 bytes). No system packages were installed.

**Verified — conversion.** Despite the help text saying "Raw PNM input",
`nv-cli render` accepted the TIFF directly:

```
nv-cli render /tmp/opencode/pickle_negatives_first_real_scan.tiff \
  -o /tmp/opencode/tools/negative-vibes/render-default.ppm \
  --dpi 400 --diagnose
```

Exit 0. Diagnostics: auto-cropped to `2762×4679` (picture at x=630..3391),
8-bit 3-channel, estimated film base `R=0.5438 G=0.5678 B=0.6017`, colour
negative profile with auto-levels, output means `R=148.7 G=148.5 B=148.5`.
`--dust off` produced a byte-identical result, confirming no IR plane was
available; `--dust-method software` produced a slightly different render.

Outputs: `render-default.ppm` (38,770,211 bytes, 2762×4679, RGB, mean
148.75/148.48/148.53), `render-dustoff.ppm`, `render-software-dust.ppm`,
companion raw previews, and PIL-generated `preview-negative-vibes.jpg` /
`.png` (826×1400).

**Verified — official GUI headless hook.** The Flatpak was run with
`NV_IMPORT_FILES` and `NV_EXPORT_DIR` under a 120 s timeout. Exit 124 was
expected (the GUI stays open after export); no process remained. It exported
`flatpak-export/Imported Scans 2026-11-29 14-34-05-01.tif` (50,507,854 bytes,
TIFF Deflate, 2727×4677, RGB, embedded sRGB ICC and XMP identifying Negative
Vibes `0.1.0+42.9f89f41`; mean RGB 176.49/177.71/178.11). The GUI crop and tone
differ from the CLI because GUI defaults were used.

Full command transcript: `/tmp/opencode/tools/negative-vibes/commands.log`
(75,604 bytes), plus reproducible step scripts `01_probe_and_install.sh` …
`11_gui_export_check.sh` and `image-metadata.json`, all in the same directory.

**Interpretation.** Negative Vibes is runnable here via the official Flatpak
and its own source-built CLI. As with minilab, the CLI treats the 8-bit scan
samples as linear, so tone/film-base settings may need manual tuning; an actual
16-bit linear raw scan would suit it better. Infrared dust correction needs an
IR plane or the software method.

## Summary and recommendation

All four trials are complete. Every tool ran without sudo, pip, VueScan,
reverse engineering, or scanner access.

| Tool | Distribution used | Headless conversion | Notable caveat |
|---|---|---|---|
| TRL-01 Negative Vibes | Official Flatpak + source-built `nv-cli` | Yes | No IR plane; 8-bit samples treated as linear; GUI crop differs from CLI |
| TRL-02 minilab | Official Linux prebuilt v0.10.2 | Yes (`develop`) | Warns 8-bit/nonlinear; no frame detection on this scan |
| TRL-03 NegPy | Official 0.71.1 AppImage | Yes (`--render`) | Best preserved full frame and 16-bit output; no quality reference check |
| TRL-04 darktable `negadoctor` | Installed 5.4 snap | Yes, with in-snap CLI workaround | Snap CLI wrapper broken; measured-Dmin XMP much better than built-in preset |
| — FilmScanKit (local alternative) | Pre-existing venv | Yes | Simplified NegPy/negadoctor reimplementation; trims 4 px per edge |

**Best black-box starting points:** upstream **NegPy** for a full-frame 16-bit
positive, and darktable `negadoctor` with the measured-Dmin XMP for a more
neutral tone. **Negative Vibes** and **minilab** both work but need better
linear input for trustworthy colour. None of these results has been compared
against a known physical reference negative, so colour accuracy remains
unverified. All outputs are under `/tmp/opencode/tools/` and should be copied
to permanent storage if needed.
