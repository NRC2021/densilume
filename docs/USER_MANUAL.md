# Pickle Negatives Studio — User Manual

Pickle Negatives Studio is a Linux desktop application for scanning
film on an Epson Perfection V550, converting the negative to a
positive with existing converter tools, comparing the results side by
side, and archiving the best one with a verifiable manifest. It
orchestrates tools that already exist on your machine and is honest
about what the hardware can and cannot do. Button labels quoted in
backticks appear exactly as shown.

## What the app can and cannot do (read this first)

- **Scanning is 8-bit.** 16-bit/48-bit acquisition fails repeatably on
  this scanner path and is locked out; the converters upconvert bit
  depth themselves (NegPy writes 16-bit output from an 8-bit scan). See
  `docs/decisions/ADR-0006-scope-and-parity.md`.
- **No infrared (ICE) dust removal, no multi-exposure/HDR.** No IR
  channel is exposed by this scanner path; dust handling is
  software-only (Negative Vibes, FilmScanKit — `negative_vibes` has it
  in its pipeline, `filmscankit` writes a defect-mask PNG alongside
  the output). Clean the film before scanning — the app cannot recover
  what was never captured.
- **Only one application may use the scanner at a time.** Close any
  other scanning app (such as `iscan`) before scanning here. **After
  a failed scan, power-cycle the scanner and wait for a solid green
  light** before trying again.

## Your first scan to archived positive in ten steps

1. **Launch the app.** Run `python3 -m studio` from the repository
   root, or the launcher `~/.local/bin/pickle-negatives-studio` created
   by `./install.sh`. The window "Pickle Negatives Studio" opens with
   seven panes in the sidebar: **Scan**, **Library**, **Convert**,
   **Compare**, **Export**, **Queue**, **Calibration**.
2. **Verify the scanner is ready.** On the Scan pane, "Scanner Status"
   should read `Epson Perfection V550 — Ready`. If not, click
   `Refresh` (see Troubleshooting if it does not recover).
3. **Set resolution and source.** Under "Scan Settings", pick a
   `Resolution` (400 dpi to start) and a `Source`: `Flatbed` for
   prints, `Transparency Unit` for film, which reveals a `Film Type`
   row (`Negative Film` for color negatives). Bit depth is locked at
   8-bit.
4. **Choose the destination and scan.** Click `Save to…`, pick where
   the TIFF goes (the last folder is remembered), then `Start Scan`;
   the status ends at `Scan complete: <path> (<size> MiB in
   <seconds>s)`.
5. **The Convert pane has your scan.** A finished scan is handed to
   Convert automatically — the "Input Scan" row shows the file.
   (Library double-clicks and file-manager "Open With" land here too.)
6. **Choose adapters.** Under "Converter Adapters", check the
   converters to run — available ones are pre-checked, unavailable ones
   greyed out with `(unavailable)`. Leave "Recovery" at its defaults.
7. **Convert.** Click `Convert`. Each selected adapter runs in turn,
   writing to `<scanname>_converted/<adapter>/` next to the scan, with
   pass/fail rows under "Results".
8. **Compare and pick.** Open Compare. Cards with previews and stats
   appear; the first output is auto-selected. Click the card you like
   best — the label confirms `Selected for export: …`.
9. **Export.** Open Export. Click `Choose destination…`, leave the
   `Embedded profile` on sRGB (always available) and
   `Generate contact sheet` checked, then click `Export Archive`.
10. **Done — the archive.** Everything lands in
    `<destination>/pickle_negatives_<YYYYMMDD_HHMMSS>/`: a copy of the
    original scan, the chosen positive (ICC profile embedded),
    `export_manifest.json` (checksums, adapter provenance, settings),
    and `contact_sheet.jpg` when the run produced more than one
    output. Your original scan file is never modified.

*Screenshot: Scan pane — TODO (to be captured on a desktop session)*

## Installation and first run

### What you need

| Component | Required for | Notes |
|---|---|---|
| Python 3 (system) | The app itself | No extra package manager is used |
| Pillow (PIL) | The app itself | Thumbnails, stats, contact sheets, ICC |
| GTK 4 + libadwaita (PyGObject) | The app itself | The GUI toolkit |
| SANE + `epkowa` backend, `scanimage` | Scanning only | Scanner optional — conversion-only workflows run without it |
| Converter tools (NegPy, darktable, `nv-cli`, minilab, FilmScanKit) | Conversion | All optional; the app shows availability per adapter |

The five converters are **adapters**, each looked up at a known
location and shown as available or unavailable — you do not need all
five (see [Choosing the right converter
adapter](#choosing-the-right-converter-adapter)).

### Standard install: `install.sh`

From the repository root, `./install.sh` is the standard install path:
entirely user-local — **no sudo** — installing to
`~/.local/share/pickle-negatives`, with a launcher at
`~/.local/bin/pickle-negatives-studio` and a `.desktop` entry so the
app appears in your applications menu. Make sure `~/.local/bin` is on
your `PATH` to use the launcher from a terminal. `./uninstall.sh`
removes everything.

### Running from a repo checkout

No install step is needed — from the source tree, `python3 -m studio`
starts the same application (useful for development or if you prefer
to install nothing).

### First run

The window opens (about 1200 × 800) with the seven panes in the
sidebar; Scan is selected. The header-bar menu (top right) has
**About** and **Quit** (`Ctrl+Q`/`Ctrl+W` also quit). Scan checks for
the scanner immediately; Convert and Queue detect available adapters.

Choices are remembered in `~/.config/pickle-negatives/settings.json`,
written on every change: scan resolution and source (defaults 400 dpi,
Flatbed), the adapter checkboxes on Convert and Queue (NegPy and
darktable pre-checked on Queue), the contact-sheet toggle and its
JPEG quality (on, 95), the export color profile and custom profile
path (sRGB, none), and your last-used folders (scan output, export
destination, Library, input). The file is plain JSON and safe to
delete — see Troubleshooting for a reset.

### Opening scans from the file manager ("Open With")

Right-click a scan and choose **Open With → Pickle Negatives
Studio**: a single TIFF (`.tif`/`.tiff`) opens on the Convert pane as
the input — and as the "original" Export will archive alongside the
positive; multiple TIFFs load onto the Queue pane for batch
processing; files that are not TIFFs are skipped with a toast
explaining why (`Not a TIFF scan — only .tif/.tiff files can be
opened`, or `N files skipped — only .tif/.tiff scans can be opened`
for several).

## Scanning workflow

*Screenshot: Scan pane with a ready scanner — TODO (to be captured on a desktop session)*

### Scanner status

"Scanner Status" shows one of three states:

1. **`Epson Perfection V550 — Ready`** (device name beneath) —
   `Start Scan` is enabled.
2. **`Scanner detected but not ready`** — a device is visible but the
   backend cannot confirm a healthy V550 (e.g. an "unknown model"
   report). Power-cycle, wait for the solid green light, `Refresh`.
3. **`No scanner detected`** — connect the scanner, power it on,
   click `Refresh`.

### Scan settings

- **`Resolution`**: 400, 800, 1600, or 3200 dpi; remembered between
  runs.
- **`Source`**: `Flatbed` (prints, documents) or `Transparency Unit`
  (film). The Transparency Unit reveals a **`Film Type`** row —
  `Negative Film` or `Positive Film` — passed to the scanner backend.
- **`Bit Depth: 8-bit (locked)`**: 16-bit is a verified limitation on
  this path; the converters handle bit-depth upconversion.
- **`Save to…`**: click to choose the output TIFF (suggested name
  `pickle_negatives_scan.tiff`; the last folder is remembered). Pick a
  real location — the default under `/tmp` is wiped on reboot.

Scans always cover the full platen (215.9 × 297.2 mm); there is no
crop control in this version. Place the film deliberately and crop the
positive afterwards.

### Running a scan

Click `Start Scan`. The button disables, the status reads `Scanning…`,
and a progress bar pulses while the scan runs in the background (the
window stays responsive; acquisition gives up after 600 seconds). On
success: `Scan complete: <path> (<size> MiB in <seconds>s)`, and the
scan is handed to Convert. On failure: `Scan failed:` plus the reason
— follow it, power-cycle (solid green), `Refresh`, then retry. Only
one app uses the scanner at a time; close `iscan` first.

### Finding scans with the Library pane

The Library pane browses a folder of scans: click the "Scan Directory"
row to choose one (default `~/Pictures`; your choice is remembered),
or `Refresh` to rescan it. Every image file (`.tiff`, `.tif`, `.ppm`,
`.jpg`, `.jpeg`, `.png`) appears as a thumbnail card with its name and
size. Double-click a file to send it to the Convert pane — exactly as
if you had just scanned it, so Export will treat it as the original.

## Choosing the right converter adapter

*Screenshot: Convert pane with adapters checked — TODO (to be captured on a desktop session)*

The Convert pane lists all five adapters with a checkbox each: the row
title is the description, the subtitle is the adapter name
(`(unavailable)` when the tool is missing — it cannot be checked). The
original scan is only ever **read** by adapters, so run as many as you
like and compare.

| Adapter | Tool | Speed | Default output | Strengths | Caveats |
|---|---|---|---|---|---|
| `negpy` | NegPy 0.71.1 (AppImage) | ~3 s | Full-frame 16-bit sRGB TIFF | Best-preserved full frame; 16-bit depth | AppImage extracted on first use (one-time delay) |
| `darktable` | darktable 5.4 snap, `negadoctor` | ~2 s | Full-frame JPEG (quality 95) | Neutral-tone reference; presets ship with the app | Default colour preset renders warm; measured-Dmin is more neutral (see Calibration) |
| `negative_vibes` | Negative Vibes `nv-cli` | ~4 s | Auto-cropped PPM (400 dpi) | Scan-aware cropping; software dust removal | Treats 8-bit samples as linear — tone may need tuning |
| `minilab` | minilab 0.10.2 | ~3 s | Full-frame TIFF with a film look; one numbered file per detected frame | Roll/strip handling; film looks | Warns 8-bit input is not linear; frame detection may not fire on full-platen scans |
| `filmscankit` | FilmScanKit (local venv) | ~8 min | TIFF plus a defect-mask PNG | Clean-room comparison; defect mask | Trims ~4 px per edge; slowest by far |

Speeds are typical timings on this machine; caveats come from the
trials in `research/converter_trials.md`. Practical guidance:

- **Archival positive:** `negpy` — full frame, 16-bit TIFF.
- **Neutral color reference:** `darktable` — the built-in colour
  preset renders warm; the measured-Dmin preset is far more neutral
  (channel spread ~10 levels vs ~91 in the trials; see Calibration).
- **Framed single frame:** `negative_vibes` — auto-crops, software
  dust. **A whole strip:** `minilab` — one numbered output per frame.
- **Second opinion / defect map:** `filmscankit`, when you can spare
  the minutes.

Click `Convert` to run every checked adapter. Outputs go to
`<scanname>_converted/<adapter>/` **next to the input scan** —
`MyScan.tiff` produces `MyScan_converted/negpy/…`. Each adapter folder
also contains `<adapter>_manifest.json` recording the exact command,
tool version, output hashes, stats and warnings — read it when
something goes wrong.

### Recovery options

The "Recovery" group (Convert and Queue panes) controls failure
handling:

- **`Max retries`** (0–5, default 2): retries after a failed attempt;
  0 = single attempt.
- **`Retry backoff (seconds)`** (default 1.0): wait before the first
  retry; doubles each retry, capped at 30.
- **`Timeout per adapter (seconds)`** (60–3600, default 600): longer
  runs are stopped and retried — raise it for `filmscankit`.

Failures that retrying cannot fix (tool missing, input gone) fail
fast with an actionable suggestion instead.

### Batch conversion with the Queue pane

*Screenshot: Queue pane with files listed — TODO (to be captured on a desktop session)*

Click `Add Files…` to select multiple scans (`.tif`, `.tiff`, `.ppm`,
`.jpg`, `.jpeg`, `.png`), check the adapters (NegPy and darktable are
pre-checked when available), then `Run Queue`. Files process
sequentially, each into its own `<scanname>_converted/<adapter>/`
folder, ending with `Queue complete: X/Y conversions succeeded`. The
same Recovery settings apply; `Clear Queue` empties the list.

## Understanding the Compare pane stats

*Screenshot: Compare pane with output cards — TODO (to be captured on a desktop session)*

After a conversion, Compare shows one card per output file —
thumbnails load in the background (`Loading preview…` until ready).
Each card shows the adapter name, the preview, the file name, and
three stat lines:

- **Dimensions** — `W × H px` (or `Dimensions unknown` if unreadable).
- **Format and mode** — e.g. `TIFF · RGB`: the file format and the
  pixel mode PIL reports.
- **`Mean RGB: r, g, b`** — the per-channel average across the whole
  image, 0–255.

The summary line counts outputs and adapters, and notes any adapter
that failed or produced no output (failed adapters get no cards —
check the Convert pane's Results rows or the adapter manifests).

Mean RGB is a quick neutrality check, not a quality score: all three
channels roughly equal suggests a neutral rendition; one channel far
above the others indicates a cast. In the trials, the darktable
built-in colour preset produced means about 91 levels apart (strong
warm/orange cast) while the measured-Dmin preset kept them within
about 10 levels.

Click a card to select it (highlight + check icon); the first output
is auto-selected so Export always has a default, and clicking the
selected card again deselects it. The label shows `Selected for
export: <file> (<adapter>)`.

## Export and archival best practices

*Screenshot: Export pane — TODO (to be captured on a desktop session)*

Export archives the **original scan plus the positive selected in
Compare**. The "Ready for Export" row confirms it: `Selected: <file>
(<size> MiB) from <original>`.

1. **`Choose destination…`** — the archive is a new subfolder
   `pickle_negatives_<YYYYMMDD_HHMMSS>` inside the destination you
   pick (remembered), so repeated exports never overwrite each other.
2. **`Embedded profile`** — the ICC profile assigned to the archived
   positive:
   - **sRGB** — always available; if no sRGB file exists on the
     system, the app synthesizes a built-in sRGB profile.
   - **Adobe RGB (1998)** / **ProPhoto (ROMM RGB)** — listed only when
     their ICC files are present (searched first in
     `~/.local/opt/pickle-negatives/share/icc/`, then
     `/usr/share/color/icc` and `/usr/local/share/color/icc`).
   - **Custom profile file** — click the row to pick any `.icc`/
     `.icm` file; remembered.

   The profile is **embedded into the archived positive copy only** —
   the archived original stays byte-identical — and the assignment is
   recorded in the manifest. If the profile cannot be loaded, the
   export still completes with `ICC profile not assigned: <reason>`.
3. **Options** — `Generate contact sheet` (default on) writes
   `contact_sheet.jpg`, a labeled 3-column grid of every output — but
   only when the run produced **more than one** output.
   `JPEG Quality` (1–100, default 95) sets its compression.
4. **`Export Archive`** — enabled once a positive is selected, the
   original is known, and a destination is chosen.

### What the archive contains

```
pickle_negatives_<timestamp>/
├── <original scan>.tiff     # byte-identical copy, checksum-verified
├── <positive>              # chosen conversion, ICC profile embedded
│                            # (named <stem>_positive<ext> on a name clash)
├── export_manifest.json
└── contact_sheet.jpg        # when 2+ outputs existed
```

### What the manifest records

`export_manifest.json` is human-readable JSON: a UTC timestamp; the
**original scan** (source path, SHA-256, dimensions, format, archived
name); the **selected positive** (source path, SHA-256, dimensions,
format, pixel mode, mean RGB, archived name, the producing adapter's
name, tool version, exact command and exit code, and the ICC entry —
choice, label, source, availability, embedded yes/no); the **other
adapters** (status, duration, warnings); the **environment** (scanner
model and the 8-bit limitation note — the archive is honest about how
the scan was made); and the **options** in effect (contact-sheet JPEG
quality).

### Best practices

- **Keep the original scan.** The app never modifies it; the archive
  holds a checksum-verified copy. Store archives on separate storage
  from working scans, and do not rename files inside an archive — the
  manifest references the archived names; move whole folders instead.
- **Verify later with the checksums** — the manifest's SHA-256 values
  prove an archive is still intact years from now.
- **Export with sRGB** unless you know your destination supports a
  wider gamut.
- **Read the manifest before trusting an archive** — adapter warnings
  and failures are recorded there.

## Calibration (Dmin measurement)

*Screenshot: Calibration pane — TODO (to be captured on a desktop session)*

The film base of a color negative (the orange mask) has a measurable
density — Dmin. Inversion that subtracts *your* film's actual base
density beats a generic preset: in the trials, a darktable export
using a measured Dmin was dramatically more neutral than the built-in
preset. You need a scan containing **unexposed film base** — the
leader or the gap between frames.

1. Open the Calibration pane and click the "Scan File" row
   (`No file selected`) to choose the scan TIFF.
2. A reduced preview appears, and the region spinners are ranged to
   the actual image dimensions.
3. Under "Film Base Region", set `X position`, `Y position`, `Width`,
   `Height` so the rectangle lies **entirely inside unexposed base** —
   no frame edges, no dust. Defaults start about a third of the way
   into the image.
4. Click **`Measure Dmin`**. The app averages the region's sRGB values
   per channel, converts them to linear light, and shows
   `Dmin (linear): (r, g, b)` with the sRGB mean, region and pixel
   count beneath. Larger, uniform regions give stabler numbers.
5. Click **`Save darktable XMP preset`**. The app copies its
   measured-Dmin base template (`negadoctor_color_base.xmp`, expected
   at `~/.local/opt/pickle-negatives/share/xmp/`) to
   `negadoctor_measured_<timestamp>.xmp` in the same folder, and
   shows the saved path plus the measured values.

**Honest limitation:** the generated preset records your measured Dmin
in a comment at the top of the file; it does not yet splice the
numbers into darktable's internal negadoctor parameters. The
saved-preset label shows how the darktable adapter accepts a custom
XMP via its `xmp_path` option — used when driving adapters from code
or scripts, since the Convert pane runs adapters with default options
(darktable's default is its colour preset). Even so, `Measure Dmin`
gives you a precise record of your film stock's base density.

## Troubleshooting common issues

### Scanner not detected, or "detected but not ready"

- **`No scanner detected`** — check USB and power, then `Refresh`.
- **`Scanner detected but not ready`** — the backend sees a device but
  cannot confirm a healthy V550 (e.g. "unknown model"). **Power-cycle
  the scanner and wait for the solid green light**, then `Refresh`.
- **Another scanning app open** — only one app uses the scanner at a
  time; close `iscan` first.
- **After any scan failure** — power-cycle, solid green, `Refresh`.
  Do not keep pressing `Start Scan`; it stays disabled until the
  scanner reports ready.
- **Never detected** — verify SANE with the `epkowa` backend is
  installed and `scanimage -L` lists the scanner. Without SANE,
  conversion-only workflows still work; scan elsewhere and open the
  TIFF here.

### An adapter fails, or shows "(unavailable)"

- **`(unavailable)`** means the tool was not found where expected:
  bundled tools live under `~/.local/opt/pickle-negatives/` (NegPy
  AppImage, `nv-cli`, `minilab`); darktable must be installed as a
  snap; FilmScanKit is expected at `~/Applications/FilmScanKit` with
  its venv at `~/.venvs/filmscan`. Restore the tool, or just uncheck
  the adapter — the rest are unaffected.
- **A failed run** shows an actionable suggestion in its Results row.
  The Recovery group lets you raise `Max retries` and
  `Timeout per adapter`; a missing tool is never retried — restore it
  instead.
- **Details are in the manifests** — `<adapter>_manifest.json` in each
  `<scanname>_converted/<adapter>/` folder holds the exact command,
  exit code, hashes and warnings; the export manifest repeats warnings
  under `other_adapters`.

### I expected a 16-bit scan

The app acquires 8-bit only — 16-bit transfer is a verified limitation
of this scanner path, not a setting. The `Bit Depth: 8-bit (locked)`
row says the same, and every export manifest records the limitation.
Converters such as NegPy produce 16-bit positives from the 8-bit scan.

### A file was ignored when I used "Open With"

Only `.tif`/`.tiff` files are routed; anything else is skipped with a
toast: `Not a TIFF scan — only .tif/.tiff files can be opened`. Rename
or convert the file to TIFF first, or pick it via the Convert pane's
input chooser (which also accepts `.ppm`).

### Where did my conversions go?

Every adapter writes to `<scanname>_converted/<adapter>/` **in the
same folder as the input scan**: `~/Scans/MyScan.tiff` converted with
NegPy and darktable gives `~/Scans/MyScan_converted/negpy/` and
`~/Scans/MyScan_converted/darktable/`. Compare shows only file names —
check this layout on disk.

### The Export button won't enable, or it says "from unknown source"

`Export Archive` needs a positive selected in Compare, a known
original scan, and a destination. The original is known from the Scan
pane, a Library double-click, or "Open With" — picking the input
directly in the Convert pane's chooser leaves the archive without a
scan to pair it with. Reopen via Library or "Open With", then
reselect the output in Compare.

### Resetting the app to defaults

Close the app and delete the settings file:

```bash
rm ~/.config/pickle-negatives/settings.json
```

The next start comes up with defaults (400 dpi, Flatbed, available
adapters checked, sRGB export profile). Scans and archives are
untouched.
