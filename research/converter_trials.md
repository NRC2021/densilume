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

## Pending trials

- TRL-01 Negative Vibes — in progress.
- TRL-03 NegPy approach via local `FilmScanKit` — in progress.
- TRL-04 darktable `negadoctor` — in progress.
